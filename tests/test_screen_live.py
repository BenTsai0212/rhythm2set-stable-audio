"""Tests for the page driving Live (#14), against the fake API and the fake Remote Script.

No test needs Live, the engine or a browser.
"""

import io
import json
import socketserver
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fake_api import FakeApi
from fake_live import FakeLive
from mpc_iml.sets import read_set
from test_screen import ALL, Page, made_set, open_page

from rhythm2set import generate
from rhythm2set.screen.link import LiveLink
from rhythm2set.screen.server import SetScreen, playing
from rhythm2set.screen.workshop import Workshop


@pytest.fixture
def sets(tmp_path: Path) -> Path:
    return tmp_path / "sets"


@pytest.fixture
def web(api: FakeApi, fake: FakeLive, sets: Path, tmp_path: Path) -> Iterator[Page]:
    link = LiveLink(sets, 1, port=fake.port, out=io.StringIO())
    found, close = open_page(api, sets, link=link, data=tmp_path / "data")
    yield found
    close()


def sent(web: Page) -> dict[str, Any]:
    """The state once every send asked for is done."""
    web.settled()
    web.workshop.link.wait()
    return web.state()


def created(fake: FakeLive) -> list[tuple[int, str]]:
    return [(p["clip_index"], p["path"]) for c, p in fake.commands if c == "create_audio_clip"]


def closed_port() -> int:
    with socketserver.TCPServer(("127.0.0.1", 0), socketserver.BaseRequestHandler) as server:
        return int(server.server_address[1])


def test_a_new_set_takes_lives_tempo_and_writes_it_into_the_set_file(
    api: FakeApi, fake: FakeLive, web: Page, tmp_path: Path
) -> None:
    fake.tempo = 92.456
    state = made_set(web)
    assert state["bpm"] == 92.46 and state["live"]["note"] == "tempo from Live: 92.46 bpm"
    assert generate.load_record(web.workshop.folder)["bpm"] == 92.46
    assert api.posts()[0].fields["prompt"].endswith("92.46 BPM")
    assert read_set(tmp_path / "data" / "sets" / "rhythm2set.json").tempo == 92.46


def test_without_live_the_bpm_option_is_used(api: FakeApi, sets: Path) -> None:
    link = LiveLink(sets, 1, port=closed_port(), out=io.StringIO())
    web, close = open_page(api, sets, link=link)
    try:
        state = made_set(web)
        web.workshop.link.wait()
        state = web.state()
        assert state["bpm"] == 88 and state["made"] == 6 and state["error"] is None
        live = state["live"]
        assert live["note"] == "Live not connected: 88 bpm from --bpm"
        assert live["reachable"] is False and "cannot reach Live" in live["error"]
        assert live["clips"] == dict.fromkeys(ALL, False)
    finally:
        close()


def test_each_clip_goes_to_live_as_soon_as_it_is_made(
    api: FakeApi, fake: FakeLive, web: Page
) -> None:
    api.hold = threading.Semaphore(0)
    assert web.post("/set/new", {"description": "warm rhodes"}).status == 200
    for row in range(6):
        api.hold.release()
        web.until(lambda s, r=row: len(created(fake)) == r + 1)
        assert created(fake)[-1][0] == row
    state = sent(web)
    assert state["live"]["clips"] == dict.fromkeys(ALL, True)
    named = [(p["clip_index"], p["name"]) for c, p in fake.commands if c == "set_clip_name"]
    assert named == list(enumerate(ALL))
    copies = web.workshop.sets / "live"
    for _, path in created(fake):
        assert Path(path).parent.resolve() == copies.resolve() and Path(path).is_file()
    assert "set_tempo" not in [c for c, _ in fake.commands]


