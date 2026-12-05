"""Tests for rhythm2set.generate against a fake local Stability AI server.

No test calls the real API.
"""

import io
import json
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from rhythm2set import generate, words
from rhythm2set.stability import Client

KEY = "sk-test-SECRET-4f9a"


@dataclass
class Sent:
    method: str
    path: str
    headers: dict[str, str]
    fields: dict[str, str] = field(default_factory=dict)
    files: dict[str, bytes] = field(default_factory=dict)


def parse_multipart(content_type: str, body: bytes) -> tuple[dict[str, str], dict[str, bytes]]:
    boundary = content_type.split("boundary=")[1].encode()
    fields: dict[str, str] = {}
    files: dict[str, bytes] = {}
    for part in body.split(b"--" + boundary)[1:-1]:
        head, _, data = part[2:].partition(b"\r\n\r\n")
        data = data[:-2]
        disposition = head.decode().split("\r\n")[0]
        name = disposition.split('name="')[1].split('"')[0]
        if "filename=" in disposition:
            files[name] = data
        else:
            fields[name] = data.decode()
    return fields, files


class FakeApi:
    """Plays submit (202 + id) then poll (202 once, then 200 with audio)."""

    def __init__(self) -> None:
        self.sent: list[Sent] = []
        self.result_status = 200
        self.echo_key_in_error = False
        self._polls: dict[str, int] = {}
        self._prompts: dict[str, str] = {}
        api = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def _answer(self, status: int, body: bytes) -> None:
                self.send_response(status)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:
                length = int(self.headers["content-length"])
                fields, files = parse_multipart(
                    self.headers["content-type"], self.rfile.read(length)
                )
                api.sent.append(
                    Sent(
                        "POST",
                        self.path,
                        {k.lower(): v for k, v in self.headers.items()},
                        fields,
                        files,
                    )
                )
                generation = f"gen-{len(api.sent)}"
                api._prompts[generation] = fields["prompt"]
                self._answer(202, json.dumps({"id": generation}).encode())

            def do_GET(self) -> None:
                api.sent.append(
                    Sent("GET", self.path, {k.lower(): v for k, v in self.headers.items()})
                )
                generation = self.path.rsplit("/", 1)[1]
                api._polls[generation] = api._polls.get(generation, 0) + 1
                if api._polls[generation] == 1:
                    self._answer(202, b'{"status": "in-progress"}')
                elif api.result_status != 200:
                    detail = self.headers["authorization"] if api.echo_key_in_error else "boom"
                    self._answer(api.result_status, f'{{"errors": ["{detail}"]}}'.encode())
                else:
                    self._answer(200, b"RIFF" + api._prompts[generation].encode())

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def posts(self) -> list[Sent]:
        return [request for request in self.sent if request.method == "POST"]


@pytest.fixture
def api() -> Iterator[FakeApi]:
    fake = FakeApi()
    thread = threading.Thread(target=fake.server.serve_forever, args=(0.05,), daemon=True)
    thread.start()
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


def call(api: FakeApi, *args: str, use_env: bool = False) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    seeds = iter(range(101, 200))
    client = None if use_env else Client(key=KEY, base=api.base, poll_seconds=0)
    code = generate.main(
        list(args),
        client=client,
        out=out,
        err=err,
        choose_seed=lambda: next(seeds),
        api_base=api.base,
        poll_seconds=0,
    )
    return code, out.getvalue(), err.getvalue()


