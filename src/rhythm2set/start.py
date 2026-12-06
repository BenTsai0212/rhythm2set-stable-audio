"""Start everything for a set played from the drums (#14):

    uv run python -m rhythm2set.start --live-track <index or name>

1. checks that the ports of the engine and the screen are free (6450, 6451, 6452);
2. opens the Live set given with ``--live-set`` (macOS ``open``), if any;
3. writes the set file ``rhythm2set.json`` to ``<data>/sets/`` with the open set's tempo
   and the move that leads to DRIVING (``--driving-move``, default ``hats-16ths``, #23);
4. starts the engine with the ``play-set`` preset, the clock and a takes folder;
5. starts ``rhythm2set.screen`` with the sets folder and the Live track, which asks the
   engine for the set ``rhythm2set`` once the engine answers; ``--play-pad`` and
   ``--reset-pad`` (the MPC pads that press Play and Reset, 15 and 16) are passed on (#28),
   and ``--reset-delay`` when it is not 0 (off by default, #31).

Ctrl-C stops both; when one stops by itself, the other is stopped too. Nothing here
names a personal path: the Live set and the track come from options or from the
environment variables ``RHYTHM2SET_LIVE_SET`` and ``RHYTHM2SET_LIVE_TRACK`` (and the move
from ``RHYTHM2SET_DRIVING_MOVE``, the Reset delay from ``RHYTHM2SET_RESET_DELAY``). It is run
by a person with the MPC and Live; agents and CI only test its checks.
"""

import argparse
import os
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Protocol, TextIO

from rhythm2set.generate import SetupError, load_record
from rhythm2set.live import (
    DEFAULT_DRIVING_MOVE,
    DRIVING_MOVES,
    LiveError,
    driving_move,
    install_set_file,
)
from rhythm2set.screen.pads import DEFAULT_PLAY_PAD, DEFAULT_RESET_PAD, pad_option
from rhythm2set.screen.workshop import MOST_RESET_DELAY, reset_delay

SET_NAME = "rhythm2set"
PORTS: tuple[tuple[int, int, str], ...] = (
    (6450, socket.SOCK_DGRAM, "the engine's control port"),
    (6451, socket.SOCK_DGRAM, "the screen's reply port"),
    (6452, socket.SOCK_STREAM, "the screen's page"),
)
TRACK_VARIABLE = "RHYTHM2SET_LIVE_TRACK"
LIVE_SET_VARIABLE = "RHYTHM2SET_LIVE_SET"
MOVE_VARIABLE = "RHYTHM2SET_DRIVING_MOVE"
RESET_DELAY_VARIABLE = "RHYTHM2SET_RESET_DELAY"


class Child(Protocol):
    def poll(self) -> int | None: ...
    def terminate(self) -> None: ...
    def kill(self) -> None: ...
    def wait(self, timeout: float | None = None) -> int: ...


def in_use(port: int, kind: int) -> bool:
    """Whether ``port`` on 127.0.0.1 is in use, probed the way it is bound afterwards (#21).

    The screen's page (TCP) is served with address reuse, so the probe sets
    ``SO_REUSEADDR`` too: connections the page left in TIME_WAIT after the last run do
    not count, a live listener still does. A connection that succeeds also counts, for a
    listener the bind alone would not see. The UDP ports are bound plainly, as the
    engine and the screen bind them.
    """
    with socket.socket(socket.AF_INET, kind) as probe:
        if kind == socket.SOCK_STREAM:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return True
    if kind != socket.SOCK_STREAM:
        return False
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
        client.settimeout(0.5)
        return client.connect_ex(("127.0.0.1", port)) == 0


def taken(ports: Sequence[tuple[int, int, str]] = PORTS) -> list[str]:
    """The ports in use on 127.0.0.1, each as ``<port> (<what>)``."""
    return [f"{port} ({what})" for port, kind, what in ports if in_use(port, kind)]


def commands(args: argparse.Namespace) -> tuple[list[str], list[str]]:
    """The engine's and the screen's command lines."""
    takes = args.takes or args.data / "takes"
    engine = [sys.executable, "-m", "mpc_iml.engine", str(args.data)]
    engine += ["--preset", "play-set", "--clock", "--takes", str(takes)]
    screen = [sys.executable, "-m", "rhythm2set.screen", "--sets", str(args.sets)]
    screen += ["--data", str(args.data), "--engine-set", SET_NAME]
    screen += ["--driving-move", args.driving_move]
    screen += ["--play-pad", str(args.play_pad), "--reset-pad", str(args.reset_pad)]
    if reset_delay(args.reset_delay) > 0:
        screen += ["--reset-delay", args.reset_delay.strip()]
    if args.live_track:
        screen += ["--live-track", args.live_track]
    if args.no_browser:
        screen.append("--no-browser")
    return engine, screen


