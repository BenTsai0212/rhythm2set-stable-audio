"""Tests for ``--reset-delay``: Reset stops Live a moment after it is asked for (#31).

The timer is injected: a test holds the delayed Reset and lets it run when it says so,
so nothing sleeps for the delay. One test uses the real timer with a short delay. Live
is the fake Remote Script; no test needs Live, the engine or a browser.
"""

import io
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fake_api import FakeApi
from fake_live import FakeLive
from test_screen import KEY, Page, made_set
from test_screen_live import sent
from test_screen_pads import changes, heard, hits, live_link, printed

from rhythm2set import start
from rhythm2set.screen.server import SetScreen
from rhythm2set.screen.workshop import ABOUT_TO_STOP, Workshop, reset_delay

RESET = ["stop_playback", "set_arrangement_time"]


class Timers:
    """Holds the delayed Resets instead of starting a thread."""

    def __init__(self) -> None:
        self.waiting: list[tuple[float, Callable[[], None]]] = []

    def __call__(self, seconds: float, then: Callable[[], None]) -> None:
        self.waiting.append((seconds, then))

    def run(self) -> None:
        found, self.waiting = self.waiting, []
        for _, then in found:
            then()


Open = Callable[..., Page]


@pytest.fixture
def opened(api: FakeApi, fake: FakeLive, tmp_path: Path) -> Iterator[Open]:
    closers: list[Callable[[], None]] = []

    def open_screen(delay: float = 1, timers: Timers | None = None) -> Page:
        extra = {} if timers is None else {"start_timer": timers}
        workshop = Workshop(
            tmp_path / "sets",
            api_base=api.base,
            poll_seconds=0,
            retry_seconds=0,
            environ={"STABILITY_API_KEY": KEY},
            out=io.StringIO(),
            link=live_link(fake, tmp_path),
            reset_delay=delay,
            **extra,  # type: ignore[arg-type]
        )
        screen = SetScreen(
            workshop, http_port=0, control_port=0, reply_port=0, tick=0.05, out=io.StringIO()
        )
        screen.start()
        closers.append(screen.close)
        return Page(screen, workshop, io.StringIO())

    yield open_screen
    for close in closers:
        close()


def ready(web: Page, fake: FakeLive) -> int:
    """A made set in Live, playing; the number of changes Live has seen."""
    made_set(web)
    sent(web)
    fake.playing = True
    return len(fake.changes())


def live_said(web: Page) -> list[str]:
    out = web.workshop.link._out
    assert isinstance(out, io.StringIO)
    return out.getvalue().splitlines()


def test_the_button_answers_at_once_and_live_stops_after_the_delay(
    fake: FakeLive, opened: Open
) -> None:
    timers = Timers()
    web = opened(1, timers)
    start_at = ready(web, fake)
    answer = web.post("/set/reset")
    assert answer.status == 200
    assert answer.json()["live"]["note"] == "Live stops in 1 s"
    assert [seconds for seconds, _ in timers.waiting] == [1]
    assert changes(fake)[start_at:] == [] and fake.playing
    assert live_said(web)[-1] == "live: reset: Live stops in 1 s"
    timers.run()
    assert changes(fake)[start_at:] == RESET and not fake.playing
    assert web.state()["live"]["note"] == "Live stopped at the start"
    assert live_said(web)[-1] == "live: reset: Live stopped at the start"


def test_reset_and_play_while_waiting_are_refused_and_send_nothing(
    fake: FakeLive, opened: Open
) -> None:
    timers = Timers()
    web = opened(1, timers)
    start_at = ready(web, fake)
    assert web.post("/set/reset").status == 200
    for path in ("/set/reset", "/set/play"):
        refused = web.post(path)
        assert refused.status == 409 and refused.json()["error"] == ABOUT_TO_STOP
    heard(web, hits(), hits(p15=1, p16=1))
    assert web.state()["pad"]["text"] == f"pad 16: {ABOUT_TO_STOP}"
    assert printed(web) == [f"pad 15: {ABOUT_TO_STOP}", f"pad 16: {ABOUT_TO_STOP}"]
    assert len(timers.waiting) == 1 and changes(fake)[start_at:] == []
    timers.run()
    assert changes(fake)[start_at:] == RESET
    # Once Live has stopped, Play and Reset act again.
    assert web.post("/set/play").status == 200 and fake.playing
    assert web.post("/set/reset").status == 200 and len(timers.waiting) == 1


def test_the_reset_pad_names_itself_and_is_delayed(fake: FakeLive, opened: Open) -> None:
    timers = Timers()
    web = opened(1.5, timers)
    start_at = ready(web, fake)
    heard(web, hits(), hits(p16=1))
    state = web.state()
    assert state["pad"] == {"n": 1, "text": "pad 16: Live stops in 1.5 s", "error": False}
    assert state["live"]["note"] == "pad 16: Live stops in 1.5 s"
    assert printed(web) == ["pad 16: Live stops in 1.5 s"]
    assert changes(fake)[start_at:] == []
    timers.run()
    assert changes(fake)[start_at:] == RESET
    assert web.state()["live"]["note"] == "Live stopped at the start"


