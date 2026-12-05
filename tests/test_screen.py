"""Tests for rhythm2set.screen over HTTP on a free local port, against the fake API.

No test calls the real API, a real engine or Live, and none opens a browser.
"""

import io
import json
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fake_api import KEY, FakeApi
from mpc_iml.sets import read_set

from rhythm2set import generate, live
from rhythm2set.screen.link import LiveLink
from rhythm2set.screen.server import SetScreen, page
from rhythm2set.screen.workshop import Workshop

ALL = list(generate.CLIP_IDS)


@dataclass
class Answer:
    status: int
    body: bytes
    headers: dict[str, str]

    def json(self) -> Any:
        return json.loads(self.body)


class Page:
    """Talks to the screen the way its page does, keeping every answer."""

    def __init__(self, screen: SetScreen, workshop: Workshop, log: io.StringIO) -> None:
        self.screen = screen
        self.workshop = workshop
        self.log = log
        self.answers: list[bytes] = []
        self.base = screen.url.rstrip("/")

    def request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        token: str | None = "own",
        headers: dict[str, str] | None = None,
    ) -> Answer:
        sent = {"Content-Type": "application/json"}
        if token is not None:
            sent["X-Screen-Token"] = self.screen.token if token == "own" else token
        sent.update(headers or {})
        data = None if body is None else json.dumps(body).encode()
        if method == "POST" and data is None:
            data = b""
        request = urllib.request.Request(self.base + path, data=data, method=method, headers=sent)
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                answer = Answer(response.status, response.read(), dict(response.headers))
        except urllib.error.HTTPError as error:
            answer = Answer(error.code, error.read(), dict(error.headers))
        self.answers.append(answer.body)
        return answer

    def state(self) -> dict[str, Any]:
        answer = self.request("GET", "/set/state")
        assert answer.status == 200
        found: dict[str, Any] = answer.json()
        return found

    def post(self, path: str, body: dict[str, Any] | None = None) -> Answer:
        return self.request("POST", path, body or {})

    def until(self, check: Callable[[dict[str, Any]], bool], seconds: float = 5) -> dict[str, Any]:
        end = time.monotonic() + seconds
        while True:
            found = self.state()
            if check(found):
                return found
            assert time.monotonic() < end, f"timed out; last state: {found}"
            time.sleep(0.01)

    def settled(self) -> dict[str, Any]:
        return self.until(lambda s: s["job"] is None)

    def audio(self, clip: str, token: str | None = "own", **headers: str) -> Answer:
        query = "" if token is None else f"?token={self.screen.token if token == 'own' else token}"
        return self.request("GET", f"/set/audio/{clip}{query}", token=None, headers=headers)


def open_page(
    api: FakeApi,
    sets: Path,
    environ: dict[str, str] | None = None,
    retry_seconds: float = 0,
    link: LiveLink | None = None,
    data: Path | None = None,
    move: str = "hats-16ths",
) -> tuple[Page, Callable[[], None]]:
    seeds = iter(range(1001, 9999))
    log = io.StringIO()
    workshop = Workshop(
        sets,
        api_base=api.base,
        poll_seconds=0,
        retry_seconds=retry_seconds,
        choose_seed=lambda: next(seeds),
        environ={"STABILITY_API_KEY": KEY} if environ is None else environ,
        out=log,
        link=link,
        data=data,
        move=move,
    )
    screen = SetScreen(workshop, http_port=0, control_port=0, reply_port=0, tick=0.05)
    screen.start()
    return Page(screen, workshop, log), screen.close


@pytest.fixture
def web(api: FakeApi, tmp_path: Path) -> Iterator[Page]:
    found, close = open_page(api, tmp_path / "sets")
    yield found
    close()


def made_set(web: Page, description: str = "warm rhodes") -> dict[str, Any]:
    assert web.post("/set/new", {"description": description}).status == 200
    return web.settled()


def prompts(api: FakeApi) -> list[str]:
    return [post.fields["prompt"] for post in api.posts()]


# --- the page ---------------------------------------------------------------------------


