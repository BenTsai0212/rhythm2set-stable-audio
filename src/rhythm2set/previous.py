"""Go back one version of a clip in a set folder; calls no API.

uv run python -m rhythm2set.previous <folder> <clip>
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from rhythm2set.generate import CLIP_IDS, SetupError, load_record, previous


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="python -m rhythm2set.previous",
        description="Make the previous version of a clip the current one.",
    )
    p.add_argument("folder", type=Path, help="the set folder")
    p.add_argument("clip", choices=CLIP_IDS)
    args = p.parse_args(argv)
    try:
        version = previous(args.folder, args.clip)
    except SetupError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(f"{args.clip}: version {version} is current")
    stale = [key for key, e in load_record(args.folder)["clips"].items() if e.get("stale")]
    if stale:
        print(f"out of date (made from another version of their source): {', '.join(stale)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
