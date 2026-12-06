"""The screen's link to Live (#14): Live's tempo, each clip sent as it is made, a click
that fires a clip.

Nothing reaches Live without a track (``--live-track``). A clip is copied to
``<sets>/live/`` before it is sent, because the set folders are renamed (a new set
becomes ``current``, the old one ``set-<time>``) and Previous swaps files, while Live
keeps the path it loaded. The copies are never moved; nothing is deleted.

Sends go one at a time, in order, on one thread, so a slow Live never holds up the
generation; a failed send leaves the clip as it is and marks it as not in Live. A clip
is in Live when the last send that worked was for the file it has now (its modification
time and size, which a rename keeps).
"""

import queue
import shutil
import sys
import threading
import time
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

from rhythm2set.live import (
    DEFAULT_HOST,
    DEFAULT_PORT,
    DEFAULT_ROWS,
    Live,
    LiveError,
    audio_track,
    check_host,
    fire_clip,
    play,
    put_clip,
    reset,
    session,
    set_tempo,
)

COPIES = "live"
Mark = tuple[int, int]


def mark(path: Path) -> Mark | None:
    """What a clip file is: its modification time (ns) and size."""
    try:
        found = path.stat()
    except OSError:
        return None
    return found.st_mtime_ns, found.st_size


class LiveLink:
    def __init__(
        self,
        sets: Path,
        track: int | str | None,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        out: TextIO | None = None,
    ) -> None:
        if track is not None:
            check_host(host)
        self.sets = sets.resolve()
        """Absolute: the copies' paths go to Live, which refuses a relative one (#18)."""
        self.track = track
        self.host = host
        self.port = port
        self._out = out
        self._lock = threading.Lock()
        self._sent: dict[str, Mark] = {}
        self._reachable: bool | None = None
        self._error: str | None = None
        self._note: str | None = None
        self._waiting = 0
        self._queue: queue.Queue[tuple[str, Path, Mark, float | None]] = queue.Queue()
        self._thread: threading.Thread | None = None
        self.peek_seconds = 1.0
        """How long a tempo read for the page's tempo field is kept (#17)."""
        self._peeked: tuple[float, float | None] | None = None

    @property
    def on(self) -> bool:
        return self.track is not None

    def _say(self, line: str) -> None:
        print(f"live: {line}", file=self._out or sys.stdout, flush=True)

    def say(self, line: str) -> None:
        """Print ``live: <line>`` in the terminal."""
        self._say(line)

    def _worked(self) -> None:
        with self._lock:
            self._reachable, self._error = True, None

    def _failed(self, error: LiveError) -> None:
        with self._lock:
            self._reachable = not str(error).startswith("cannot reach Live")
            self._error = str(error)
        self._say(f"error: {error}")

    def note(self, text: str | None) -> None:
        """One line for the page about the last thing done with Live."""
        with self._lock:
            self._note = text

    # --- asking Live --------------------------------------------------------------------

    def tempo(self) -> float | None:
        """Live's tempo rounded to two decimals; ``None`` when off or not reachable."""
        if not self.on:
            return None
        try:
            with Live(self.host, self.port) as live:
                found, _ = session(live)
        except LiveError as error:
            self._failed(error)
            return None
        self._worked()
        return round(found, 2)

    def peek_tempo(self) -> float | None:
        """Live's tempo for the page's tempo field (#17), read at most once a
        ``peek_seconds``; quiet: a Live that does not answer is ``None`` and nothing else."""
        if not self.on:
            return None
        now = time.monotonic()
        with self._lock:
            kept = self._peeked
        if kept is not None and now - kept[0] < self.peek_seconds:
            return kept[1]
        try:
            with Live(self.host, self.port) as live:
                found: float | None = round(session(live)[0], 2)
        except LiveError:
            found = None
        with self._lock:
            self._peeked = (now, found)
        return found

    def set_tempo(self, bpm: float) -> float | None:
        """Set Live's tempo now; Live's tempo before, or ``None`` when it was ``bpm``.
        Raises ``LiveError`` when Live does not answer."""
        if self.track is None:
            raise LiveError("Live is off: start the screen with --live-track")
        try:
            with Live(self.host, self.port) as live:
                before = set_tempo(live, bpm)
        except LiveError as error:
            self._failed(error)
            raise
        self._worked()
        with self._lock:
            self._peeked = None
        if before is not None:
            self._say(f"tempo set to {bpm:g} BPM (was {before:g})")
        return before

    def fire(self, clip_id: str) -> None:
        """Launch the clip's slot; raises ``LiveError`` with what went wrong."""
        if self.track is None:
            raise LiveError("Live is off: start the screen with --live-track")
        try:
            with Live(self.host, self.port) as live:
                fire_clip(live, self.track, DEFAULT_ROWS[clip_id])
        except LiveError as error:
            self._failed(error)
            raise
        self._worked()

    def play(self) -> None:
        """Start Live at the home verse (#24); raises ``LiveError`` with what went wrong."""
        if self.track is None:
            raise LiveError("Live is off: start the screen with --live-track")
        try:
            with Live(self.host, self.port) as live:
                play(live, self.track)
        except LiveError as error:
            self._failed(error)
            raise
        self._worked()
        self.note("Live plays home verse")
        self._say("play: home-verse")

    def reset(self) -> str:
        """Stop Live at the start (#24); the line that says which way was used."""
        if self.track is None:
            raise LiveError("Live is off: start the screen with --live-track")
        try:
            with Live(self.host, self.port) as live:
                line = reset(live, log=lambda said: self._say(f"reset: {said}"))
        except LiveError as error:
            self._failed(error)
            raise
        self._worked()
        self.note(line)
        self._say(f"reset: {line}")
        return line

    # --- sending ------------------------------------------------------------------------

    def send(self, clip_id: str, source: Path, bpm: float | None) -> None:
        """Copy the clip file now and send the copy once the sends before it are done.
        With ``bpm``, Live's tempo is set to it first when it differs."""
        found = mark(source)
        if not self.on or found is None:
            return
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")
        copy = self.sets / COPIES / f"{clip_id}.{stamp}.wav"
        try:
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, copy)
        except OSError as error:
            self._failed(LiveError(f"{clip_id}: could not copy the clip to send it ({error})"))
            return
        with self._lock:
            self._waiting += 1
            if self._thread is None:
                self._thread = threading.Thread(target=self._work, daemon=True)
                self._thread.start()
        self._queue.put((clip_id, copy, found, bpm))

    def send_all(self, folder: Path, clip_ids: Iterable[str], bpm: float | None) -> None:
        for clip_id in clip_ids:
            self.send(clip_id, folder / f"{clip_id}.wav", bpm)

    def _work(self) -> None:
        while True:
            clip_id, copy, found, bpm = self._queue.get()
            try:
                self._put(clip_id, copy, found, bpm)
            finally:
                with self._lock:
                    self._waiting -= 1

    def _put(self, clip_id: str, copy: Path, found: Mark, bpm: float | None) -> None:
        assert self.track is not None
        row = DEFAULT_ROWS[clip_id]
        try:
            with Live(self.host, self.port) as live:
                target = audio_track(live, self.track, [row])
                before = set_tempo(live, bpm) if bpm is not None else None
                put_clip(live, target, clip_id, row, copy)
        except LiveError as error:
            self._failed(error)
            return
        except Exception as error:  # a send must never stop the thread
            self._failed(LiveError(f"{type(error).__name__}: {error}"))
            return
        self._worked()
        with self._lock:
            self._sent[clip_id] = found
            if before is not None:
                self._note = f"Live's tempo set to {bpm:g} bpm (was {before:g})"
        if before is not None:
            self._say(f"tempo set to {bpm:g} BPM (was {before:g})")
        self._say(f"{clip_id}: row {row}")

    def wait(self, seconds: float = 10.0) -> None:
        """Wait until the sends asked for are done (for tests and for closing)."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            with self._lock:
                if self._waiting == 0:
                    return
            time.sleep(0.01)

    # --- reading ------------------------------------------------------------------------

    def state(self, folder: Path, ready: Iterable[str]) -> dict[str, Any]:
        """For the page: whether Live is on and reachable, and which ready clips of the
        set in ``folder`` are in Live as they are now."""
        with self._lock:
            sent = dict(self._sent)
            found: dict[str, Any] = {
                "on": self.on,
                "track": None if self.track is None else str(self.track),
                "reachable": self._reachable,
                "error": self._error,
                "note": self._note,
                "sending": self._waiting > 0,
            }
        found["clips"] = {k: sent.get(k) == mark(folder / f"{k}.wav") for k in ready}
        return found
