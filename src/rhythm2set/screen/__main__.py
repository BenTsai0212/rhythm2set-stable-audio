"""`python -m rhythm2set.screen`: the play-set screen with the set-making band block (#6).

Real generation reads `STABILITY_API_KEY` and costs credits; it is run by a person with
their own key. Without the key the page opens and shows the clips already made.
"""

import argparse
import sys
import threading
import webbrowser
from collections.abc import Sequence
from pathlib import Path

from mpc_iml.screen.server import CONTROL_PORT, HTTP_PORT, REPLY_PORT, PortTaken

from rhythm2set.screen.server import SetScreen
from rhythm2set.screen.workshop import CURRENT, Workshop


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
    parser.add_argument("--bpm", type=float, default=88, help="tempo of a new set")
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
    args = parser.parse_args(argv)
    workshop = Workshop(args.sets, args.bpm, args.bars)
    screen = SetScreen(workshop, args.port, args.engine_port, args.reply_port)
    try:
        screen.start()
    except PortTaken as error:
        print(error, file=sys.stderr)
        return 2
    print(f"screen: {screen.url} (set folder {workshop.folder}; Ctrl-C to stop)", flush=True)
    if not args.no_browser:
        webbrowser.open(screen.url)
    try:
        (stop or threading.Event()).wait()
    except KeyboardInterrupt:
        pass
    finally:
        screen.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
