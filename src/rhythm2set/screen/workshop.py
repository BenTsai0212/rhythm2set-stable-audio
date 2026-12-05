"""Where the screen makes a set: one set folder, one generation job at a time (#6).

The open set is ``<sets>/current``. A new set is made in ``<sets>/new`` and becomes
``current`` when all six clips are made, or when it fails after ``home-verse`` was made
(the missing clips can then be made with "continue", #11); the set that was there is
kept as ``<sets>/set-<time>``. A new set that fails before ``home-verse`` is kept as
``<sets>/set-<time>-unfinished`` and ``current`` stays as it was. Nothing is deleted.

With a link to Live (#14), a new set takes Live's tempo, each clip is sent to Live as
soon as it is made or brought back with Previous, and a clip's name fires it in Live.

The key is read from ``STABILITY_API_KEY`` when a job starts; it is handed to the
client and never kept here, put in a state or printed.
"""

import os
import random
import sys
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

from rhythm2set.generate import (
    CLIP_IDS,
    CLIPS,
    MAX_SEED,
    PlannedClip,
    SetupError,
    check_sources,
    check_timing,
    load_record,
    newest_version,
    plan,
    previous,
    run,
)
from rhythm2set.live import LiveError, install_set_file
from rhythm2set.screen.link import LiveLink
from rhythm2set.stability import API_BASE, KEY_VARIABLE, ApiError, Client

CURRENT = "current"
NEW = "new"
SOURCES = {clip.id: clip.source for clip in CLIPS}


class Refused(Exception):
    """The request cannot be done now; nothing was changed or sent."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class Job:
    kind: str
    """``set``, ``continue``, ``again`` or ``remake``."""
    folder: Path
    clips: list[str]
    done: list[str] = field(default_factory=list)
    now: str | None = None
    retry: str | None = None
    """The last retry line for the clip being made, if it is being tried again."""
    bpm: float | None = None
    """The tempo of a new set (``set``); the others use the set's own."""