def set_tempo(sets: Path) -> float | None:
    """The tempo of the open set, if there is one."""
    try:
        bpm = load_record(sets / "current").get("bpm")
    except (SetupError, ValueError, OSError):
        return None
    return float(bpm) if bpm is not None else None


def parser(environ: Mapping[str, str]) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m rhythm2set.start",
        description="Start the engine (play-set) and the screen for a Rhythm2Set set.",
    )
    p.add_argument("--sets", type=Path, default=Path("sets"), help="where set folders live")
    p.add_argument(
        "--data", type=Path, default=Path("mpc-iml-data"), help="the engine's data folder"
    )
    p.add_argument("--takes", type=Path, help="the engine's takes folder (default <data>/takes)")
    p.add_argument(
        "--live-track",
        default=environ.get(TRACK_VARIABLE) or None,
        help=f"the audio track for the clips, index or name (or {TRACK_VARIABLE})",
    )
    p.add_argument(
        "--live-set",
        type=Path,
        default=Path(environ[LIVE_SET_VARIABLE]) if environ.get(LIVE_SET_VARIABLE) else None,
        help=f"a Live set to open first (macOS; or {LIVE_SET_VARIABLE})",
    )
    p.add_argument(
        "--driving-move",
        default=environ.get(MOVE_VARIABLE) or DEFAULT_DRIVING_MOVE,
        metavar="MOVE",
        help=f"the move that leads to DRIVING (default {DEFAULT_DRIVING_MOVE}, or "
        f"{MOVE_VARIABLE}; one of {', '.join(DRIVING_MOVES)})",
    )
    p.add_argument(
        "--play-pad",
        type=pad_option,
        default=DEFAULT_PLAY_PAD,
        metavar="PAD",
        help=f"the pad that presses Play (default {DEFAULT_PLAY_PAD}; 15, 16 or 0 for none)",
    )
    p.add_argument(
        "--reset-pad",
        type=pad_option,
        default=DEFAULT_RESET_PAD,
        metavar="PAD",
        help=f"the pad that presses Reset (default {DEFAULT_RESET_PAD}; 15, 16 or 0 for none)",
    )
    p.add_argument(
        "--reset-delay",
        default=environ.get(RESET_DELAY_VARIABLE) or "0",
        metavar="SECONDS",
        help=f"stop Live this long after Reset is asked for (default 0: at once, or "
        f"{RESET_DELAY_VARIABLE}; 0 to {MOST_RESET_DELAY}, at most two decimals)",
    )
    p.add_argument("--no-browser", action="store_true", help="do not open the page")
    return p


def stop(children: Sequence[Child], seconds: float = 5.0) -> None:
    for child in children:
        if child.poll() is None:
            child.terminate()
    for child in children:
        try:
            child.wait(seconds)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] = os.environ,
    spawn: Callable[[list[str]], Child] = subprocess.Popen,
    ports: Sequence[tuple[int, int, str]] = PORTS,
    out: TextIO | None = None,
    tick: float = 0.5,
) -> int:
    out = out or sys.stdout
    p = parser(environ)
    args = p.parse_args(argv)
    if args.play_pad != 0 and args.play_pad == args.reset_pad:
        p.error(f"pad {args.play_pad} cannot be both --play-pad and --reset-pad")
    args.sets = args.sets.resolve()
    try:
        driving_move(args.driving_move)
    except LiveError as problem:
        print(f"error: --driving-move: {problem}", file=out)
        return 2
    try:
        reset_delay(args.reset_delay)
    except ValueError as problem:
        print(f"error: --reset-delay: {problem}", file=out)
        return 2
    busy = taken(ports)
    if busy:
        print(f"error: in use: {', '.join(busy)}; stop what uses them first", file=out)
        return 2
    if args.live_set is not None:
        if not args.live_set.is_file():
            print(f"error: no Live set at {args.live_set}", file=out)
            return 2
        if sys.platform == "darwin":
            subprocess.run(["open", str(args.live_set)], check=False)
        else:
            print(f"open {args.live_set} in Live", file=out)
    if not args.live_track:
        print(f"live: no track; add --live-track or set {TRACK_VARIABLE}", file=out)
    try:
        install_set_file(args.data, False, out, set_tempo(args.sets), args.driving_move)
    except (LiveError, OSError) as problem:
        print(f"warning: set file not written: {problem}", file=out)
    engine, screen = commands(args)
    children: list[Child] = [spawn(engine)]
    try:
        children.append(spawn(screen))
        print("started the engine and the screen; Ctrl-C stops both", file=out, flush=True)
        while all(child.poll() is None for child in children):
            time.sleep(tick)
        print("one of them stopped; stopping the other", file=out)
    except KeyboardInterrupt:
        pass
    finally:
        stop(children)
    return 0


if __name__ == "__main__":
    sys.exit(main())
