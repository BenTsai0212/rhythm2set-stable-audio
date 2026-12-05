"""Tests for pads 15 and 16 pressing Play and Reset (#28).

The engine's ``pad-hits`` replies are handed to the screen as its receiving thread does;
Live is the fake Remote Script. No test needs Live, the engine or a browser.
"""

import argparse
import io
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fake_api import FakeApi
from fake_live import FakeLive
from test_screen import KEY, Page, made_set
from test_screen_live import closed_port, sent

from rhythm2set.screen.link import LiveLink
from rhythm2set.screen.pads import PAD_HITS, PadButtons, pad_option
from rhythm2set.screen.server import SetScreen
from rhythm2set.screen.workshop import Workshop

Open = Callable[..., Page]


def hits(**pads: int) -> list[int]:
    """A ``pad-hits`` reply: pad ``p15=2`` is pad 15 hit twice; the others 0."""
    found = [0] * 16
    for name, count in pads.items():
        found[int(name.removeprefix("p")) - 1] = count
    return found


@pytest.fixture
def opened(api: FakeApi, tmp_path: Path) -> Iterator[Open]:
    closers: list[Callable[[], None]] = []

    def open_screen(link: LiveLink | None = None, **screen_args: object) -> Page:
        workshop = Workshop(
            tmp_path / "sets",
            api_base=api.base,
            poll_seconds=0,
            retry_seconds=0,
            environ={"STABILITY_API_KEY": KEY},
            out=io.StringIO(),
            link=link,
        )
        screen = SetScreen(
            workshop,
            http_port=0,
            control_port=0,
            reply_port=0,
            tick=0.05,
            out=io.StringIO(),
            **screen_args,  # type: ignore[arg-type]
        )
        screen.start()
        closers.append(screen.close)
        return Page(screen, workshop, io.StringIO())

    yield open_screen
    for close in closers:
        close()


def live_link(fake: FakeLive, tmp_path: Path) -> LiveLink:
    return LiveLink(tmp_path / "sets", 1, port=fake.port, out=io.StringIO())


def heard(web: Page, *replies: list[int]) -> None:
    for counts in replies:
        web.screen.reply(PAD_HITS, counts)
    web.screen.wait_pads()


def changes(fake: FakeLive) -> list[str]:
    return [command for command, _ in fake.changes()]


def printed(web: Page) -> list[str]:
    out = web.screen._out
    assert isinstance(out, io.StringIO)
    return out.getvalue().splitlines()


def test_pad_16_resets_and_pad_15_plays_once_each(
    fake: FakeLive, opened: Open, tmp_path: Path
) -> None:
    web = opened(live_link(fake, tmp_path))
    made_set(web)
    sent(web)
    start = len(fake.changes())
    heard(web, hits(), hits(p16=1))
    assert changes(fake)[start:] == ["stop_playback", "set_arrangement_time"]
    state = web.state()
    assert state["pad"] == {"n": 1, "text": "pad 16: Live stopped at the start", "error": False}
    assert state["live"]["note"] == "pad 16: Live stopped at the start"
    start = len(fake.changes())
    heard(web, hits(p16=1, p15=1))
    assert changes(fake)[start:] == ["fire_clip", "start_playback"]
    assert fake.playing
    assert web.state()["pad"]["text"] == "pad 15: Live plays home verse"
    assert printed(web) == ["pad 16: Live stopped at the start", "pad 15: Live plays home verse"]


def test_other_pads_and_the_same_counts_do_nothing(
    fake: FakeLive, opened: Open, tmp_path: Path
) -> None:
    web = opened(live_link(fake, tmp_path))
    heard(web, hits(p16=2), hits(p1=5, p14=3, p16=2), hits(p1=9, p14=3, p16=2))
    assert fake.commands == [] and web.state()["pad"] is None


def test_the_first_reply_and_counts_that_go_down_only_set_the_start(
    fake: FakeLive, opened: Open, tmp_path: Path
) -> None:
    web = opened(live_link(fake, tmp_path))
    heard(web, hits(p15=4, p16=7))
    assert fake.commands == []
    heard(web, hits(p1=1, p16=2))  # the engine started again
    assert fake.commands == []
    heard(web, hits(p1=1, p16=3))
    assert changes(fake) == ["stop_playback", "set_arrangement_time"]


