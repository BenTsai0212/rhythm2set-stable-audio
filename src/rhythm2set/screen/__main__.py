"""`python -m rhythm2set.screen`: the play-set screen with the set-making band block (#6).

Real generation reads `STABILITY_API_KEY` and costs credits; it is run by a person with
their own key. Without the key the page opens and shows the clips already made.
With ``--live-track`` the page drives Live through the ableton-mcp Remote Script (#14);
without it nothing is sent to Live. With a track, pads 15 and 16 of the MPC press Play
and Reset (#28; ``--play-pad``, ``--reset-pad``, 0 for none). ``--reset-delay <seconds>``
(off by default) makes Reset stop Live that long after it is asked for (#31).
"""

import argparse
import sys
import threading
import webbrowser
from collections.abc import Sequence
from pathlib import Path

from mpc_iml.screen.server import CONTROL_PORT, HTTP_PORT, REPLY_PORT, PortTaken

from rhythm2set.live import (
    DEFAULT_DRIVING_MOVE,
    DEFAULT_HOST,
    DEFAULT_PORT,
    DRIVING_MOVES,
    LiveError,
    driving_move,
)
from rhythm2set.screen.link import LiveLink
from rhythm2set.screen.pads import DEFAULT_PLAY_PAD, DEFAULT_RESET_PAD, pad_option
from rhythm2set.screen.server import SetScreen
from rhythm2set.screen.workshop import CURRENT, MOST_RESET_DELAY, Workshop, reset_delay


def main(argv: Sequence[str] | None = None, stop: threading.Event | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m rhythm2set.screen",
        description="The play-set screen, where the band block makes a set with Stable Audio 3.",
        epilog="Real generation reads STABILITY_API_KEY and costs credits.",
    )
    parser.add_argument(
        "--sets",
        type=Path,
        default=Path("sets"),
        help=f"where set folders live (the open set is <sets>/{CURRENT})",
    )
    parser.add_argument(
        "--bpm", type=float, default=88, help="tempo of a new set when Live cannot be asked"
    )
    parser.add_argument("--bars", type=int, default=8, help="bars of each clip of a new set")
    parser.add_argument("--port", type=int, default=HTTP_PORT, help="HTTP port of the page")
    parser.add_argument(
        "--engine-port", type=int, default=CONTROL_PORT, help="the engine's control port"
    )
    parser.add_argument(
        "--reply-port", type=int, default=REPLY_PORT, help="the port the screen listens on"
    )
    parser.add_argument(
        "--no-browser", action="store_true", help="do not open the page in the browser"
    )
    parser.add_argument(
        "--live-track",
        type=_track,
        help="the audio track (index or name) the clips go to; without it nothing is sent",
    )
    parser.add_argument("--live-host", default=DEFAULT_HOST, help="a loopback address")
    parser.add_argument("--live-port", type=int, default=DEFAULT_PORT)
    parser.add_argument(
        "--data", type=Path, help="the engine's data folder: a new set writes its set file there"
    )
    parser.add_argument("--engine-set", help="ask the engine for this set once it answers")
    parser.add_argument(
        "--driving-move",
        default=DEFAULT_DRIVING_MOVE,
        metavar="MOVE",
        help=f"the move a new set's set file leads to DRIVING with (default "
        f"{DEFAULT_DRIVING_MOVE}; one of {', '.join(DRIVING_MOVES)})",
    )
    parser.add_argument(
        "--play-pad",
        type=pad_option,
        default=DEFAULT_PLAY_PAD,
        metavar="PAD",
        help=f"the pad that presses Play when Live is on (default {DEFAULT_PLAY_PAD}; "
        "15, 16 or 0 for none)",
    )
    parser.add_argument(
        "--reset-pad",
        type=pad_option,
        default=DEFAULT_RESET_PAD,
        metavar="PAD",
        help=f"the pad that presses Reset when Live is on (default {DEFAULT_RESET_PAD}; "
        "15, 16 or 0 for none)",
    )
    parser.add_argument(
        "--reset-delay",
        default="0",
        metavar="SECONDS",
        help=f"stop Live this long after Reset is asked for (default 0: at once; "
        f"0 to {MOST_RESET_DELAY}, at most two decimals)",
    )
    args = parser.parse_args(argv)
    if args.play_pad != 0 and args.play_pad == args.reset_pad:
        parser.error(f"pad {args.play_pad} cannot be both --play-pad and --reset-pad")
    args.sets = args.sets.resolve()
    try:
        delay = reset_delay(args.reset_delay)
    except ValueError as problem:
        print(f"error: --reset-delay: {problem}", file=sys.stderr)
        return 2
    try:
        driving_move(args.driving_move)
        link = LiveLink(args.sets, args.live_track, args.live_host, args.live_port)
    except LiveError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    workshop = Workshop(
        args.sets,
        args.bpm,
        args.bars,
        link=link,
        data=args.data,
        move=args.driving_move,
        reset_delay=delay,
    )
    screen = SetScreen(
        workshop,
        args.port,
        args.engine_port,
        args.reply_port,
        choose=args.engine_set,
        play_pad=args.play_pad,
        reset_pad=args.reset_pad,
    )
    try:
        screen.start()
    except PortTaken as error:
        print(error, file=sys.stderr)
        return 2
    print(f"screen: {screen.url} (set folder {workshop.folder}; Ctrl-C to stop)", flush=True)
    if link.on:
        print(f"live: clips go to track {args.live_track}", flush=True)
        buttons = [f"pad {pad} is {name}" for name, pad in screen.pads.pads.items() if pad]
        if buttons:
            print(f"pads: {', '.join(buttons)}", flush=True)
        if delay > 0:
            print(f"reset: Live stops {delay:g} s after Reset is asked for", flush=True)
    else:
        print("live: off; add --live-track <index or name> to send clips to Live", flush=True)
    if not args.no_browser:
        webbrowser.open(screen.url)
    try:
        (stop or threading.Event()).wait()
    except KeyboardInterrupt:
        pass
    finally:
        screen.close()
    return 0


def _track(value: str) -> int | str:
    return int(value) if value.isdigit() else value


if __name__ == "__main__":
    sys.exit(main())
