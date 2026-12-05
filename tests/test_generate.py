"""Tests for rhythm2set.generate against a fake local Stability AI server.

No test calls the real API.
"""

import array
import io
import json
import shlex
import wave
from pathlib import Path
from typing import Any

import fake_api
import pytest
from fake_api import KEY, FakeApi

from rhythm2set import audio, generate, words
from rhythm2set.stability import Client


def call(api: FakeApi, *args: str, use_env: bool = False) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    seeds = iter(range(101, 200))
    client = None if use_env else Client(key=KEY, base=api.base, poll_seconds=0, retry_seconds=0)
    code = generate.main(
        list(args),
        client=client,
        out=out,
        err=err,
        choose_seed=lambda: next(seeds),
        api_base=api.base,
        poll_seconds=0,
        retry_seconds=0,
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


def test_chorus_default_strength() -> None:
    by_part = {clip.id: clip.strength for clip in generate.CLIPS if clip.part == "chorus"}
    assert by_part == dict.fromkeys(by_part, 0.85) and len(by_part) == 3
    verses = [c.strength for c in generate.CLIPS if c.part == "verse" and c.source]
    assert verses == [0.9, 0.9]


def test_no_drum_words_after_the_lead() -> None:
    after_lead = [*words.COLUMN_WORDS.values(), *words.PART_WORDS.values(), words.ENDING]
    for text in after_lead:
        for word in DRUM_WORDS:
            assert word not in text.lower(), f"{text!r} mentions {word!r}"
    assert "no drums" in words.LEAD


@pytest.mark.parametrize("clip", generate.CLIPS, ids=generate.CLIP_IDS)
def test_prompt_order(clip: generate.ClipSpec) -> None:
    prompt = generate.prompt_for(clip, "warm rhodes", 88, "extra words")
    assert prompt.startswith(f"{words.LEAD}, ")
    assert prompt.endswith(", extra words, 88 BPM")
    rest = prompt.removeprefix(words.LEAD)
    for word in DRUM_WORDS:
        assert word not in rest.lower().replace("warm rhodes", "")
    part = words.PART_WORDS[clip.part]
    if part:
        assert prompt.index(part) < prompt.index("warm rhodes")
    expected = [
        words.LEAD,
        part,
        "warm rhodes",
        words.COLUMN_WORDS[clip.column],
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
    assert "prompt:   instrumental, no drums, warm rhodes, 88 BPM" in text
    assert text.count("duration: 21.818 s") == 6
    assert text.count("asked:    22 s, cut to the duration") == 6
    assert "source:   laid-back-verse" in text
    assert [line.split()[-1] for line in text.splitlines() if "strength:" in line] == [
        "none",
        "0.85",
        "0.9",
        "0.85",
        "0.9",
        "0.85",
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
        assert post.fields["duration"] == "22.000"
        assert int(post.fields["seed"]) > 0
    assert "strength" not in posts[0].fields
    assert [post.fields["strength"] for post in posts[1:]] == ["0.85", "0.9", "0.85", "0.9", "0.85"]
    # audio-to-audio sends the stored, cut source clip.
    assert posts[3].files["audio"] == (folder / "laid-back-verse.wav").read_bytes()
    # every result was polled twice: 202, then 200.
    assert len([s for s in api.sent if s.method == "GET"]) == 12

    data = record(folder)
    assert data["format"] == "rhythm2set-set"
    assert data["format_version"] == 1
    assert (data["description"], data["bpm"], data["bars"]) == ("warm rhodes", 88, 8)
    assert list(data["clips"]) == list(generate.CLIP_IDS)
    for index, (clip_id, entry) in enumerate(data["clips"].items()):
        assert audio.measure(folder / f"{clip_id}.wav") == (174545, 8000)
        assert (entry["frames"], entry["sample_rate"]) == (174545, 8000)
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


def test_previous_command(api: FakeApi, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from rhythm2set import previous

    folder = tmp_path / "s"
    assert call(api, "x", "--out", str(folder))[0] == 0
    first = (folder / "laid-back-verse.wav").read_bytes()
    assert previous.main([str(folder), "laid-back-verse"]) == 2
    assert "no earlier one" in capsys.readouterr().err

    args = ["--only", "laid-back-verse", "--words", "laid-back-verse=dusty"]
    assert call(api, "x", "--out", str(folder), *args)[0] == 0
    entry = record(folder)["clips"]["laid-back-verse"]
    assert (entry["version"], entry["words"]) == (2, "dusty")
    assert record(folder)["clips"]["laid-back-chorus"]["stale"] is True

    assert previous.main([str(folder), "laid-back-verse"]) == 0
    assert "version 1 is current" in capsys.readouterr().out
    data = record(folder)
    entry = data["clips"]["laid-back-verse"]
    assert (entry["version"], entry["words"], entry["file"]) == (1, "", "laid-back-verse.wav")
    assert [e["version"] for e in entry["earlier"]] == [2]
    assert entry["earlier"][0]["file"] == "laid-back-verse.v2.wav"
    assert data["clips"]["laid-back-chorus"]["stale"] is False
    assert (folder / "laid-back-verse.wav").read_bytes() == first


def test_a_run_that_stops_part_way_can_be_continued(api: FakeApi, tmp_path: Path) -> None:
    folder = tmp_path / "s"
    api.result_status, api.fail_after = 500, 3
    words = ["--words", "driving-chorus=brass stabs", "--words", "home-verse=dark"]
    code, out, err = call(api, "warm rhodes", "--out", str(folder), "--bpm", "90", *words)
    assert code == 1
    assert "status 500" in err and "(after 4 tries)" in err
    assert out.count("retrying:") == 3
    assert list(record(folder)["clips"]) == list(generate.CLIP_IDS[:3])
    hint = err.splitlines()[-1]
    assert hint.startswith("made: home-verse, home-chorus, laid-back-verse; to continue: ")
    command = hint.split("to continue: ")[1]
    assert command.endswith("--only laid-back-chorus driving-verse driving-chorus")
    assert "--bpm 90" in command and "--words=driving-chorus=brass stabs" in command
    assert "home-verse=dark" not in command

    api.result_status = 200
    sent = len(api.posts())
    args = command.split(" rhythm2set.generate ")[1]
    code, _, err = call(api, "warm rhodes", *shlex.split(args)[1:])
    assert (code, err) == (0, "")
    assert len(api.posts()) == sent + 3
    data = record(folder)
    assert list(data["clips"]) == list(generate.CLIP_IDS)
    assert "brass stabs" in data["clips"]["driving-chorus"]["prompt"]
    assert not any(entry["stale"] for entry in data["clips"].values())


def frames_of(path: Path) -> tuple[int, int, int, int, bytes]:
    with wave.open(str(path), "rb") as reader:
        return (
            reader.getnframes(),
            reader.getframerate(),
            reader.getnchannels(),
            reader.getsampwidth(),
            reader.readframes(reader.getnframes()),
        )


@pytest.mark.parametrize(
    ("bpm", "asked", "seconds", "frames"),
    [("90", "22.000", 22.0, 940800), ("96", "20.000", 20.0, 882000)],
)
def test_clips_are_cut_to_the_exact_length_of_their_bars(
    api: FakeApi, tmp_path: Path, bpm: str, asked: str, seconds: float, frames: int
) -> None:
    api.rate, api.channels, api.width, api.seconds = 44100, 2, 2, seconds
    folder = tmp_path / "s"
    code, _, err = call(api, "x", "--out", str(folder), "--bpm", bpm, "--only", "home-verse")
    assert (code, err) == (0, "")
    assert api.posts()[0].fields["duration"] == asked
    count, rate, channels, width, data = frames_of(folder / "home-verse.wav")
    assert (count, rate, channels, width) == (frames, 44100, 2, 2)
    entry = record(folder)["clips"]["home-verse"]
    assert (entry["frames"], entry["sample_rate"]) == (frames, 44100)
    assert entry["duration"] == pytest.approx(8 * 240 / float(bpm))
    samples = array.array("h", data)
    assert samples[0] != 0
    assert samples[-2:].tolist() == [0, 0]  # the last frame, both channels, is silent
    fade = samples[-2 * 220 :: 2].tolist()
    assert fade == sorted(fade, reverse=True) and fade[0] > fade[-1]


@pytest.mark.parametrize(
    ("change", "message"),
    [({"seconds": 21.0}, "926100 frames"), ({"body": b"RIFF-not-a-wav"}, "not a PCM WAV")],
)
def test_short_or_unreadable_audio_fails_the_clip_and_stores_nothing(
    api: FakeApi, tmp_path: Path, change: dict[str, Any], message: str
) -> None:
    api.rate = 44100
    for name, value in change.items():
        setattr(api, name, value)
    folder = tmp_path / "s"
    code, out, err = call(api, "x", "--out", str(folder), "--bpm", "90")
    assert code == 1
    assert err.startswith("error: home-verse: ") and message in err
    assert "nothing was stored" in err
    assert len(api.posts()) == 1
    assert not (folder / "home-verse.wav").exists()
    assert not (folder / "set.json").exists() or record(folder)["clips"] == {}


def test_plan_reports_stored_clips_of_the_wrong_length(
    api: FakeApi, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "s"
    assert call(api, "x", "--out", str(folder), "--bpm", "90")[0] == 0
    old = fake_api.wav(21.0, 8000, 1, 2, 30)
    (folder / "home-chorus.wav").write_bytes(old)
    before = all_written(folder)
    assert generate.main(["x", "--out", str(folder), "--bpm", "90", "--plan"]) == 0
    text = capsys.readouterr().out
    assert "not the exact length" in text
    assert "home-chorus: 168000 frames (21.000 s); 8 bars at 90 BPM are 170667 frames" in text
    assert "home-verse:" not in text.split("not the exact length")[1]
    assert all_written(folder) == before
