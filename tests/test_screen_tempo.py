"""Tests for the page's tempo field (#17), against the fake API and the fake Remote Script.

No test needs Live, the engine or a browser.
"""

import io
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fake_api import FakeApi
from fake_live import FakeLive
from test_screen import ALL, Page, made_set, open_page, prompts
from test_screen_live import closed_port, sent

from rhythm2set import generate
from rhythm2set.screen.link import LiveLink
from rhythm2set.screen.workshop import Refused, page_tempo


@pytest.fixture
def web(api: FakeApi, fake: FakeLive, tmp_path: Path) -> Iterator[Page]:
    link = LiveLink(tmp_path / "sets", 1, port=fake.port, out=io.StringIO())
    link.peek_seconds = 0
    found, close = open_page(api, tmp_path / "sets", link=link)
    yield found
    close()


@pytest.fixture
def alone(api: FakeApi, tmp_path: Path) -> Iterator[Page]:
    """A page without Live: no track."""
    found, close = open_page(api, tmp_path / "sets")
    yield found
    close()


def new(web: Page, tempo: Any, description: str = "warm rhodes") -> dict[str, Any]:
    answer = web.post("/set/new", {"description": description, "tempo": tempo})
    assert answer.status == 200, answer.json()
    return web.settled()


def test_a_new_set_is_made_at_the_typed_tempo_and_live_follows_first(
    api: FakeApi, fake: FakeLive, web: Page
) -> None:
    fake.tempo = 88.0
    state = new(web, "96.5")
    assert state["bpm"] == 96.5 and state["made"] == 6
    assert generate.load_record(web.workshop.folder)["bpm"] == 96.5
    assert prompts(api)[0].endswith("96.5 BPM")
    changes = fake.changes()
    assert changes[0] == ("set_tempo", {"tempo": 96.5}) and fake.tempo == 96.5
    assert [c for c, _ in changes].count("set_tempo") == 1  # the sends find Live at it
    state = sent(web)
    assert state["live"]["clips"] == dict.fromkeys(ALL, True)


def test_without_live_the_set_is_still_made_at_the_typed_tempo(api: FakeApi, alone: Page) -> None:
    state = new(alone, 120)
    assert state["bpm"] == 120 and state["made"] == 6
    assert prompts(api)[0].endswith("120 BPM")


def test_with_live_not_answering_the_set_is_made_at_the_typed_tempo(
    api: FakeApi, tmp_path: Path
) -> None:
    link = LiveLink(tmp_path / "sets", 1, port=closed_port(), out=io.StringIO())
    web, close = open_page(api, tmp_path / "sets", link=link)
    try:
        state = new(web, "70")
        assert state["bpm"] == 70 and state["made"] == 6
        assert state["live"]["reachable"] is False
    finally:
        close()


@pytest.mark.parametrize(
    "tempo",
    ["19.99", "300.01", 0, -90, "fast", "", "90.123", "1e2", " ", True, [90], 90.001],
)
def test_bad_tempos_are_refused_and_nothing_is_sent(
    api: FakeApi, fake: FakeLive, web: Page, tempo: Any
) -> None:
    answer = web.post("/set/new", {"description": "warm rhodes", "tempo": tempo})
    assert answer.status == 400
    assert (
        "20 to 300 BPM" in answer.json()["error"] and "nothing was sent" in answer.json()["error"]
    )
    assert api.posts() == [] and fake.changes() == []
    assert web.state()["job"] is None


@pytest.mark.parametrize(("bars", "tempo"), [(2, "120"), (200, "25")])
def test_too_short_and_too_long_clips_are_refused_and_nothing_is_sent(
    api: FakeApi, fake: FakeLive, web: Page, bars: int, tempo: str
) -> None:
    web.workshop.bars = bars
    answer = web.post("/set/new", {"description": "warm rhodes", "tempo": tempo})
    assert answer.status == 400
    error = answer.json()["error"]
    assert f"{bars} bars at {tempo} BPM" in error and "6 to 380 s" in error
    assert api.posts() == [] and fake.changes() == []
    assert web.state()["field"]["bars"] == bars


def test_page_tempo_accepts_two_decimals_from_20_to_300() -> None:
    assert page_tempo("20") == 20 and page_tempo(" 300 ") == 300
    assert page_tempo("92.46") == 92.46 and page_tempo(92.5) == 92.5
    for bad in ("020.0.0", "92.", ".5", "301", float("nan"), float("inf")):
        with pytest.raises(Refused):
            page_tempo(bad)


def test_continue_again_and_remake_keep_the_sets_tempo(api: FakeApi, alone: Page) -> None:
    api.result_status, api.fail_after = 500, 3
    alone.post("/set/new", {"description": "warm rhodes", "tempo": "100"})
    failed = alone.settled()
    assert failed["can_continue"] and failed["bpm"] == 100
    api.result_status = 200
    assert alone.post("/set/continue", {"tempo": "140"}).status == 200
    state = alone.settled()
    assert state["made"] == 6 and state["bpm"] == 100
    assert alone.post("/set/again", {"clip": "home-verse", "tempo": "140"}).status == 200
    alone.settled()
    assert alone.post("/set/remake", {"tempo": "140"}).status == 200
    state = alone.settled()
    assert state["bpm"] == 100
    assert all(p.endswith("100 BPM") for p in prompts(api))
    assert generate.load_record(alone.workshop.folder)["bpm"] == 100


def test_without_a_tempo_a_new_set_still_takes_lives(fake: FakeLive, web: Page) -> None:
    fake.tempo = 91.0
    assert made_set(web)["bpm"] == 91


def test_the_field_shows_lives_tempo_when_it_answers(fake: FakeLive, web: Page) -> None:
    fake.tempo = 104.333
    field = web.state()["field"]
    assert field["bpm"] == 104.33 and field["live"] is True
    assert (field["bars"], field["lowest"], field["highest"]) == (8, 20, 300)
    assert field["seconds"] == [6, 380]
    fake.tempo = 77.0
    assert web.state()["field"]["bpm"] == 77
    assert fake.changes() == []  # reading the tempo changes nothing


def test_the_field_shows_the_bpm_option_without_live(
    api: FakeApi, alone: Page, tmp_path: Path
) -> None:
    field = alone.state()["field"]
    assert field["bpm"] == 88 and field["live"] is False
    link = LiveLink(tmp_path / "other", 1, port=closed_port(), out=io.StringIO())
    web, close = open_page(api, tmp_path / "other", link=link)
    try:
        field = web.state()["field"]
        assert field["bpm"] == 88 and field["live"] is False
        assert web.state()["live"]["error"] is None  # the field's read stays quiet
    finally:
        close()


def test_the_page_has_the_tempo_field(alone: Page) -> None:
    text = alone.request("GET", "/", token=None).body.decode()
    for words in ('id="bandbpm"', ">BPM<", "tempoProblem", "body.tempo"):
        assert words in text