def test_several_hits_in_one_reply_act_once(fake: FakeLive, opened: Open, tmp_path: Path) -> None:
    web = opened(live_link(fake, tmp_path))
    heard(web, hits(), hits(p16=4))
    assert changes(fake) == ["stop_playback", "set_arrangement_time"]
    assert web.state()["pad"]["n"] == 1


def test_without_a_track_nothing_is_sent(fake: FakeLive, opened: Open) -> None:
    web = opened()
    heard(web, hits(), hits(p15=1, p16=1))
    state = web.state()
    assert fake.commands == [] and state["pad"] is None
    assert state["pads"] == {"play": None, "reset": None}


def test_a_pad_set_to_0_does_nothing(fake: FakeLive, opened: Open, tmp_path: Path) -> None:
    web = opened(live_link(fake, tmp_path), reset_pad=0)
    heard(web, hits(), hits(p16=1))
    assert fake.commands == []
    assert web.state()["pads"] == {"play": 15, "reset": None}


def test_the_pads_can_be_swapped(fake: FakeLive, opened: Open, tmp_path: Path) -> None:
    web = opened(live_link(fake, tmp_path), play_pad=16, reset_pad=15)
    heard(web, hits(), hits(p15=1))
    assert changes(fake) == ["stop_playback", "set_arrangement_time"]
    assert web.state()["pad"]["text"] == "pad 15: Live stopped at the start"


def test_a_refusal_is_reported_and_later_hits_still_work(
    fake: FakeLive, opened: Open, tmp_path: Path
) -> None:
    web = opened(live_link(fake, tmp_path))
    heard(web, hits(), hits(p15=1))  # no set yet
    assert fake.changes() == []
    state = web.state()
    assert state["pad"]["n"] == 1 and state["pad"]["error"]
    assert state["pad"]["text"].startswith("pad 15: ") and "no set yet" in state["pad"]["text"]
    assert printed(web) == [state["pad"]["text"]]
    heard(web, hits(p15=1, p16=1))
    assert changes(fake) == ["stop_playback", "set_arrangement_time"]
    assert web.state()["pad"] == {
        "n": 2,
        "text": "pad 16: Live stopped at the start",
        "error": False,
    }


def test_live_not_answering_is_a_refusal(opened: Open, tmp_path: Path) -> None:
    link = LiveLink(tmp_path / "sets", 1, port=closed_port(), out=io.StringIO())
    web = opened(link)
    heard(web, hits(), hits(p16=1))
    pad = web.state()["pad"]
    assert pad["error"] and "cannot reach Live" in pad["text"]


def test_the_page_names_the_pads(fake: FakeLive, opened: Open, tmp_path: Path) -> None:
    web = opened(live_link(fake, tmp_path))
    assert web.state()["pads"] == {"play": 15, "reset": 16}
    text = web.request("GET", "/", token=None).body.decode()
    assert '" (pad " + pad + ")"' in text and "state.pad" in text


def test_the_pad_options() -> None:
    assert [pad_option(v) for v in ("15", "16", "0")] == [15, 16, 0]
    for bad in ("1", "14", "17", "-1", "x"):
        with pytest.raises(argparse.ArgumentTypeError):
            pad_option(bad)
    with pytest.raises(ValueError):
        PadButtons(15, 15)
    with pytest.raises(ValueError):
        PadButtons(3, 16)
    assert PadButtons(0, 0).heard(hits()) == [] and PadButtons(0, 0).pads == {
        "play": 0,
        "reset": 0,
    }
    buttons = PadButtons()
    assert buttons.heard(["-"] * 16) == [] and buttons.heard(hits()[:15]) == []
    assert buttons.heard(hits()) == []
    assert buttons.heard(hits(p15=1, p16=1)) == ["play", "reset"]


@pytest.mark.parametrize(
    "argv",
    [["--play-pad", "3"], ["--reset-pad", "14"], ["--play-pad", "16"], ["--reset-pad", "15"]],
)
def test_the_screen_refuses_other_pads_and_one_pad_for_both(argv: list[str]) -> None:
    from rhythm2set.screen.__main__ import main

    with pytest.raises(SystemExit) as stopped:
        main([*argv, "--no-browser"])
    assert stopped.value.code == 2
