"""Pads 15 and 16 of the MPC as the page's Play and Reset (#28).

In the toolkit's ``play-set`` the control pads 15 and 16 are never read as drums, and
the engine's state replies carry ``pad-hits``: the number of hits of pads 1 to 16 since
the preset was loaded, sent again after every hit. `PadButtons` watches that reply:
when the count of the Play pad goes up it asks for Play, when the count of the Reset pad
goes up it asks for Reset, one press each whatever the velocity.

Only a count that goes up while the screen runs acts. The counts of the first reply,
and of a reply in which any count went down (the engine started again), are only the
starting point. Several hits of one pad seen in one reply act once.
"""

import argparse
import threading
from collections.abc import Sequence
from typing import Any

PAD_HITS = "/mpciml/preset/play-set/pad-hits"
PADS = 16
CONTROL_PADS = (15, 16)
"""The pads that are not drums in ``play-set``; the only ones that can be buttons."""
DEFAULT_PLAY_PAD = 15
DEFAULT_RESET_PAD = 16


def pad_option(value: str) -> int:
    """``--play-pad`` and ``--reset-pad``: 15, 16, or 0 for none."""
    try:
        pad = int(value)
    except ValueError:
        pad = -1
    if pad != 0 and pad not in CONTROL_PADS:
        raise argparse.ArgumentTypeError(
            f"{value!r}: only pads 15 and 16 (or 0 for none); the other pads are drums"
        )
    return pad


def counts(args: Sequence[Any]) -> list[int] | None:
    """The sixteen counts of a ``pad-hits`` reply; ``None`` when it is not one."""
    if len(args) < PADS:
        return None
    found = []
    for arg in args[:PADS]:
        if isinstance(arg, bool) or not isinstance(arg, int | float):
            return None
        found.append(int(arg))
    return found


class PadButtons:
    """Which of ``play`` and ``reset`` a ``pad-hits`` reply asks for."""

    def __init__(self, play_pad: int = DEFAULT_PLAY_PAD, reset_pad: int = DEFAULT_RESET_PAD):
        for pad in (play_pad, reset_pad):
            if pad != 0 and pad not in CONTROL_PADS:
                raise ValueError(f"pad {pad}: only pads 15 and 16 (or 0 for none)")
        if play_pad != 0 and play_pad == reset_pad:
            raise ValueError(f"pad {play_pad} cannot be both Play and Reset")
        self.pads = {"play": play_pad, "reset": reset_pad}
        """The pad of each button, 1 to 16; 0 for none."""
        self._lock = threading.Lock()
        self._start: list[int] | None = None

    def heard(self, args: Sequence[Any]) -> list[str]:
        """The buttons this reply presses, in the order ``play``, ``reset``."""
        found = counts(args)
        if found is None:
            return []
        with self._lock:
            before, self._start = self._start, found
        if before is None or any(n < b for n, b in zip(found, before, strict=True)):
            return []
        return [
            name for name, pad in self.pads.items() if pad != 0 and found[pad - 1] > before[pad - 1]
        ]
