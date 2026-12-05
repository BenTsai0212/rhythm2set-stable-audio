"""Send the clips of a set into Ableton Live, and install the set file for play-set.

    uv run python -m rhythm2set.live check
    uv run python -m rhythm2set.live send <set folder> --track <index or name> [--set-tempo]
    uv run python -m rhythm2set.live set-file [--data mpc-iml-data] [--tempo <bpm>]
        [--driving-move <move>]

Live is reached through the Remote Script of ahujasid/ableton-mcp, which listens on
TCP 127.0.0.1:9877: a request is one JSON object, the reply is one JSON object. The
socket takes unauthenticated commands, so only a loopback host is accepted. The
commands that reach Live are run by a person with Live open.
"""

import argparse
import ipaddress
import json
import re
import socket
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from types import TracebackType
from typing import Any, TextIO

from rhythm2set.generate import CLIP_IDS, SetupError, load_record

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 9877
TIMEOUT = 10.0
CREATE_TIMEOUT = 60.0
"""``create_audio_clip`` can take long."""
DEFAULT_ROWS: Mapping[str, int] = {clip_id: row for row, clip_id in enumerate(CLIP_IDS)}
"""The scene row of each clip, from the top; the notes of ``rhythm2set.json`` follow them."""
SET_FILE = "rhythm2set.json"
LAID_BACK_MOVE = "half-time"
"""The move that leads to LAID BACK; it is not a choice for DRIVING."""
DEFAULT_DRIVING_MOVE = "hats-16ths"
"""The move that leads to DRIVING unless another is chosen (#23): only hats on 16ths."""
CAPTIONS: Mapping[str, str] = {
    "half-time": "play half-time",
    "double-time": "play double-time",
    "four-on-the-floor": "play four-on-the-floor",
    "hats-16ths": "play 16th hats",
    "hats-8ths": "play 8th hats",
    "lighter": "play softer",
    "heavier": "play harder",
}
"""What the page says under a column for the move that leads to it."""
DRIVING_MOVES: tuple[str, ...] = tuple(m for m in CAPTIONS if m != LAID_BACK_MOVE)
"""The toolkit's moves that can lead to DRIVING: not LAID BACK's and not ``varied``."""
_DESCRIBED: Mapping[str, str] = {
    "double-time": "double-time",
    "four-on-the-floor": "four on the floor",
    "hats-16ths": "16th hats",
    "hats-8ths": "8th hats",
    "lighter": "lighter playing",
    "heavier": "heavier playing",
}
"""How the set file's description ends for each DRIVING move: ``driving with <...>.``"""

# The Remote Script's command names used here, in one place (#24). Its handshake does not
# list every command it takes, so the playhead command is tried and may be refused.
FIRE_CLIP = "fire_clip"
START_PLAYBACK = "start_playback"
STOP_PLAYBACK = "stop_playback"
SET_PLAYHEAD = "set_arrangement_time"
"""Takes ``{"time": <beats>}``; the MCP server's tool of the same name."""
HOME_CLIP = "home-verse"
"""The clip Play starts Live at (#24)."""
STOPPED_AT_START = "Live stopped at the start"
STOPPED_TWICE = "Live stopped (sent stop twice; check that Live is at 1.1.1)"


class LiveError(Exception):
    """Live cannot be reached, refused a command, or the request cannot be done."""


class Refused(LiveError):
    """Live answered the command with an error (``status: error``), whatever it said."""


class UnknownCommand(Refused):
    """The Remote Script answered that it does not know the command."""


def check_host(host: str) -> None:
    if host == "localhost":
        return
    try:
        loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = False
    if not loopback:
        raise LiveError(
            f"--host {host!r} is not a loopback address; Live's socket takes "
            "unauthenticated commands, so only 127.0.0.1, ::1 or localhost are allowed"
        )


