"""Tests for the library of sets (#27), over HTTP against the fake API and fake Live.

No test calls the real API, a real engine or Live, and none opens a browser.
"""

import io
import json
import os
import shutil
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fake_api import FakeApi
from fake_live import FakeLive
from mpc_iml.sets import read_set
from test_screen import ALL, Page, made_set, open_page

from rhythm2set import generate
from rhythm2set.screen import library
from rhythm2set.screen.link import LiveLink
from rhythm2set.screen.server import page
from rhythm2set.screen.workshop import Workshop


@pytest.fixture
def sets(tmp_path: Path) -> Path:
    return tmp_path / "sets"


@pytest.fixture
def web(api: FakeApi, sets: Path) -> Iterator[Page]:
    found, close = open_page(api, sets)
    yield found
    close()


@pytest.fixture
def live_web(api: FakeApi, fake: FakeLive, sets: Path, tmp_path: Path) -> Iterator[Page]:
    link = LiveLink(sets, 1, port=fake.port, out=io.StringIO())
    found, close = open_page(api, sets, link=link, data=tmp_path / "data")
    yield found
    close()


def listed(web: Page) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = web.state()["library"]
    return found


def other(web: Page, description: str) -> str:
    return next(s["id"] for s in listed(web) if s["description"] == description)


def snapshot(folder: Path) -> dict[str, bytes]:
    """Every file of a set but the library's own."""
    return {p.name: p.read_bytes() for p in folder.iterdir() if p.name != library.FILE}


def fake_set(sets: Path, name: str, description: str, made: datetime, bpm: float = 90) -> Path:
    """A whole set written by hand, as an older run of the screen left it."""
    folder = sets / name
    folder.mkdir(parents=True)
    clips = {}
    for clip_id in ALL:
        (folder / f"{clip_id}.wav").write_bytes(b"RIFF")
        clips[clip_id] = {"version": 1, "made_at": made.isoformat(timespec="seconds")}
    record = {
        "format": generate.FORMAT,
        "format_version": generate.FORMAT_VERSION,
        "description": description,
        "bpm": bpm,
        "bars": 8,
        "clips": clips,
    }
    (folder / "set.json").write_text(json.dumps(record))
    return folder


# --- the library ---------------------------------------------------------------------


def test_a_second_set_puts_the_first_in_the_library_and_open_swaps_them(
    api: FakeApi, web: Page, sets: Path
) -> None:
    made_set(web, "first")
    assert web.post("/set/again", {"clip": "home-chorus", "words": "less"}).status == 200
    web.settled()
    first = snapshot(sets / "current")
    made_set(web, "second")
    second = snapshot(sets / "current")
    rows = listed(web)
    assert [(r["description"], r["open"]) for r in rows] == [("second", True), ("first", False)]
    assert rows[0]["id"] == "current" and rows[1]["id"].startswith("set-")
    assert rows[1]["bpm"] == 88 and rows[1]["name"] == "first" and rows[1]["pinned"] is False
    posts = len(api.posts())

    opened = web.post("/set/open", {"set": rows[1]["id"]})
    assert opened.status == 200
    state = opened.json()
    assert state["description"] == "first" and state["made"] == 6
    assert state["clips"]["home-chorus"]["versions"] == 2
    assert snapshot(sets / "current") == first
    back = other(web, "second")
    assert snapshot(sets / back) == second
    assert [r["description"] for r in listed(web)] == ["first", "second"]
    assert len(api.posts()) == posts  # no API call

    assert web.post("/set/open", {"set": back}).status == 200
    assert snapshot(sets / "current") == second
    assert snapshot(sets / other(web, "first")) == first


def test_open_sends_the_clips_to_live_at_the_sets_tempo(
    api: FakeApi, fake: FakeLive, live_web: Page, sets: Path, tmp_path: Path
) -> None:
    made_set(live_web, "first")
    fake.tempo = 100.0
    made_set(live_web, "second")
    live_web.workshop.link.wait()
    assert generate.load_record(sets / "current")["bpm"] == 100
    posts = len(api.posts())
    fake.playing = True
    fake.commands.clear()

    opened = live_web.post("/set/open", {"set": other(live_web, "first")})
    assert opened.status == 200
    live_web.workshop.link.wait()
    changes = [c for c, _ in fake.changes()]
    assert changes[:2] == ["stop_playback", "set_arrangement_time"]
    assert fake.playing is False and fake.tempo == 88
    paths = [p["path"] for c, p in fake.commands if c == "create_audio_clip"]
    rows = [p["clip_index"] for c, p in fake.commands if c == "create_audio_clip"]
    assert len(paths) == 6 and all(os.path.isabs(p) for p in paths)
    assert rows == list(range(6))
    for path, clip_id in zip(paths, ALL, strict=True):
        assert Path(path).read_bytes() == (sets / "current" / f"{clip_id}.wav").read_bytes()
    assert read_set(tmp_path / "data" / "sets" / "rhythm2set.json").tempo == 88
    assert len(api.posts()) == posts
    state = live_web.state()
    assert state["live"]["clips"] == dict.fromkeys(ALL, True)
    assert "Live stopped at the start: press Play" in state["live"]["note"]


def test_open_without_live_still_opens(api: FakeApi, fake: FakeLive, web: Page) -> None:
    made_set(web, "first")
    made_set(web, "second")
    assert web.post("/set/open", {"set": other(web, "first")}).status == 200
    assert web.state()["description"] == "first"
    assert fake.commands == []