def record(folder: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((folder / "set.json").read_text())
    return data


def test_duration_arithmetic() -> None:
    assert generate.duration_seconds(8, 88) == pytest.approx(21.818181, rel=1e-6)
    assert generate.duration_seconds(8, 120) == 16
    assert generate.duration_seconds(4, 60) == 16


@pytest.mark.parametrize(("bars", "bpm"), [("1", "120"), ("200", "60")])
def test_refuses_durations_outside_the_audio_to_audio_range(
    api: FakeApi, tmp_path: Path, bars: str, bpm: str
) -> None:
    code, _, err = call(api, "x", "--out", str(tmp_path / "s"), "--bars", bars, "--bpm", bpm)
    assert code == 2
    assert "6 to 380 s" in err
    assert api.sent == []


DRUM_WORDS = ("drum", "percussion")


def test_no_drum_words_after_the_lead() -> None:
    after_lead = [*words.COLUMN_WORDS.values(), *words.PART_WORDS.values(), words.ENDING]
    for text in after_lead:
        for word in DRUM_WORDS:
            assert word not in text.lower(), f"{text!r} mentions {word!r}"
    assert "no drums" in words.LEAD


@pytest.mark.parametrize("clip", generate.CLIPS, ids=generate.CLIP_IDS)
def test_prompt_order(clip: generate.ClipSpec) -> None:
    prompt = generate.prompt_for(clip, "warm rhodes", 88, "extra words")
    assert prompt.startswith(f"warm rhodes, {words.LEAD}, ")
    assert prompt.endswith(", extra words, 88 BPM")
    rest = prompt.removeprefix(f"warm rhodes, {words.LEAD}")
    for word in DRUM_WORDS:
        assert word not in rest.lower()
    expected = [
        "warm rhodes",
        words.LEAD,
        words.COLUMN_WORDS[clip.column],
        words.PART_WORDS[clip.part],
        "extra words",
        "88 BPM",
    ]
    assert prompt == ", ".join(part for part in expected if part)


def test_plan_for_a_default_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("STABILITY_API_KEY", raising=False)
    folder = tmp_path / "first"
    assert generate.main(["warm rhodes", "--out", str(folder), "--plan"]) == 0
    text = capsys.readouterr().out
    heads = [line.split()[0] for line in text.splitlines() if not line.startswith(" ")]
    assert heads == list(generate.CLIP_IDS)
    assert "prompt:   warm rhodes, instrumental, no drums, 88 BPM" in text
    assert text.count("duration: 21.818 s") == 6
    assert "source:   laid-back-verse" in text
    assert [line.split()[-1] for line in text.splitlines() if "strength:" in line] == [
        "none",
        "0.75",
        "0.9",
        "0.75",
        "0.9",
        "0.75",
    ]
    assert not folder.exists()


def test_full_run_writes_six_clips_and_the_record(api: FakeApi, tmp_path: Path) -> None:
    folder = tmp_path / "first"
    code, out, err = call(api, "warm rhodes", "--out", str(folder))
    assert (code, err) == (0, "")

    posts = api.posts()
    assert [post.path.rsplit("/", 1)[1] for post in posts] == ["text-to-audio"] + [
        "audio-to-audio"
    ] * 5
    assert [post.fields["prompt"] for post in posts] == [
        generate.prompt_for(clip, "warm rhodes", 88) for clip in generate.CLIPS
    ]
    for post in posts:
        assert post.headers["authorization"] == f"Bearer {KEY}"
        assert post.headers["accept"] == "audio/*"
        assert post.fields["model"] == "stable-audio-3"
        assert post.fields["output_format"] == "wav"
        assert post.fields["duration"] == "21.818"
        assert int(post.fields["seed"]) > 0
    assert "strength" not in posts[0].fields
    assert [post.fields["strength"] for post in posts[1:]] == ["0.75", "0.9", "0.75", "0.9", "0.75"]
    # audio-to-audio sends the source clip: the fake audio carries the source's prompt.
    assert posts[3].files["audio"] == b"RIFF" + posts[2].fields["prompt"].encode()
    # every result was polled twice: 202, then 200.
    assert len([s for s in api.sent if s.method == "GET"]) == 12

    data = record(folder)
    assert data["format"] == "rhythm2set-set"
    assert data["format_version"] == 1
    assert (data["description"], data["bpm"], data["bars"]) == ("warm rhodes", 88, 8)
    assert list(data["clips"]) == list(generate.CLIP_IDS)
    for index, (clip_id, entry) in enumerate(data["clips"].items()):
        assert (folder / f"{clip_id}.wav").read_bytes() == b"RIFF" + entry["prompt"].encode()
        assert entry["version"] == 1
        assert entry["seed"] == 101 + index
        assert entry["duration"] == pytest.approx(21.818181, rel=1e-6)
        assert entry["stale"] is False
        assert entry["earlier"] == []
    assert data["clips"]["laid-back-chorus"]["source"] == "laid-back-verse"
    assert data["clips"]["home-verse"]["strength"] is None
    assert "driving-chorus: version 1" in out


def test_only_with_a_missing_source_stops_before_sending(api: FakeApi, tmp_path: Path) -> None:
    code, _, err = call(api, "x", "--out", str(tmp_path / "s"), "--only", "laid-back-chorus")
    assert code == 2
    assert "laid-back-verse" in err
    assert api.sent == []


def test_remaking_a_verse_keeps_the_old_one_and_marks_clips_out_of_date(
    api: FakeApi, tmp_path: Path
) -> None:
    folder = tmp_path / "s"
    assert call(api, "x", "--out", str(folder))[0] == 0
    first = (folder / "home-verse.wav").read_bytes()

    code, out, _ = call(
        api, "x", "--out", str(folder), "--only", "home-verse", "--words", "home-verse=darker"
    )
    assert code == 0
    data = record(folder)
    verse = data["clips"]["home-verse"]
    assert verse["version"] == 2
    assert "darker" in verse["prompt"]
    assert (folder / "home-verse.v1.wav").read_bytes() == first
    assert verse["earlier"][0]["file"] == "home-verse.v1.wav"
    assert verse["earlier"][0]["version"] == 1
    stale = {key for key, entry in data["clips"].items() if entry["stale"]}
    assert stale == {"home-chorus", "laid-back-verse", "driving-verse"}
    assert "out of date" in out

    assert call(api, "x", "--out", str(folder), "--only", "laid-back-verse")[0] == 0
    data = record(folder)
    assert data["clips"]["laid-back-verse"]["stale"] is False
    assert data["clips"]["laid-back-chorus"]["stale"] is True
    assert (folder / "laid-back-verse.v1.wav").exists()


def test_words_and_strength_options(api: FakeApi, tmp_path: Path) -> None:
    code, _, _ = call(
        api,
        "x",
        "--out",
        str(tmp_path / "s"),
        "--words",
        "driving-chorus=brass stabs",
        "--strength",
        "home-chorus=0.6",
    )
    assert code == 0
    posts = {post.fields["prompt"]: post for post in api.posts()}
    chorus = [p for p in posts if "brass stabs" in p]
    assert len(chorus) == 1 and chorus[0].index("brass stabs") < chorus[0].index("88 BPM")
    assert api.posts()[1].fields["strength"] == "0.6"


@pytest.mark.parametrize(
    "option", ["home-verse=0.5", "home-chorus=1.5", "home-chorus=loud", "nope=0.5"]
)
def test_bad_strength_is_refused(api: FakeApi, tmp_path: Path, option: str) -> None:
    code, _, err = call(api, "x", "--out", str(tmp_path / "s"), "--strength", option)
    assert code == 2 and err.startswith("error:")
    assert api.sent == []


def test_missing_key_stops_before_any_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("STABILITY_API_KEY", raising=False)

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("a request was sent")

    monkeypatch.setattr("urllib.request.urlopen", refuse)
    folder = tmp_path / "s"
    assert generate.main(["x", "--out", str(folder)]) == 2
    assert "STABILITY_API_KEY" in capsys.readouterr().err
    assert not folder.exists()


def all_written(folder: Path) -> bytes:
    return b"".join(path.read_bytes() for path in sorted(folder.rglob("*")) if path.is_file())


def test_key_is_absent_from_every_output(
    api: FakeApi, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STABILITY_API_KEY", KEY)
    folder = tmp_path / "s"
    code, out, err = call(api, "x", "--out", str(folder), use_env=True)
    assert code == 0
    assert api.posts()[0].headers["authorization"] == f"Bearer {KEY}"

    api.result_status = 500
    api.echo_key_in_error = True
    code, out2, err2 = call(api, "x", "--out", str(folder), "--only", "home-verse", use_env=True)
    assert code == 1
    assert "status 500" in err2
    assert "***" in err2
    for text in (out, err, out2, err2):
        assert KEY not in text
    assert KEY.encode() not in all_written(folder)