def test_page_keeps_the_toolkit_screen_and_replaces_the_band_block(web: Page) -> None:
    answer = web.request("GET", "/", token=None)
    assert answer.status == 200
    text = answer.body.decode()
    assert web.screen.token in text and "__SCREEN_TOKEN__" not in text
    for kept in ("The band hears", "Your drums", "Variation", 'id="page-pads"', 'id="page-live"'):
        assert kept in text
    for new in ("The band plays", "Made by", "Stable Audio 3", "Describe", "Remake", "Previous"):
        assert new in text
    assert '<span class="lab">Set</span><b id="title">' not in text
    # the toolkit's script still finds what it draws into
    assert text.count('id="map"') == 1 and text.count('id="title"') == 1
    for colour in ("#d8c6a0", "#a394ff", "#56d3c2", "#ff8a65", "#ffb23e"):
        assert colour in text
    for words in ("from your words", "state.moves", "GENERATING"):
        assert words in text
    for words in ("RETRYING", "Continue", "/set/continue"):
        assert words in text
    assert page().count("<script>") == 2


def test_toolkit_routes_still_answer(web: Page) -> None:
    assert web.request("GET", "/control", token=None).status == 405
    refused = web.request("POST", "/control", {"page": "pads", "control": "x"}, token=None)
    assert refused.status == 403
    asked = web.request("POST", "/control", {"page": "pads", "control": "nope", "args": []})
    assert asked.status == 400
    assert web.screen.url.startswith("http://127.0.0.1:")


def test_the_state_carries_the_captions_of_the_moves(web: Page) -> None:
    assert web.state()["moves"] == {
        "laid-back": {"move": "half-time", "caption": "play half-time"},
        "driving": {"move": "hats-16ths", "caption": "play 16th hats"},
    }


def test_a_new_set_writes_the_chosen_move_and_the_page_says_it(
    api: FakeApi, tmp_path: Path
) -> None:
    data = tmp_path / "data"
    web, close = open_page(api, tmp_path / "sets", data=data, move="double-time")
    try:
        assert web.state()["moves"]["driving"]["caption"] == "play double-time"
        made_set(web)
        found = read_set(data / "sets" / "rhythm2set.json")
        assert found.variants[2].move == "double-time"
        # the caption follows the set file the engine reads, even one written otherwise
        (data / "sets" / "rhythm2set.json").write_text(live.set_file_text(88, "four-on-the-floor"))
        assert web.state()["moves"]["driving"] == {
            "move": "four-on-the-floor",
            "caption": "play four-on-the-floor",
        }
    finally:
        close()


# --- making a set -----------------------------------------------------------------------


def test_full_run_through_the_status_route(api: FakeApi, web: Page) -> None:
    empty = web.state()
    assert [c["state"] for c in empty["clips"].values()] == ["empty"] * 6
    assert (empty["made"], empty["job"], empty["bpm"], empty["bars"]) == (0, None, 88, 8)

    api.hold = threading.Semaphore(0)
    assert web.post("/set/new", {"description": "warm rhodes"}).status == 200
    for index, clip in enumerate(ALL):
        seen = web.until(lambda s, c=clip: s["job"] is not None and s["job"]["now"] == c)
        assert seen["clips"][clip]["state"] == "generating"
        assert seen["job"]["done"] == index and seen["job"]["of"] == 6
        assert seen["job"]["kind"] == "set"
        assert [seen["clips"][c]["state"] for c in ALL[:index]] == ["ready"] * index
        assert [seen["clips"][c]["state"] for c in ALL[index + 1 :]] == ["empty"] * (5 - index)
        api.hold.release()
    final = web.settled()
    assert final["made"] == 6 and final["error"] is None and final["stale"] == []
    assert final["description"] == "warm rhodes"
    for clip in ALL:
        entry = final["clips"][clip]
        assert (entry["state"], entry["version"], entry["versions"]) == ("ready", 1, 1)
        assert entry["can_back"] is False
    assert final["clips"]["home-verse"]["has_strength"] is False
    assert final["clips"]["home-chorus"]["strength"] == 0.85
    assert prompts(api) == [generate.prompt_for(c, "warm rhodes", 88) for c in generate.CLIPS]
    assert (web.workshop.folder / "set.json").exists()