def test_a_relative_sets_folder_sends_absolute_paths(
    api: FakeApi, fake: FakeLive, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    link = LiveLink(Path("sets"), 1, port=fake.port, out=io.StringIO())
    assert link.sets == (tmp_path / "sets").resolve()
    web, close = open_page(api, Path("sets"), link=link)
    try:
        assert web.post("/set/new", {"description": "warm rhodes"}).status == 200
        state = sent(web)
    finally:
        close()
    assert state["live"]["clips"] == dict.fromkeys(ALL, True)
    paths = [Path(path) for _, path in created(fake)]
    assert len(paths) == 6
    for path in paths:
        assert path.is_absolute() and path.is_file()
        assert path.parent == (tmp_path / "sets" / "live").resolve()


def test_again_previous_and_continue_keep_live_in_step(
    api: FakeApi, fake: FakeLive, web: Page
) -> None:
    made_set(web)
    sent(web)
    fake.commands.clear()
    web.post("/set/again", {"clip": "home-chorus", "words": "less busy"})
    state = sent(web)
    assert [row for row, _ in created(fake)] == [1]
    assert state["live"]["clips"]["home-chorus"] is True
    fake.commands.clear()
    assert web.post("/set/previous", {"clip": "home-chorus"}).status == 200
    state = sent(web)
    assert [row for row, _ in created(fake)] == [1]
    assert state["live"]["clips"] == dict.fromkeys(ALL, True)
    # the copy sent last is the file the page has now
    path = created(fake)[-1][1]
    current = web.workshop.folder / "home-chorus.wav"
    assert Path(path).read_bytes() == current.read_bytes()


def test_a_failed_send_keeps_the_clip_and_send_to_live_sends_again(
    api: FakeApi, fake: FakeLive, web: Page
) -> None:
    fake.refuse["create_audio_clip"] = "Live 12.0.5 or newer is needed"
    state = made_set(web)
    assert state["made"] == 6 and state["error"] is None
    state = sent(web)
    assert state["live"]["clips"] == dict.fromkeys(ALL, False)
    assert "Live 12.0.5 or newer is needed" in state["live"]["error"]
    assert state["live"]["reachable"] is True
    assert all((web.workshop.folder / f"{c}.wav").is_file() for c in ALL)

    del fake.refuse["create_audio_clip"]
    fake.tempo = 120.0
    assert web.post("/set/live").status == 200
    state = sent(web)
    assert state["live"]["clips"] == dict.fromkeys(ALL, True) and state["live"]["error"] is None
    assert ("set_tempo", {"tempo": 88}) in fake.changes() and fake.tempo == 88
    assert state["live"]["note"] == "Live's tempo set to 88 bpm (was 120)"


def test_a_click_on_a_name_fires_the_clip(api: FakeApi, fake: FakeLive, web: Page) -> None:
    assert web.post("/set/fire", {"clip": "home-verse"}).status == 400  # not made yet
    made_set(web)
    sent(web)
    assert web.post("/set/fire", {"clip": "laid-back-verse"}).status == 200
    assert fake.changes()[-1] == ("fire_clip", {"track_index": 1, "clip_index": 2})
    assert web.post("/set/fire", {"clip": "nope"}).status == 400
    fake.refuse["fire_clip"] = "no"
    refused = web.post("/set/fire", {"clip": "home-verse"})
    assert refused.status == 409 and "Live refused fire_clip" in refused.json()["error"]


def test_nothing_reaches_live_without_a_track(api: FakeApi, fake: FakeLive, sets: Path) -> None:
    web, close = open_page(api, sets)
    try:
        state = made_set(web)
        assert state["bpm"] == 88
        live = state["live"]
        assert (live["on"], live["track"], live["clips"]) == (
            False,
            None,
            dict.fromkeys(ALL, False),
        )
        for path, body in (("/set/live", {}), ("/set/fire", {"clip": "home-verse"})):
            refused = web.post(path, body)
            assert refused.status == 400 and "--live-track" in refused.json()["error"]
        assert fake.commands == []
        assert not (sets / "live").exists()
    finally:
        close()


def test_the_page_has_the_live_parts(web: Page) -> None:
    text = web.request("GET", "/", token=None).body.decode()
    for words in ("Send to Live", "/set/fire", "/set/live", "not in Live", "--live-track"):
        assert words in text


def view(at: tuple[str, str] | None) -> str:
    variants = [{"name": n} for n in ("home", "laid-back", "driving")]
    rows = [
        {
            "level": level,
            "cells": [{"state": "at" if at == (v["name"], level) else None} for v in variants],
        }
        for level in ("verse", "chorus")
    ]
    return json.dumps({"map": {"variants": variants, "rows": rows}})


def test_the_cell_the_engine_is_on() -> None:
    assert playing(view(("laid-back", "chorus"))) == "laid-back-chorus"
    assert playing(view(None)) is None
    assert playing(json.dumps({"map": None})) is None
    assert playing("") is None and playing("not json") is None
    other = json.loads(view(("home", "verse")))
    other["map"]["variants"][0]["name"] = "dub"
    assert playing(json.dumps(other)) is None  # not one of our clips


def test_state_names_the_clip_playing(web: Page, monkeypatch: pytest.MonkeyPatch) -> None:
    assert web.state()["playing"] is None
    monkeypatch.setattr(web.screen, "current", lambda: (1, view(("driving", "verse"))))
    assert web.state()["playing"] == "driving-verse"


def test_the_screen_asks_the_engine_for_the_set_once(
    api: FakeApi, sets: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[tuple[str, str, list[Any]]] = []

    def control(self: SetScreen, page: str, name: str, args: list[Any]) -> str:
        asked.append((page, name, list(args)))
        if len(asked) < 3:
            raise ValueError("no set named 'rhythm2set'")
        return "/mpciml/preset/play-set/set"

    monkeypatch.setattr(SetScreen, "control", control)
    screen = SetScreen(Workshop(sets), 0, 0, 0, tick=0.05, choose="rhythm2set", choose_every=0)
    screen.start()
    try:
        assert screen.chosen.wait(5)
        assert asked == [("live", "set", ["rhythm2set"])] * 3
    finally:
        screen.close()


# --- Play and Reset (#24) -----------------------------------------------------------------


def test_play_starts_live_at_the_home_verse(api: FakeApi, fake: FakeLive, web: Page) -> None:
    refused = web.post("/set/play")
    assert refused.status == 400 and "no set yet" in refused.json()["error"]
    assert fake.changes() == []
    made_set(web)
    sent(web)
    before = len(fake.commands)
    answer = web.post("/set/play")
    assert answer.status == 200 and answer.json()["live"]["note"] == "Live plays home verse"
    assert [(c, p) for c, p in fake.commands[before:] if not c.startswith("get_")] == [
        ("fire_clip", {"track_index": 1, "clip_index": 0}),
        ("start_playback", {}),
    ]
    assert fake.playing


def test_play_is_refused_when_the_home_verse_is_not_in_live(
    api: FakeApi, fake: FakeLive, web: Page
) -> None:
    made_set(web)
    sent(web)
    fake.tracks[1]["slots"][0] = False
    before = len(fake.changes())
    refused = web.post("/set/play")
    assert refused.status == 409 and "home-verse is not in Live" in refused.json()["error"]
    assert len(fake.changes()) == before


def test_reset_puts_live_at_the_start(fake: FakeLive, web: Page) -> None:
    fake.playing = True
    answer = web.post("/set/reset")
    assert answer.status == 200
    assert answer.json()["live"]["note"] == "Live stopped at the start"
    assert fake.changes() == [("stop_playback", {}), ("set_arrangement_time", {"time": 0.0})]
    assert (fake.playing, fake.time) == (False, 0.0)


def test_reset_stops_twice_with_a_script_without_the_playhead_command(
    fake: FakeLive, web: Page
) -> None:
    fake.playing = True
    fake.unknown.add("set_arrangement_time")
    answer = web.post("/set/reset")
    assert answer.status == 200
    assert answer.json()["live"]["note"] == (
        "Live stopped (sent stop twice; check that Live is at 1.1.1)"
    )
    assert [c for c, _ in fake.changes()] == [
        "stop_playback",
        "set_arrangement_time",
        "stop_playback",
    ]
    assert (fake.playing, fake.time) == (False, 0.0)


def test_reset_stops_twice_on_another_refusal_and_logs_what_live_said(
    fake: FakeLive, web: Page
) -> None:
    fake.playing = True
    fake.refuse["set_arrangement_time"] = "Invalid parameter: time"
    answer = web.post("/set/reset")
    assert answer.status == 200
    assert answer.json()["live"]["note"] == (
        "Live stopped (sent stop twice; check that Live is at 1.1.1)"
    )
    assert [c for c, _ in fake.changes()] == [
        "stop_playback",
        "set_arrangement_time",
        "stop_playback",
    ]
    out = web.workshop.link._out
    assert isinstance(out, io.StringIO)
    assert "Live refused set_arrangement_time: Invalid parameter: time" in out.getvalue()


def test_reset_says_when_live_does_not_answer(api: FakeApi, sets: Path) -> None:
    link = LiveLink(sets, 1, port=closed_port(), out=io.StringIO())
    web, close = open_page(api, sets, link=link)
    try:
        refused = web.post("/set/reset")
        assert refused.status == 409 and "cannot reach Live" in refused.json()["error"]
    finally:
        close()


def test_play_and_reset_need_the_token(fake: FakeLive, web: Page) -> None:
    for path in ("/set/play", "/set/reset"):
        assert web.request("POST", path, {}, token=None).status == 403
        assert web.request("POST", path, {}, token="wrong").status == 403
    assert fake.commands == []


def test_play_and_reset_without_a_track(api: FakeApi, fake: FakeLive, sets: Path) -> None:
    web, close = open_page(api, sets)
    try:
        made_set(web)
        for path in ("/set/play", "/set/reset"):
            refused = web.post(path)
            assert refused.status == 400 and "--live-track" in refused.json()["error"]
        assert fake.commands == []
    finally:
        close()


def test_the_page_has_play_and_reset(web: Page) -> None:
    text = web.request("GET", "/", token=None).body.decode()
    for words in ('id="bandplay"', 'id="bandreset"', "/set/play", "/set/reset", "Live is off"):
        assert words in text
