"""The library of sets in the sets folder (#27): list them, mark one used, pin one, and
put the least recently used ones away in ``old/``.

A set is a folder of the sets folder with a readable record (``set.json``) and all six
clips. The open set is ``current``; ``new`` (a set being made), ``live`` (the copies
sent to Live) and ``old`` (sets put away) are not sets. A folder is never named from a
description: the identifier of a set is its folder's name as found here, and only a
name found here is ever used.

Each set keeps its last-used time and its pin in ``library.json`` beside its record,
so they move with the folder and survive a restart. A set without that file was last
used when it was last made: the newest ``made_at`` in its record, else the folder's
modification time. Nothing is deleted: a set put away is moved to ``old/``.
"""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from rhythm2set.generate import CLIP_IDS, SetupError, load_record

CURRENT = "current"
NEW = "new"
OLD = "old"
COPIES = "live"
NOT_SETS = frozenset({NEW, OLD, COPIES})
FILE = "library.json"
FORMAT = "rhythm2set-library"
KEEP = 5
"""Unpinned sets kept besides the open one."""
NAME_LENGTH = 40


@dataclass(frozen=True)
class Entry:
    id: str
    folder: Path
    description: str
    bpm: float
    bars: int
    used: datetime
    pinned: bool

    @property
    def open(self) -> bool:
        return self.id == CURRENT


def now() -> datetime:
    return datetime.now(UTC)


def _when(text: Any) -> datetime | None:
    if not isinstance(text, str):
        return None
    try:
        found = datetime.fromisoformat(text)
    except ValueError:
        return None
    return found if found.tzinfo is not None else found.replace(tzinfo=UTC)


def _made(record: dict[str, Any]) -> datetime | None:
    """The newest ``made_at`` in the record, current versions and earlier ones."""
    times: list[datetime] = []
    for entry in record["clips"].values():
        for one in (entry, *entry.get("earlier", [])):
            found = _when(one.get("made_at")) if isinstance(one, dict) else None
            if found is not None:
                times.append(found)
    return max(times, default=None)


def _own(folder: Path) -> dict[str, Any]:
    try:
        found = json.loads((folder / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) and found.get("format") == FORMAT else {}


def _write(folder: Path, used: datetime, pinned: bool) -> None:
    data = {"format": FORMAT, "used": used.isoformat(), "pinned": pinned}
    path = folder / FILE
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def read(folder: Path) -> Entry | None:
    """The set in ``folder``, or ``None`` when it is not a whole set."""
    try:
        record = load_record(folder)
        description = str(record["description"])
        bpm = float(record["bpm"])
        bars = int(record["bars"])
    except (SetupError, OSError, ValueError, KeyError, TypeError):
        return None
    clips = record.get("clips")
    if not isinstance(clips, dict) or any(
        clip_id not in clips or not (folder / f"{clip_id}.wav").is_file() for clip_id in CLIP_IDS
    ):
        return None
    own = _own(folder)
    used = _when(own.get("used")) or _made(record)
    if used is None:
        try:
            used = datetime.fromtimestamp(folder.stat().st_mtime, UTC)
        except OSError:
            return None
    return Entry(folder.name, folder, description, bpm, bars, used, own.get("pinned") is True)


def entries(sets: Path) -> list[Entry]:
    """Every set in the sets folder: the open one, then the others most recently used
    first."""
    found: list[Entry] = []
    try:
        folders = sorted(sets.iterdir())
    except OSError:
        return found
    for folder in folders:
        if folder.name in NOT_SETS or folder.name.startswith(".") or folder.is_symlink():
            continue
        if not folder.is_dir():
            continue
        entry = read(folder)
        if entry is not None:
            found.append(entry)
    return sorted(found, key=lambda e: (e.open, e.used, e.id), reverse=True)


def find(sets: Path, set_id: Any) -> Entry | None:
    """The listed set with this identifier; nothing else, never a path."""
    if not isinstance(set_id, str):
        return None
    return next((e for e in entries(sets) if e.id == set_id), None)


def used(folder: Path, when: datetime | None = None) -> None:
    """Mark the set in ``folder`` as used now; its pin stays."""
    _write(folder, when or now(), _own(folder).get("pinned") is True)


def pin(entry: Entry, pinned: bool) -> None:
    _write(entry.folder, entry.used, pinned)


def _free(folder: Path) -> Path:
    path, n = folder, 2
    while path.exists():
        path, n = folder.with_name(f"{folder.name}-{n}"), n + 1
    return path


def tidy(sets: Path, keep: int = KEEP) -> list[str]:
    """Move the least recently used unpinned sets beyond ``keep`` (the open one and the
    pinned ones not counted) to ``old/``; the names moved."""
    others = [e for e in entries(sets) if not e.open and not e.pinned]
    moved: list[str] = []
    for entry in others[keep:]:
        target = _free(sets / OLD / entry.id)
        target.parent.mkdir(exist_ok=True)
        entry.folder.replace(target)
        moved.append(entry.id)
    return moved


def short(description: str, length: int = NAME_LENGTH) -> str:
    """A name for the row: the description on one line, cut at a word to fit."""
    text = " ".join(description.split())
    if len(text) <= length:
        return text or "(no description)"
    cut = text[: length - 1]
    space = cut.rfind(" ")
    if space > length // 2:
        cut = cut[:space]
    return cut.rstrip(" ,;.") + "…"


def view(entry: Entry) -> dict[str, Any]:
    return {
        "id": entry.id,
        "name": short(entry.description),
        "description": entry.description,
        "bpm": entry.bpm,
        "bars": entry.bars,
        "used": entry.used.isoformat(timespec="seconds"),
        "pinned": entry.pinned,
        "open": entry.open,
    }