def test_a_new_set_keeps_the_old_one_aside(api: FakeApi, web: Page) -> None:
    made_set(web, "first")
    made_set(web, "second")
    sets = web.workshop.sets
    assert generate.load_record(sets / "current")["description"] == "second"
    kept = [p for p in sets.iterdir() if p.name.startswith("set-")]
    assert len(kept) == 1
    assert generate.load_record(kept[0])["description"] == "first"


def test_a_failed_new_set_leaves_the_set_as_it_was(api: FakeApi, web: Page) -> None:
    made_set(web, "first")
    before = (web.workshop.folder / "home-verse.wav").read_bytes()
    api.result_status = 500
    assert web.post("/set/new", {"description": "second"}).status == 200
    after = web.settled()
    assert "status 500" in after["error"] and "\n" not in after["error"]
    assert after["description"] == "first" and after["made"] == 6
    assert (web.workshop.folder / "home-verse.wav").read_bytes() == before
    assert any(p.name.endswith("-unfinished") for p in web.workshop.sets.iterdir())


def test_a_new_set_that_fails_part_way_keeps_its_clips(api: FakeApi, web: Page) -> None:
    made_set(web, "first")
    api.result_status, api.fail_after = 500, 6 + 3
    assert web.post("/set/new", {"description": "second"}).status == 200
    failed = web.settled()
    assert "status 500" in failed["error"] and "press Continue" in failed["error"]
    assert failed["description"] == "second" and failed["made"] == 3
    assert failed["missing"] == ALL[3:] and failed["can_continue"] is True
    assert [failed["clips"][c]["state"] for c in ALL] == ["ready"] * 3 + ["empty"] * 3
    kept = [p for p in web.workshop.sets.iterdir() if p.name.startswith("set-")]
    assert [generate.load_record(p)["description"] for p in kept] == ["first"]
    assert "error:" in web.log.getvalue() and "retrying:" in web.log.getvalue()

    # the page still answers: a clip plays, the status route reports no job
    assert web.audio("home-verse").status == 200
    assert web.audio("driving-chorus").status == 404
    assert web.post("/set/previous", {"clip": "home-verse"}).status == 400  # answers, no v0

    api.result_status = 200
    sent = len(api.posts())
    answer = web.post("/set/continue")
    assert answer.status == 200 and answer.json()["job"]["clips"] == ALL[3:]
    final = web.settled()
    assert final["made"] == 6 and final["error"] is None and final["can_continue"] is False
    assert final["missing"] == [] and final["stale"] == []
    assert prompts(api)[sent:] == [generate.prompt_for(c, "second", 88) for c in generate.CLIPS[3:]]
    assert web.post("/set/continue").status == 400  # nothing missing


