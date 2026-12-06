"""Where the screen makes a set: one set folder, one generation job at a time (#6).

The open set is ``<sets>/current``. A new set is made in ``<sets>/new`` and becomes
``current`` when all six clips are made, or when it fails after ``home-verse`` was made
(the missing clips can then be made with "continue", #11); the set that was there is
kept as ``<sets>/set-<time>``. A new set that fails before ``home-verse`` is kept as
``<sets>/set-<time>-unfinished`` and ``current`` stays as it was. Nothing is deleted.

With a link to Live (#14), a new set takes Live's tempo, each clip is sent to Live as
soon as it is made or brought back with Previous, and a clip's name fires it in Live.
A new set can instead be made at the tempo typed in the page (#17); Live's tempo is then
set to it first. Continue, Make again and Remake keep the set's own tempo.

The sets made before are a library (#27): Open makes one of them the open set again
without calling the API, and only the open set, the pinned sets and the five most
recently used others stay in the sets folder; the rest are moved to ``<sets>/old/``.

The key is read from ``STABILITY_API_KEY`` when a job starts; it is handed to the
client and never kept here, put in a state or printed.
"""

import math
import os
import random
import re
import sys
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

from rhythm2set.audio import request_seconds
from rhythm2set.generate import (
    CLIP_IDS,
    CLIPS,
    MAX_SEED,
    MAX_SOURCE_SECONDS,
    MIN_SOURCE_SECONDS,
    PlannedClip,
    SetupError,
    check_sources,
    check_timing,
    duration_seconds,
    load_record,
    newest_version,
    plan,
    previous,
    run,
)
from rhythm2set.live import (
    CAPTIONS,
    DEFAULT_DRIVING_MOVE,
    HOME_CLIP,
    LiveError,
    install_set_file,
    moves_in,
)
from rhythm2set.screen import library
from rhythm2set.screen.link import LiveLink
from rhythm2set.stability import API_BASE, KEY_VARIABLE, ApiError, Client

CURRENT = "current"
NEW = "new"
SOURCES = {clip.id: clip.source for clip in CLIPS}
LOWEST_BPM = 20
HIGHEST_BPM = 300
_TEMPO = re.compile(r"\d{1,3}(\.\d{1,2})?")
MOST_RESET_DELAY = 10
_DELAY = re.compile(r"\d{1,2}(\.\d{1,2})?")
ABOUT_TO_STOP = "Live is about to stop"
"""What a Reset or a Play asked for while a delayed Reset waits is answered (#31)."""