class Workshop:
    def __init__(
        self,
        sets: Path,
        bpm: float = 88,
        bars: int = 8,
        *,
        api_base: str = API_BASE,
        poll_seconds: float = 2.0,
        retry_seconds: float = 2.0,
        choose_seed: Callable[[], int] | None = None,
        environ: Mapping[str, str] = os.environ,
        out: TextIO | None = None,
        link: LiveLink | None = None,
        data: Path | None = None,
    ) -> None:
        self.sets = sets
        self.bpm = bpm
        self.bars = bars
        self._api_base = api_base
        self._poll_seconds = poll_seconds
        self._retry_seconds = retry_seconds
        self._seed = choose_seed or (lambda: random.SystemRandom().randint(1, MAX_SEED))
        self._environ = environ
        self._out = out
        self.link = link or LiveLink(sets, None)
        self.data = data
        """The engine's data folder; a new set writes the set file there with its tempo."""
        self._lock = threading.Lock()
        self._job: Job | None = None
        self._thread: threading.Thread | None = None
        self._error: str | None = None

    @property
    def folder(self) -> Path:
        return self.sets / CURRENT

    # --- reading ------------------------------------------------------------------------

    def _showing(self) -> Path:
        job = self._job
        return job.folder if job is not None and job.kind == "set" else self.folder

    def state(self) -> dict[str, Any]:
        """What the page shows; never the key."""
        with self._lock:
            job = self._job
            folder = self._showing()
            error = self._error
        try:
            record = load_record(folder)
        except (SetupError, ValueError, OSError) as problem:
            record = {"clips": {}}
            error = error or f"cannot read {folder.name}/set.json: {problem}"
        made: dict[str, Any] = record["clips"]
        clips: dict[str, Any] = {}
        for clip_id in CLIP_IDS:
            entry: dict[str, Any] = made.get(clip_id) or {}
            working = job is not None and job.now == clip_id
            ready = bool(entry) and (folder / f"{clip_id}.wav").exists()
            version = int(entry.get("version", 0))
            if working:
                now = "retrying" if job is not None and job.retry else "generating"
            else:
                now = "ready" if ready else "empty"
            clips[clip_id] = {
                "state": now,
                "version": version,
                "versions": newest_version(entry) if entry else 0,
                "can_back": any(int(e["version"]) < version for e in entry.get("earlier", [])),
                "strength": entry.get("strength"),
                "words": entry.get("words", ""),
                "stale": bool(entry.get("stale")),
                "has_strength": SOURCES[clip_id] is not None,
            }
        made_count = sum(1 for clip in clips.values() if clip["state"] == "ready")
        description = record.get("description", "")
        bpm = job.bpm if job is not None and job.bpm is not None else self.bpm
        made_ids = [k for k in CLIP_IDS if clips[k]["state"] == "ready"]
        return {
            "description": description,
            "bpm": record.get("bpm", bpm),
            "bars": record.get("bars", self.bars),
            "made": made_count,
            "of": len(CLIP_IDS),
            "missing": [k for k in CLIP_IDS if clips[k]["state"] == "empty"],
            "can_continue": job is None and 0 < made_count < len(CLIP_IDS) and bool(description),
            "stale": [k for k in CLIP_IDS if clips[k]["stale"] and clips[k]["state"] == "ready"],
            "job": None
            if job is None
            else {
                "kind": job.kind,
                "clips": list(job.clips),
                "done": len(job.done),
                "of": len(job.clips),
                "now": job.now,
                "retry": job.retry,
            },
            "error": error,
            "key_variable": KEY_VARIABLE,
            "clips": clips,
            "live": self.link.state(folder, made_ids),
        }

    def audio(self, clip_id: str) -> Path | None:
        """The current file of one of the six clips of the open set, if it is there."""
        if clip_id not in CLIP_IDS:
            return None
        with self._lock:
            path = self._showing() / f"{clip_id}.wav"
        return path if path.is_file() else None

    # --- changing -----------------------------------------------------------------------

    def _client(self) -> Client:
        key = self._environ.get(KEY_VARIABLE, "").strip()
        if not key:
            raise Refused(
                f"{KEY_VARIABLE} is not set: set it to your Stability AI key in the shell "
                "that starts the screen, then start it again. Nothing was sent."
            )
        return Client(
            key=key,
            base=self._api_base,
            poll_seconds=self._poll_seconds,
            retry_seconds=self._retry_seconds,
            on_retry=self._retrying,
        )

    def _idle(self) -> None:
        if self._job is not None:
            raise Refused("a set is being made; wait until it is done", 409)

    def _tempo(self) -> float:
        """Live's tempo for a new set, or ``--bpm`` when Live cannot be asked."""
        if not self.link.on:
            return self.bpm
        found = self.link.tempo()
        if found is None:
            self.link.note(f"Live not connected: {self.bpm:g} bpm from --bpm")
            return self.bpm
        self.link.note(f"tempo from Live: {found:g} bpm")
        return found

    def _set_file(self, bpm: float) -> None:
        if self.data is None:
            return
        try:
            install_set_file(self.data, False, tempo=bpm)
        except (LiveError, OSError) as problem:
            self.link.note(f"set file not written: {problem}")

    def new_set(self, description: str) -> None:
        description = description.strip()
        with self._lock:
            self._idle()
            if not description:
                raise Refused("describe the music first")
            self._client()  # say a missing key before asking Live
        bpm = self._tempo()
        with self._lock:
            self._idle()
            try:
                clips = plan(description, bpm, self.bars)
            except SetupError as problem:
                raise Refused(str(problem)) from None
            client = self._client()
            work = self.sets / NEW
            if work.exists():
                work.replace(self._aside("unfinished"))
            self._set_file(bpm)
            job = Job("set", work, [c.id for c in clips], bpm=bpm)
            self._start(job, description, clips, client)

    def continue_set(self) -> None:
        """Make the clips the open set is missing, with its description, tempo and bars."""
        with self._lock:
            self._idle()
            record = self._record()
            missing = [k for k in CLIP_IDS if not self._has(record, k)]
            if not missing:
                raise Refused("the set has all its clips")
            clips = self._plan(record, missing, {}, {})
            client = self._client()
            job = Job("continue", self.folder, missing)
            self._start(job, record["description"], clips, client)

    def _has(self, record: dict[str, Any], clip_id: str) -> bool:
        return clip_id in record["clips"] and (self.folder / f"{clip_id}.wav").exists()

    def again(self, clip_id: str, extra: str, strength: float | None) -> None:
        with self._lock:
            self._idle()
            record = self._record()
            if clip_id not in record["clips"]:
                raise Refused(f"{clip_id} has not been made yet")
            strengths = (
                {} if strength is None or SOURCES.get(clip_id) is None else {clip_id: strength}
            )
            clips = self._plan(record, [clip_id], {clip_id: extra}, strengths)
            client = self._client()
            self._start(Job("again", self.folder, [clip_id]), record["description"], clips, client)

    def remake(self) -> None:
        with self._lock:
            self._idle()
            record = self._record()
            stale = [k for k in CLIP_IDS if record["clips"].get(k, {}).get("stale")]
            if not stale:
                raise Refused("nothing is out of date")
            entries = record["clips"]
            extra = {k: str(entries[k].get("words", "")) for k in stale}
            strengths = {k: float(entries[k]["strength"]) for k in stale}
            clips = self._plan(record, stale, extra, strengths)
            client = self._client()
            self._start(Job("remake", self.folder, stale), record["description"], clips, client)

    def back(self, clip_id: str) -> int:
        with self._lock:
            self._idle()
            try:
                version = previous(self.folder, clip_id)
            except SetupError as problem:
                raise Refused(str(problem)) from None
            bpm = load_record(self.folder).get("bpm")
        self.link.send(clip_id, self.folder / f"{clip_id}.wav", bpm)
        return version

    def send_to_live(self) -> None:
        """Send every clip of the open set to Live again."""
        if not self.link.on:
            raise Refused("Live is off: start the screen with --live-track")
        with self._lock:
            self._idle()
            record = self._record()
        ready = [k for k in CLIP_IDS if self._has(record, k)]
        self.link.send_all(self.folder, ready, record.get("bpm"))

    def fire(self, clip_id: str) -> None:
        """Launch a ready clip of the open set in Live."""
        if not self.link.on:
            raise Refused("Live is off: start the screen with --live-track")
        if self.audio(clip_id) is None:
            raise Refused(f"{clip_id} is not ready")
        try:
            self.link.fire(clip_id)
        except LiveError as problem:
            raise Refused(str(problem), 409) from None

    def wait(self, seconds: float = 10.0) -> None:
        """Wait for the running job, if any (for tests and for closing)."""
        thread = self._thread
        if thread is not None:
            thread.join(seconds)

    # --- inside -------------------------------------------------------------------------

    def _record(self) -> dict[str, Any]:
        try:
            record = load_record(self.folder)
        except (SetupError, ValueError) as problem:
            raise Refused(str(problem)) from None
        if not record["clips"]:
            raise Refused("there is no set yet; describe the music and generate")
        return record

    def _plan(
        self,
        record: dict[str, Any],
        only: list[str],
        extra: dict[str, str],
        strengths: dict[str, float],
    ) -> list[PlannedClip]:
        bpm, bars = record["bpm"], record["bars"]
        try:
            clips = plan(record["description"], bpm, bars, only, extra, strengths)
            check_sources(self.folder, record, clips)
            check_timing(record, bpm, bars, clips)
        except SetupError as problem:
            raise Refused(str(problem)) from None
        return clips

    def _aside(self, note: str = "") -> Path:
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
        name = f"set-{stamp}" + (f"-{note}" if note else "")
        path, n = self.sets / name, 2
        while path.exists():
            path, n = self.sets / f"{name}-{n}", n + 1
        return path

    def _start(self, job: Job, description: str, clips: list[PlannedClip], client: Client) -> None:
        """Start ``job`` in the background; call with the lock held."""
        self._job = job
        self._error = None
        thread = threading.Thread(
            target=self._work, args=(job, description, clips, client), daemon=True
        )
        self._thread = thread
        thread.start()

    def _progress(self, clip_id: str, version: int | None) -> None:
        with self._lock:
            job = self._job
            if job is None:
                return
            job.retry = None
            if version is None:
                job.now = clip_id
                return
            job.now = None
            job.done.append(clip_id)
            folder, bpm = job.folder, job.bpm
        if bpm is None:
            try:
                bpm = load_record(folder).get("bpm")
            except (SetupError, ValueError, OSError):
                bpm = None
        self.link.send(clip_id, folder / f"{clip_id}.wav", bpm)

    def _retrying(self, line: str) -> None:
        with self._lock:
            if self._job is not None:
                self._job.retry = line
        print(line, file=self._out or sys.stdout, flush=True)

    def _work(self, job: Job, description: str, clips: list[PlannedClip], client: Client) -> None:
        """Make the clips; whatever happens, the job ends and the page can go on (#11)."""
        out = self._out or sys.stdout
        error: str | None = None
        try:
            record = load_record(job.folder) if job.kind != "set" else {}
            bpm = job.bpm if job.bpm is not None else record.get("bpm", self.bpm)
            bars = record.get("bars", self.bars)
            run(description, job.folder, bpm, bars, clips, client, out, self._seed, self._progress)
        except ApiError as problem:
            error = str(problem)
        except Exception as problem:  # a job must always end, or every route answers 409
            error = f"{type(problem).__name__}: {problem}"
        if error is not None:
            if job.kind == "set" and "home-verse" in job.done:
                error += " (the clips made so far are kept: press Continue)"
            print(f"error: {error}", file=out, flush=True)
        with self._lock:
            try:
                if job.kind == "set":
                    if error is None or "home-verse" in job.done:
                        if self.folder.exists():
                            self.folder.replace(self._aside())
                        job.folder.replace(self.folder)
                    elif job.folder.exists():
                        job.folder.replace(self._aside("unfinished"))
            except OSError as problem:
                error = error or f"could not move the new set into place: {problem}"
            finally:
                self._error = error
                self._job = None