def test_open_is_refused_while_a_job_runs(api: FakeApi, web: Page, sets: Path) -> None:
    made_set(web, "first")
    made_set(web, "second")
    first = other(web, "first")
    api.hold = threading.Semaphore(0)
    assert web.post("/set/again", {"clip": "home-verse"}).status == 200
    web.until(lambda s: s["job"] is not None)
    refused = web.post("/set/open", {"set": first})
    assert refused.status == 409 and refused.json()["error"] == (
        "a set is being made; wait until it is done"
    )
    api.hold.release()
    web.settled()
    assert web.state()["description"] == "second" and (sets / first).is_dir()


def test_five_unpinned_sets_are_kept_besides_the_open_one(
    api: FakeApi, web: Page, sets: Path
) -> None:
    start = datetime(2026, 12, 1, tzinfo=UTC)
    for n in range(6):
        fake_set(sets, f"set-2026120{n + 1}", f"set {n}", start + timedelta(hours=n))
    pinned = fake_set(sets, "set-20261101", "pinned old", start - timedelta(days=30))
    library.pin(library.read(pinned) or pytest.fail("not listed"), True)
    assert len(listed(web)) == 7
    made_set(web, "new")
    rows = listed(web)
    assert [r["description"] for r in rows] == [
        "new",
        "set 5",
        "set 4",
        "set 3",
        "set 2",
        "set 1",
        "pinned old",
    ]
    assert not (sets / "set-20261201").exists()
    assert generate.load_record(sets / "old" / "set-20261201")["description"] == "set 0"
    assert (sets / "set-20261101").is_dir()
    # an older set copied in makes six; opening one puts the open set back in the
    # library and the least recently used unpinned one goes to old/
    fake_set(sets, "set-20261130", "copied in", start - timedelta(days=1))
    assert web.post("/set/open", {"set": "set-20261202"}).status == 200
    rows = listed(web)
    assert [r["description"] for r in rows] == [
        "set 1",
        "new",
        "set 5",
        "set 4",
        "set 3",
        "set 2",
        "pinned old",
    ]
    assert rows[0]["open"] and rows[0]["id"] == "current"
    assert generate.load_record(sets / "old" / "set-20261130")["description"] == "copied in"
    assert {r["description"] for r in rows if r["pinned"]} == {"pinned old"}


def test_pin_and_last_used_survive_a_restart(api: FakeApi, web: Page, sets: Path) -> None:
    made_set(web, "first")
    made_set(web, "second")
    first = other(web, "first")
    assert web.post("/set/pin", {"set": first, "pinned": True}).status == 200
    before = listed(web)
    again = Workshop(sets)
    assert again.state()["library"] == before
    assert [r["pinned"] for r in before] == [False, True]
    assert web.post("/set/pin", {"set": first, "pinned": "yes"}).status == 400


@pytest.mark.parametrize(
    "set_id", ["..", "old", "live", "new", "/tmp", "set-missing", "../sets/current", 3, None]
)
def test_only_listed_sets_can_be_opened_or_pinned(
    api: FakeApi, web: Page, sets: Path, set_id: Any
) -> None:
    made_set(web, "first")
    made_set(web, "second")
    (sets / "old").mkdir()
    shutil.copytree(sets / other(web, "first"), sets / "old" / "x")
    before = sorted(str(p.relative_to(sets)) for p in sets.rglob("*"))
    for path, body in (
        ("/set/open", {"set": set_id}),
        ("/set/pin", {"set": set_id, "pinned": True}),
    ):
        refused = web.post(path, body)
        assert refused.status == 404, refused.json()
        assert "no such set" in refused.json()["error"]
    assert sorted(str(p.relative_to(sets)) for p in sets.rglob("*")) == before
    assert web.state()["description"] == "second"
    assert web.post("/set/open", {"set": "current"}).status == 400


def test_existing_sets_are_listed_and_broken_ones_are_not(web: Page, sets: Path) -> None:
    made = datetime(2026, 12, 4, 20, 0, tzinfo=UTC)
    fake_set(sets, "set-20261204-200000", "late night", made)
    missing = fake_set(sets, "set-20261204-210000", "missing clip", made)
    (missing / "driving-chorus.wav").unlink()
    unreadable = fake_set(sets, "set-20261204-220000", "bad record", made)
    (unreadable / "set.json").write_text("{")
    fake_set(sets, "live", "copies", made)
    rows = listed(web)
    assert [(r["id"], r["used"]) for r in rows] == [
        ("set-20261204-200000", "2026-12-04T20:00:00+00:00")
    ]
    assert rows[0]["open"] is False and not (sets / "set-20261204-200000" / library.FILE).exists()


def test_a_long_description_gets_a_short_name() -> None:
    text = "soulful boom bap with warm rhodes, dusty vinyl and a late night bass line"
    name = library.short(text)
    assert len(name) <= library.NAME_LENGTH and name.endswith("…")
    assert text.startswith(name[:-1])
    assert library.short("  two\nlines ") == "two lines"


def test_the_page_has_the_library_tab(web: Page) -> None:
    text = page()
    assert text.count('data-page="library"') == 1 and text.count('id="page-library"') == 1
    assert text.index('data-page="live"') < text.index('data-page="library"')
    assert text.index('id="page-live"') < text.index('id="page-library"') < text.index('"lane"')
    for words in ("Sets made so far", "/set/open", "/set/pin", "pinned"):
        assert words in text