class Refused(Exception):
    """The request cannot be done now; nothing was changed or sent."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def page_tempo(value: Any) -> float:
    """The tempo typed in the page (#17): 20 to 300 BPM with at most two decimals.

    The page sends the text as typed; a JSON number is taken too."""
    problem = (
        f"the tempo must be a number from {LOWEST_BPM} to {HIGHEST_BPM} BPM "
        "with at most two decimals; nothing was sent"
    )
    if isinstance(value, str):
        text = value.strip()
        if not _TEMPO.fullmatch(text):
            raise Refused(problem)
        bpm = float(text)
    elif isinstance(value, int | float) and not isinstance(value, bool):
        bpm = float(value)
        if not math.isfinite(bpm) or round(bpm, 2) != bpm:
            raise Refused(problem)
    else:
        raise Refused(problem)
    if not LOWEST_BPM <= bpm <= HIGHEST_BPM:
        raise Refused(problem)
    return bpm


def reset_delay(value: str) -> float:
    """``--reset-delay`` (#31): 0 to 10 seconds with at most two decimals."""
    text = value.strip()
    if not _DELAY.fullmatch(text) or float(text) > MOST_RESET_DELAY:
        raise ValueError(
            f"{value!r}: seconds from 0 to {MOST_RESET_DELAY} with at most two decimals"
        )
    return float(text)


def _start_timer(seconds: float, then: Callable[[], None]) -> None:
    timer = threading.Timer(seconds, then)
    timer.daemon = True
    timer.start()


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
        move: str = DEFAULT_DRIVING_MOVE,
        reset_delay: float = 0,
        start_timer: Callable[[float, Callable[[], None]], None] = _start_timer,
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
        self.move = move
        """The move that leads to DRIVING in the set file a new set writes (#23)."""
        self._lock = threading.Lock()
        self._job: Job | None = None
        self._thread: threading.Thread | None = None
        self._error: str | None = None
        self.reset_delay = reset_delay
        """Seconds a Reset asked for waits before Live is stopped; 0 for at once (#31)."""
        self._start_timer = start_timer
        self._stopping = False
        """A delayed Reset is waiting (#31)."""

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
            "field": self._field(job is not None),
            "moves": self._moves(),
            "library": [library.view(e) for e in library.entries(self.sets)],
            "keep": library.KEEP,
        }

    def _moves(self) -> dict[str, dict[str, str]]:
        """The moves that lead to LAID BACK and DRIVING and the page's caption for each
        (#23): from the set file in ``<data>/sets/`` when there is one, so the page says
        what the engine reads; otherwise from the move this screen writes."""
        found = moves_in(self.data, self.move)
        return {name: {"move": m, "caption": CAPTIONS[m]} for name, m in found.items()}

    def _field(self, busy: bool) -> dict[str, Any]:
        """What the page's tempo field shows until something is typed in it (#17): Live's
        tempo while no job runs and Live answers, otherwise ``--bpm``; and its limits."""
        found = None if busy else self.link.peek_tempo()
        return {
            "bpm": self.bpm if found is None else found,
            "live": found is not None,
            "bars": self.bars,
            "lowest": LOWEST_BPM,
            "highest": HIGHEST_BPM,
            "seconds": [MIN_SOURCE_SECONDS, MAX_SOURCE_SECONDS],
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
            install_set_file(self.data, False, tempo=bpm, move=self.move)
        except (LiveError, OSError) as problem:
            self.link.note(f"set file not written: {problem}")

    def _length_ok(self, bpm: float) -> None:
        duration = duration_seconds(self.bars, bpm)
        if not MIN_SOURCE_SECONDS <= request_seconds(duration) <= MAX_SOURCE_SECONDS:
            raise Refused(
                f"{self.bars} bars at {bpm:g} BPM last {duration:.1f} s, but the API takes "
                f"{MIN_SOURCE_SECONDS:g} to {MAX_SOURCE_SECONDS:g} s: choose another tempo; "
                "nothing was sent"
            )

    def _follow(self, bpm: float) -> None:
        """Set Live's tempo to the one typed for a new set, when Live answers."""
        if not self.link.on:
            return
        try:
            before = self.link.set_tempo(bpm)
        except LiveError:
            self.link.note(f"Live not connected: the set is made at {bpm:g} bpm")
            return
        if before is None:
            self.link.note(f"Live is at {bpm:g} bpm")
        else:
            self.link.note(f"Live's tempo set to {bpm:g} bpm (was {before:g})")

    def new_set(self, description: str, tempo: float | None = None) -> None:
        """A new set at ``tempo`` (typed in the page), or at Live's tempo without one."""
        description = description.strip()
        with self._lock:
            self._idle()
            if not description:
                raise Refused("describe the music first")
            if tempo is not None:
                self._length_ok(tempo)
            self._client()  # say a missing key before asking Live
        if tempo is None:
            bpm = self._tempo()
        else:
            bpm = tempo
            self._follow(bpm)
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

    def play(self) -> None:
        """Start Live at the home verse of the open set (#24)."""
        if not self.link.on:
            raise Refused("Live is off: start the screen with --live-track")
        with self._lock:
            if self._stopping:
                raise Refused(ABOUT_TO_STOP, 409)
            self._record()
        if self.audio(HOME_CLIP) is None:
            raise Refused(f"{HOME_CLIP} is not made yet")
        try:
            self.link.play()
        except LiveError as problem:
            raise Refused(str(problem), 409) from None

    def reset(self, *, announce: bool = True) -> str:
        """Stop Live and put it back at the start (#24); the line for the page.

        With a ``reset_delay`` (#31) Live is stopped that many seconds later, on another
        thread, and the line says when; a Reset or Play asked for meanwhile is refused.
        ``announce`` notes and prints that line (a pad press does both itself)."""
        if not self.link.on:
            raise Refused("Live is off: start the screen with --live-track")
        if self.reset_delay > 0:
            return self._reset_later(announce)
        try:
            return self.link.reset()
        except LiveError as problem:
            raise Refused(str(problem), 409) from None

    def _reset_later(self, announce: bool) -> str:
        with self._lock:
            if self._stopping:
                raise Refused(ABOUT_TO_STOP, 409)
            self._stopping = True
        line = f"Live stops in {self.reset_delay:g} s"
        try:
            self._start_timer(self.reset_delay, self._reset_now)
        except BaseException:
            with self._lock:
                self._stopping = False
            raise
        if announce:
            self.link.note(line)
            self.link.say(f"reset: {line}")
        return line

    def _reset_now(self) -> None:
        """The delayed Reset (#31): what Reset does at once without a delay."""
        try:
            self.link.reset()
        except LiveError:
            pass  # the link printed it, and the page shows it as Live's error
        except Exception as problem:  # the timer's thread must say what went wrong
            self.link.say(f"error: {type(problem).__name__}: {problem}")
        finally:
            with self._lock:
                self._stopping = False

    def open_set(self, set_id: Any) -> str:
        """Make a set of the library the open set again (#27); no API call. The set that
        was open goes back into the library. With Live: stop it at the start as Reset
        does, set its tempo to the set's and send the six clips. The line for the page."""
        with self._lock:
            self._idle()
            entry = self._listed(set_id)
            if entry.open:
                raise Refused("that set is already open")
        stopped: str | None = None
        if self.link.on:
            try:
                stopped = self.link.reset()
            except LiveError:
                pass  # the sends below say that Live does not answer
        with self._lock:
            self._idle()
            entry = self._listed(set_id)
            if entry.open:
                raise Refused("that set is already open")
            aside = self._aside()
            had = self.folder.exists()
            try:
                if had:
                    self.folder.replace(aside)
                entry.folder.replace(self.folder)
            except OSError as problem:
                if had and aside.exists() and not self.folder.exists():
                    aside.replace(self.folder)
                raise Refused(f"could not open the set: {problem}", 500) from None
            self._error = None
            try:
                library.used(self.folder)
                library.tidy(self.sets)
            except OSError as problem:
                self._error = f"the library could not be tidied: {problem}"
            self._set_file(entry.bpm)
        line = f"opened {library.short(entry.description)} at {entry.bpm:g} bpm"
        if self.link.on:
            self._follow(entry.bpm)
            self.link.send_all(self.folder, CLIP_IDS, entry.bpm)
            if stopped is not None:
                line += f"; {stopped}: press Play"
        self.link.note(line)
        return line

    def pin_set(self, set_id: Any, pinned: Any) -> None:
        """Pin a set of the library, or unpin it (#27); a pinned set is never put away."""
        if not isinstance(pinned, bool):
            raise Refused("pinned must be true or false")
        with self._lock:
            library.pin(self._listed(set_id), pinned)

    def _listed(self, set_id: Any) -> library.Entry:
        found = library.find(self.sets, set_id)
        if found is None:
            raise Refused("there is no such set in the library; nothing was changed", 404)
        return found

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
                        library.used(self.folder)
                        library.tidy(self.sets)
                    elif job.folder.exists():
                        job.folder.replace(self._aside("unfinished"))
            except OSError as problem:
                error = error or f"could not move the new set into place: {problem}"
            finally:
                self._error = error
                self._job = None