def test_a_failed_job_ends_and_every_route_answers(
    api: FakeApi, web: Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    made_set(web)

    def broken(*args: Any, **kwargs: Any) -> None:
        raise KeyError("something unexpected")

    monkeypatch.setattr("rhythm2set.screen.workshop.run", broken)
    assert web.post("/set/again", {"clip": "home-verse"}).status == 200
    failed = web.settled()
    assert failed["job"] is None and "KeyError" in failed["error"]
    monkeypatch.undo()
    assert web.post("/set/again", {"clip": "home-chorus"}).status == 200
    assert web.settled()["error"] is None
    assert web.post("/set/previous", {"clip": "home-chorus"}).status == 200


def test_a_retried_clip_shows_as_retrying(api: FakeApi, tmp_path: Path) -> None:
    web, close = open_page(api, tmp_path / "sets", retry_seconds=0.5)
    try:
        api.busy_polls = 1
        assert web.post("/set/new", {"description": "x"}).status == 200
        seen = web.until(lambda s: s["clips"]["home-verse"]["state"] == "retrying")
        assert "status 503" in seen["job"]["retry"]
        api.busy_polls = 0
        assert web.until(lambda s: s["job"] is None, seconds=10)["made"] == 6
    finally:
        close()


def test_make_again_with_words_and_strength(api: FakeApi, web: Page) -> None:
    made_set(web)
    answer = web.post("/set/again", {"clip": "home-chorus", "words": "less busy", "strength": 0.6})
    assert answer.status == 200
    assert answer.json()["job"]["clips"] == ["home-chorus"]
    final = web.settled()
    post = api.posts()[-1]
    assert "less busy" in post.fields["prompt"] and post.fields["strength"] == "0.6"
    chorus = final["clips"]["home-chorus"]
    assert (chorus["version"], chorus["versions"], chorus["can_back"]) == (2, 2, True)
    assert (chorus["words"], chorus["strength"]) == ("less busy", 0.6)
    assert final["stale"] == []
    for bad in (0.4, 1.2, "loud", True):
        refused = web.post("/set/again", {"clip": "home-chorus", "strength": bad})
        assert refused.status == 400
    assert len(api.posts()) == 7


def test_out_of_date_marks_and_the_remake(api: FakeApi, web: Page) -> None:
    made_set(web)
    web.post("/set/again", {"clip": "laid-back-chorus", "words": "no horns", "strength": 0.8})
    web.settled()
    assert web.post("/set/remake").status == 400  # nothing out of date yet

    web.post("/set/again", {"clip": "home-verse", "words": "darker"})
    first = web.settled()
    assert first["stale"] == ["home-chorus", "laid-back-verse", "driving-verse"]
    assert len(api.posts()) == 8

    assert web.post("/set/remake").status == 200
    second = web.settled()
    remade = [p.fields["prompt"] for p in api.posts()[8:]]
    assert len(remade) == 3
    for prompt, clip in zip(
        remade, ["home-chorus", "laid-back-verse", "driving-verse"], strict=True
    ):
        spec = next(c for c in generate.CLIPS if c.id == clip)
        assert prompt == generate.prompt_for(spec, "warm rhodes", 88)
    assert second["stale"] == ["laid-back-chorus", "driving-chorus"]

    web.post("/set/remake")
    third = web.settled()
    assert third["stale"] == []
    last = api.posts()[-2]
    assert "no horns" in last.fields["prompt"] and last.fields["strength"] == "0.8"


def test_previous_goes_back_one_version(api: FakeApi, web: Page) -> None:
    made_set(web)
    folder = web.workshop.folder
    first = (folder / "home-verse.wav").read_bytes()
    assert web.post("/set/previous", {"clip": "home-verse"}).status == 400

    web.post("/set/again", {"clip": "home-verse", "words": "darker"})
    assert len(web.settled()["stale"]) == 3
    second = (folder / "home-verse.wav").read_bytes()

    back = web.post("/set/previous", {"clip": "home-verse"})
    assert back.status == 200
    state = back.json()
    verse = state["clips"]["home-verse"]
    assert (verse["version"], verse["versions"], verse["can_back"]) == (1, 2, False)
    assert state["stale"] == []  # the others were made from version 1
    assert (folder / "home-verse.wav").read_bytes() == first
    assert (folder / "home-verse.v2.wav").read_bytes() == second
    assert not (folder / "home-verse.v1.wav").exists()

    web.post("/set/again", {"clip": "home-verse"})
    verse = web.settled()["clips"]["home-verse"]
    assert (verse["version"], verse["versions"]) == (3, 3)
    assert (folder / "home-verse.v1.wav").read_bytes() == first
    assert (
        web.post("/set/previous", {"clip": "home-verse"}).json()["clips"]["home-verse"]["version"]
        == 2
    )
    assert (folder / "home-verse.wav").read_bytes() == second
    record = generate.load_record(folder)["clips"]["home-verse"]
    assert [e["version"] for e in record["earlier"]] == [1, 3]
    assert web.post("/set/previous", {"clip": "nope"}).status == 400


def test_one_job_at_a_time(api: FakeApi, web: Page) -> None:
    made_set(web)
    api.hold = threading.Semaphore(0)
    assert web.post("/set/again", {"clip": "home-verse"}).status == 200
    web.until(lambda s: s["clips"]["home-verse"]["state"] == "generating")
    for path, body in (
        ("/set/new", {"description": "x"}),
        ("/set/again", {"clip": "home-chorus"}),
        ("/set/remake", {}),
        ("/set/previous", {"clip": "home-chorus"}),
    ):
        refused = web.post(path, body)
        assert refused.status == 409
        assert "being made" in refused.json()["error"]
    api.hold.release()
    assert web.settled()["clips"]["home-verse"]["version"] == 2
    assert len(api.posts()) == 7


# --- audio --------------------------------------------------------------------------------


def test_audio_route(web: Page) -> None:
    assert web.audio("home-verse").status == 404  # nothing made yet
    made_set(web)
    folder = web.workshop.folder
    (web.workshop.sets / "secret.wav").write_bytes(b"secret")
    whole = web.audio("driving-chorus")
    assert whole.status == 200 and whole.headers["Content-Type"] == "audio/wav"
    assert whole.body == (folder / "driving-chorus.wav").read_bytes()
    assert whole.headers["Accept-Ranges"] == "bytes"
    part = web.audio("driving-chorus", Range="bytes=0-3")
    assert (part.status, part.body) == (206, b"RIFF")
    assert part.headers["Content-Range"] == f"bytes 0-3/{len(whole.body)}"
    for clip in (
        "set.json",
        "home-verse.wav",
        "..%2Fsecret.wav",
        "../secret",
        "%2e%2e/secret.wav",
        "home-verse.v1",
        "",
    ):
        answer = web.audio(clip)
        assert answer.status in (403, 404), clip
        assert answer.body != b"secret"
    assert web.audio("home-verse", token=None).status == 403
    assert web.audio("home-verse", token="wrong").status == 403


# --- key and token ------------------------------------------------------------------------


def test_missing_key_still_shows_the_set(api: FakeApi, tmp_path: Path) -> None:
    sets = tmp_path / "sets"
    with_key, close = open_page(api, sets)
    made_set(with_key)
    close()
    sent = len(api.sent)

    web, close = open_page(api, sets, environ={})
    try:
        assert web.request("GET", "/", token=None).status == 200
        state = web.state()
        assert state["made"] == 6 and state["key_variable"] == "STABILITY_API_KEY"
        assert web.audio("home-verse").status == 200
        for path, body in (
            ("/set/new", {"description": "x"}),
            ("/set/again", {"clip": "home-verse"}),
        ):
            refused = web.post(path, body)
            assert refused.status == 400
            assert "STABILITY_API_KEY is not set" in refused.json()["error"]
        assert web.post("/set/previous", {"clip": "home-verse"}).status == 400  # no v0
        assert len(api.sent) == sent
    finally:
        close()


@pytest.mark.parametrize(
    "path", ["/set/new", "/set/again", "/set/remake", "/set/previous", "/set/state"]
)
def test_routes_need_the_token(api: FakeApi, web: Page, path: str) -> None:
    method = "GET" if path == "/set/state" else "POST"
    body = None if method == "GET" else {"description": "x", "clip": "home-verse"}
    address = web.screen.address
    for token, headers in (
        (None, {}),
        ("wrong", {}),
        ("own", {"Origin": "http://evil.example"}),
        ("own", {"Host": f"localhost:{address.split(':')[1]}"}),
    ):
        answer = web.request(method, path, body, token=token, headers=headers)
        assert answer.status == 403, (token, headers)
    assert api.sent == []
    assert web.request(method, path, body, headers={"Origin": f"http://{address}"}).status in (
        200,
        400,
    )


def test_the_key_is_absent_from_every_answer_and_the_log(api: FakeApi, web: Page) -> None:
    made_set(web)
    web.post("/set/again", {"clip": "home-chorus", "words": "less busy", "strength": 0.6})
    web.settled()
    web.post("/set/previous", {"clip": "home-chorus"})
    web.request("GET", "/", token=None)
    web.audio("home-verse")
    api.result_status = 500
    api.echo_key_in_error = True
    web.post("/set/again", {"clip": "home-verse"})
    failed = web.settled()
    assert "***" in failed["error"]
    assert api.posts()[0].headers["authorization"] == f"Bearer {KEY}"
    assert len(web.answers) > 10
    for body in web.answers:
        assert KEY.encode() not in body
    assert "error:" in web.log.getvalue() and KEY not in web.log.getvalue()
    files = b"".join(p.read_bytes() for p in web.workshop.sets.rglob("*") if p.is_file())
    assert KEY.encode() not in files