class Live:
    """One connection to the Remote Script."""

    def __init__(self, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> None:
        check_host(host)
        self.host = host
        self.port = port
        try:
            self._sock = socket.create_connection((host, port), timeout=TIMEOUT)
        except OSError as error:
            raise LiveError(
                f"cannot reach Live at {host}:{port} ({error}); is Live open with the "
                "ableton-mcp Remote Script selected as a Control Surface?"
            ) from error

    def __enter__(self) -> "Live":
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        value: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self._sock.close()

    def request(
        self, command: str, params: Mapping[str, Any] | None = None, timeout: float = TIMEOUT
    ) -> Any:
        message = json.dumps({"type": command, "params": dict(params or {})})
        buffer = b""
        try:
            self._sock.settimeout(timeout)
            self._sock.sendall(message.encode("utf-8"))
            while True:
                chunk = self._sock.recv(65536)
                if not chunk:
                    raise LiveError(f"Live closed the connection before answering {command}")
                buffer += chunk
                try:
                    reply = json.loads(buffer.decode("utf-8"))
                except ValueError:
                    continue
                break
        except OSError as error:
            raise LiveError(f"{command}: no answer from Live ({error})") from error
        if not isinstance(reply, dict):
            raise LiveError(f"{command}: Live's answer is not a JSON object")
        if reply.get("status") == "error":
            said = str(reply.get("message", "no message"))
            kind = UnknownCommand if "unknown command" in said.lower() else Refused
            raise kind(f"Live refused {command}: {said}")
        if reply.get("status") != "success":
            raise LiveError(f"{command}: unexpected answer from Live: {reply!r}")
        return reply.get("result")


@dataclass(frozen=True)
class Track:
    index: int
    name: str
    audio: bool
    slots: tuple[bool, ...]
    """For each clip slot from the top: whether it has a clip."""


def session(live: Live) -> tuple[float, int]:
    """Live's tempo and number of tracks."""
    info = live.request("get_session_info")
    return float(info["tempo"]), int(info["track_count"])


def track_info(live: Live, index: int) -> Track:
    info = live.request("get_track_info", {"track_index": index})
    slots = sorted(info.get("clip_slots", []), key=lambda slot: int(slot["index"]))
    return Track(
        index=index,
        name=str(info.get("name", "")),
        audio=bool(info.get("is_audio_track")),
        slots=tuple(bool(slot.get("has_clip")) for slot in slots),
    )


def set_tempo(live: Live, bpm: float) -> float | None:
    """Set Live's tempo to ``bpm`` when it differs; Live's tempo before, or ``None``."""
    tempo, _ = session(live)
    if abs(tempo - bpm) <= 0.005:
        return None
    live.request("set_tempo", {"tempo": bpm})
    return tempo


def find_track(live: Live, track: int | str, count: int) -> Track:
    if isinstance(track, int):
        if not 0 <= track < count:
            raise LiveError(f"there is no track {track}; Live has tracks 0 to {count - 1}")
        return track_info(live, track)
    found = [info for info in (track_info(live, i) for i in range(count)) if info.name == track]
    if not found:
        raise LiveError(f"there is no track named {track!r}; see `live check`")
    if len(found) > 1:
        indexes = ", ".join(str(info.index) for info in found)
        raise LiveError(f"tracks {indexes} are all named {track!r}; give the index instead")
    return found[0]


@dataclass(frozen=True)
class SentClip:
    clip: str
    row: int
    path: Path
    replaced: bool


def audio_track(live: Live, track: int | str, rows: Sequence[int]) -> Track:
    """The track to put clips in, checked: an audio track with a slot for every row."""
    _, count = session(live)
    target = find_track(live, track, count)
    if not target.audio:
        raise LiveError(f"track {target.index} ({target.name}) is not an audio track")
    for row in rows:
        if row >= len(target.slots):
            raise LiveError(
                f"track {target.index} has {len(target.slots)} clip slots; "
                f"row {row} needs more scenes in Live"
            )
    return target


def put_clip(live: Live, target: Track, clip_id: str, row: int, path: Path) -> SentClip:
    """Put the file at ``path`` into ``row`` of ``target``, replacing what is there.
    Live refuses a relative path, so the path sent is always absolute (#18)."""
    where = {"track_index": target.index, "clip_index": row}
    replaced = target.slots[row]
    if replaced:
        live.request("delete_clip", where)
    path = path.resolve()
    live.request("create_audio_clip", {**where, "path": str(path)}, CREATE_TIMEOUT)
    live.request("set_clip_name", {**where, "name": clip_id})
    return SentClip(clip_id, row, path, replaced)


def fire_clip(live: Live, track: int | str, row: int) -> Track:
    """Launch the clip in ``row`` of ``track``; Live's launch quantisation decides when."""
    target = audio_track(live, track, [row])
    if not target.slots[row]:
        raise LiveError(f"track {target.index} has no clip in row {row}")
    live.request(FIRE_CLIP, {"track_index": target.index, "clip_index": row})
    return target


def play(live: Live, track: int | str) -> Track:
    """Launch the home verse in ``track`` and make sure the transport runs (#24)."""
    row = DEFAULT_ROWS[HOME_CLIP]
    target = audio_track(live, track, [row])
    if not target.slots[row]:
        raise LiveError(f"{HOME_CLIP} is not in Live (track {target.index}, row {row} is empty)")
    live.request(FIRE_CLIP, {"track_index": target.index, "clip_index": row})
    live.request(START_PLAYBACK)
    return target


def reset(live: Live, log: Callable[[str], None] | None = None) -> str:
    """Stop the transport and put the playhead at the start; Live stays stopped and the
    clips stay in their slots (#24). The engine begins its map again at the next clock
    Start, which Live sends when it starts from the beginning.

    When Live refuses the playhead command, whatever its message (the installed Remote
    Script may not know it, or may not take its parameter), a second stop is sent
    instead, as pressing Live's stop button twice does, and the refusal goes to ``log``.
    A Live that does not answer still fails. Returns the line for the page."""
    live.request(STOP_PLAYBACK)
    try:
        live.request(SET_PLAYHEAD, {"time": 0.0})
    except Refused as refusal:
        if log is not None:
            log(str(refusal))
        live.request(STOP_PLAYBACK)
        return STOPPED_TWICE
    return STOPPED_AT_START


def clips_to_send(
    folder: Path, only: Sequence[str] = (), scenes: Mapping[str, int] | None = None
) -> list[tuple[str, int, Path]]:
    """The clips to send with their scene rows and absolute paths; checks the files."""
    if not (folder / "set.json").exists():
        raise LiveError(f"{folder} has no set.json; make the set with rhythm2set.generate")
    try:
        record = load_record(folder)
    except SetupError as error:
        raise LiveError(str(error)) from error
    rows = {**DEFAULT_ROWS, **(scenes or {})}
    chosen = [clip_id for clip_id in CLIP_IDS if not only or clip_id in only]
    planned: list[tuple[str, int, Path]] = []
    for clip_id in chosen:
        entry = record["clips"].get(clip_id)
        path = (folder / (entry["file"] if entry else f"{clip_id}.wav")).resolve()
        if entry is None or not path.is_file():
            raise LiveError(f"{clip_id}: no file in {folder}; make it first or leave it out")
        planned.append((clip_id, rows[clip_id], path))
    taken: dict[int, str] = {}
    for clip_id, row, _ in planned:
        if row in taken:
            raise LiveError(f"{taken[row]} and {clip_id} would both go to scene row {row}")
        taken[row] = clip_id
    return planned


def send_clips(
    folder: Path,
    track: int | str,
    *,
    only: Sequence[str] = (),
    scenes: Mapping[str, int] | None = None,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    out: TextIO | None = None,
    tempo: bool = False,
) -> list[SentClip]:
    """Put the clips of the set in ``folder`` into the clip slots of one audio track.

    Everything is checked before the first change: the files, the connection, that the
    track exists, is an audio track and has a slot for every row. With ``tempo``, Live's
    tempo is set to the set's when it differs; otherwise a difference is only warned of.
    """
    check_host(host)
    planned = clips_to_send(folder, only, scenes)
    record = load_record(folder)
    sent: list[SentClip] = []
    with Live(host, port) as live:
        target = audio_track(live, track, [row for _, row, _ in planned])
        bpm = record.get("bpm")
        if bpm is not None:
            if tempo:
                before = set_tempo(live, float(bpm))
                if out is not None and before is not None:
                    print(f"Live's tempo set to {float(bpm):g} BPM (was {before:g})", file=out)
            else:
                live_tempo, _ = session(live)
                if out is not None and abs(live_tempo - float(bpm)) > 0.005:
                    print(
                        f"warning: Live's tempo is {live_tempo:g} BPM; the set is "
                        f"{float(bpm):g} BPM (--set-tempo sets it)",
                        file=out,
                    )
        for clip_id, row, path in planned:
            one = put_clip(live, target, clip_id, row, path)
            sent.append(one)
            if out is not None:
                how = "replaced" if one.replaced else "new"
                print(f"{clip_id}: track {target.index}, row {row} ({how})", file=out, flush=True)
    return sent


def check(host: str, port: int, out: TextIO) -> None:
    with Live(host, port) as live:
        tempo, count = session(live)
        print(f"Live at {host}:{port}, tempo {tempo:g} BPM, {count} tracks", file=out)
        for index in range(count):
            info = track_info(live, index)
            kind = "audio" if info.audio else "MIDI"
            print(f"{index}: {info.name} ({kind}, {len(info.slots)} clip slots)", file=out)


_TEMPO = re.compile(r'"tempo": [0-9.]+')


def driving_move(value: str) -> str:
    """``value`` when it is a move that can lead to DRIVING; otherwise one line naming
    the choices (#23)."""
    if value not in DRIVING_MOVES:
        raise LiveError(
            f"{value!r} cannot lead to DRIVING; choose one of: {', '.join(DRIVING_MOVES)}"
        )
    return value


def set_file_text(tempo: float | None = None, move: str = DEFAULT_DRIVING_MOVE) -> str:
    """The packaged set file, with ``tempo`` (rounded to two decimals) when given and
    ``move`` leading to DRIVING."""
    text = resources.files("rhythm2set").joinpath(SET_FILE).read_text(encoding="utf-8")
    if move != DEFAULT_DRIVING_MOVE:
        driving_move(move)
        text = text.replace(f'"move": "{DEFAULT_DRIVING_MOVE}"', f'"move": "{move}"', 1)
        text = text.replace(
            f"driving with {_DESCRIBED[DEFAULT_DRIVING_MOVE]}.",
            f"driving with {_DESCRIBED[move]}.",
            1,
        )
    if tempo is None:
        return text
    return _TEMPO.sub(f'"tempo": {round(tempo, 2):g}', text, count=1)


def _ours(text: str) -> bool:
    """Whether ``text`` is the packaged set file, whatever its tempo and DRIVING move."""
    try:
        found = json.loads(text)
    except ValueError:
        return False
    if not isinstance(found, dict):
        return False
    for move in DRIVING_MOVES:
        packaged = json.loads(set_file_text(move=move))
        if {**found, "tempo": 0} == {**packaged, "tempo": 0}:
            return True
    return False


def moves_in(data: Path | None, fallback: str = DEFAULT_DRIVING_MOVE) -> dict[str, str]:
    """The moves that lead to LAID BACK and DRIVING in the set file in ``<data>/sets/``,
    or ``half-time`` and ``fallback`` when there is no readable set file."""
    moves = {"laid-back": LAID_BACK_MOVE, "driving": fallback}
    if data is None:
        return moves
    try:
        found = json.loads((data / "sets" / SET_FILE).read_text(encoding="utf-8"))
        variants = found["variants"]
        read = {v["name"]: v.get("move") for v in variants if isinstance(v, dict)}
    except (OSError, ValueError, KeyError, TypeError):
        return moves
    for name in moves:
        move = read.get(name)
        if isinstance(move, str) and move in CAPTIONS:
            moves[name] = move
    return moves


def install_set_file(
    data: Path,
    force: bool,
    out: TextIO | None = None,
    tempo: float | None = None,
    move: str = DEFAULT_DRIVING_MOVE,
) -> Path:
    """Write the set file to ``<data>/sets/``. A copy that differs from the packaged one
    in more than its tempo and DRIVING move (one edited by hand) is only replaced with
    ``force``."""
    text = set_file_text(tempo, move)
    target = data / "sets" / SET_FILE
    if target.exists() and not force:
        current = target.read_text(encoding="utf-8")
        if current != text and not _ours(current):
            raise LiveError(f"{target} exists and differs; add --force to replace it")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    if out is not None:
        print(f"wrote {target}", file=out)
    return target


# --- command line ---------------------------------------------------------------------


def _track(value: str) -> int | str:
    return int(value) if value.isdigit() else value


def _scenes(values: Sequence[str]) -> dict[str, int]:
    scenes: dict[str, int] = {}
    for value in values:
        clip_id, sep, row = value.partition("=")
        if not sep or clip_id not in CLIP_IDS or not row.isdigit():
            raise LiveError(
                f"--scenes takes <clip id>=<row> with a row from 0, got {value!r}; "
                f"clips: {', '.join(CLIP_IDS)}"
            )
        scenes[clip_id] = int(row)
    return scenes


def parser() -> argparse.ArgumentParser:
    connection = argparse.ArgumentParser(add_help=False)
    connection.add_argument("--host", default=DEFAULT_HOST, help="a loopback address")
    connection.add_argument("--port", type=int, default=DEFAULT_PORT)
    p = argparse.ArgumentParser(
        prog="python -m rhythm2set.live",
        description="Send the clips of a set into Ableton Live (through ableton-mcp).",
    )
    commands = p.add_subparsers(dest="command", required=True)
    commands.add_parser(
        "check", parents=[connection], help="print Live's tempo and tracks; change nothing"
    )
    send = commands.add_parser(
        "send", parents=[connection], help="load the clips into one audio track"
    )
    send.add_argument("folder", type=Path, help="the set folder (with set.json)")
    send.add_argument("--track", required=True, type=_track, help="index or name")
    send.add_argument("--only", nargs="+", choices=CLIP_IDS, default=[], metavar="CLIP")
    send.add_argument("--scenes", action="append", default=[], metavar="CLIP=ROW")
    send.add_argument(
        "--set-tempo", action="store_true", help="set Live's tempo to the set's when it differs"
    )
    set_file = commands.add_parser("set-file", help=f"copy {SET_FILE} to <data>/sets/")
    set_file.add_argument("--data", type=Path, default=Path("mpc-iml-data"))
    set_file.add_argument("--force", action="store_true", help="replace a different file")
    set_file.add_argument("--tempo", type=float, help="the tempo written into the set file")
    set_file.add_argument(
        "--driving-move",
        default=DEFAULT_DRIVING_MOVE,
        metavar="MOVE",
        help=f"the move that leads to DRIVING (default {DEFAULT_DRIVING_MOVE}; "
        f"one of {', '.join(DRIVING_MOVES)})",
    )
    return p


def main(
    argv: Sequence[str] | None = None, *, out: TextIO | None = None, err: TextIO | None = None
) -> int:
    out = out or sys.stdout
    err = err or sys.stderr
    args = parser().parse_args(argv)
    try:
        if args.command == "check":
            check(args.host, args.port, out)
        elif args.command == "send":
            scenes = _scenes(args.scenes)
            send_clips(
                args.folder,
                args.track,
                only=args.only,
                scenes=scenes,
                host=args.host,
                port=args.port,
                out=out,
                tempo=args.set_tempo,
            )
        else:
            move = driving_move(args.driving_move)
            install_set_file(args.data, args.force, out, args.tempo, move)
    except LiveError as error:
        print(f"error: {error}", file=err)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