def test_the_real_timer_stops_live_once_after_the_delay(fake: FakeLive, opened: Open) -> None:
    web = opened(0.2)
    start_at = ready(web, fake)
    asked = time.monotonic()
    assert web.post("/set/reset").status == 200
    assert web.post("/set/reset").status == 409
    assert changes(fake)[start_at:] == []
    end = asked + 5
    while changes(fake)[start_at:] != RESET and time.monotonic() < end:
        time.sleep(0.02)
    assert changes(fake)[start_at:] == RESET
    assert time.monotonic() - asked >= 0.2
    end = time.monotonic() + 5
    while web.post("/set/play").status != 200 and time.monotonic() < end:
        time.sleep(0.02)  # the waiting ends just after Live has answered
    assert changes(fake)[start_at:][:2] == RESET and changes(fake).count("stop_playback") == 1


def test_open_in_the_library_still_stops_live_at_once(fake: FakeLive, opened: Open) -> None:
    timers = Timers()
    web = opened(1, timers)
    made_set(web, "first")
    made_set(web, "second")
    web.workshop.link.wait()
    first = next(s["id"] for s in web.state()["library"] if s["description"] == "first")
    fake.playing = True
    fake.commands.clear()
    assert web.post("/set/open", {"set": first}).status == 200
    web.workshop.link.wait()
    assert changes(fake)[:2] == RESET and timers.waiting == []


def test_without_a_delay_no_timer_is_started(fake: FakeLive, opened: Open) -> None:
    timers = Timers()
    web = opened(0, timers)
    start_at = ready(web, fake)
    assert web.post("/set/reset").json()["live"]["note"] == "Live stopped at the start"
    heard(web, hits(), hits(p16=1))
    assert timers.waiting == []
    assert changes(fake)[start_at:] == RESET * 2


def test_the_delay_values() -> None:
    assert [reset_delay(v) for v in ("0", "1", "0.25", "10", "10.00", " 2.5 ")] == [
        0,
        1,
        0.25,
        10,
        10,
        2.5,
    ]
    for bad in ("-1", "11", "10.01", "abc", "1.234", "", "1e1", "nan"):
        with pytest.raises(ValueError):
            reset_delay(bad)


class Child:
    def __init__(self, argv: list[str]) -> None:
        self.argv = argv

    def poll(self) -> int | None:
        return 0

    def terminate(self) -> None:
        pass

    def kill(self) -> None:
        pass

    def wait(self, timeout: float | None = None) -> int:
        return 0


def started(tmp_path: Path, argv: list[str], environ: dict[str, str]) -> tuple[int, str, list]:
    children: list[Child] = []

    def spawn(command: list[str]) -> Child:
        children.append(Child(command))
        return children[-1]

    out = io.StringIO()
    args = ["--data", str(tmp_path / "d"), "--sets", str(tmp_path / "s"), *argv]
    code = start.main(args, environ=environ, spawn=spawn, ports=[], out=out, tick=0)
    return code, out.getvalue(), [child.argv for child in children]


def test_start_passes_the_delay_on_and_reads_the_variable(tmp_path: Path) -> None:
    code, _, argvs = started(tmp_path, ["--reset-delay", "1"], {})
    assert code == 0 and argvs[1][argvs[1].index("--reset-delay") + 1] == "1"
    code, _, argvs = started(tmp_path, [], {start.RESET_DELAY_VARIABLE: "0.5"})
    assert code == 0 and argvs[1][argvs[1].index("--reset-delay") + 1] == "0.5"
    code, _, argvs = started(tmp_path, ["--reset-delay", "0"], {start.RESET_DELAY_VARIABLE: "2"})
    assert code == 0 and "--reset-delay" not in argvs[1]
    code, _, argvs = started(tmp_path, [], {})
    assert code == 0 and "--reset-delay" not in argvs[1]


@pytest.mark.parametrize("bad", ["-1", "11", "abc", "1.234"])
def test_start_refuses_bad_delays_in_one_line(tmp_path: Path, bad: str) -> None:
    code, said, argvs = started(tmp_path, [f"--reset-delay={bad}"], {})
    assert code == 2 and argvs == []
    assert said.splitlines() == [said.strip()] and said.startswith("error: --reset-delay: ")
    code, said, argvs = started(tmp_path, [], {start.RESET_DELAY_VARIABLE: bad})
    assert code == 2 and argvs == [] and said.startswith("error: --reset-delay: ")


@pytest.mark.parametrize("bad", ["-1", "11", "abc", "1.234"])
def test_the_screen_refuses_bad_delays(bad: str, capsys: pytest.CaptureFixture[str]) -> None:
    from rhythm2set.screen.__main__ import main

    assert main([f"--reset-delay={bad}", "--no-browser"]) == 2
    err = capsys.readouterr().err
    assert err.splitlines() == [err.strip()] and err.startswith("error: --reset-delay: ")
