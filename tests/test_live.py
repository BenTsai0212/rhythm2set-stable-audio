"""Tests for rhythm2set.live against a fake local Remote Script server.

No test needs Live.
"""

import io
import json
import socketserver
from pathlib import Path
from typing import Any

import pytest
from fake_live import FakeLive
from mpc_iml.grooves.feel import MOVES
from mpc_iml.sets import parse_set, read_set

from rhythm2set import live
from rhythm2set.generate import CLIP_IDS


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    clips = {clip_id: {"version": 1, "file": f"{clip_id}.wav"} for clip_id in CLIP_IDS}
    record = {"format": "rhythm2set-set", "format_version": 1, "bpm": 88, "clips": clips}
    (tmp_path / "set.json").write_text(json.dumps(record), encoding="utf-8")
    for clip_id in CLIP_IDS:
        (tmp_path / f"{clip_id}.wav").write_bytes(b"RIFF")
    return tmp_path


def run(fake: FakeLive, *args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    command, *rest = args
    code = live.main([command, *rest, "--port", str(fake.port)], out=out, err=err)
    return code, out.getvalue(), err.getvalue()


def test_check_prints_tempo_and_tracks_and_changes_nothing(fake: FakeLive) -> None:
    code, out, _ = run(fake, "check")
    assert code == 0
    assert "tempo 88 BPM, 2 tracks" in out
    assert "0: Drums (MIDI, 8 clip slots)" in out
    assert "1: Clips (audio, 8 clip slots)" in out
    assert fake.changes() == []


def test_send_to_empty_slots(fake: FakeLive, folder: Path) -> None:
    code, out, err = run(fake, "send", str(folder), "--track", "1")
    assert (code, err) == (0, "")
    expected: list[tuple[str, dict[str, Any]]] = []
    for row, clip_id in enumerate(CLIP_IDS):
        where = {"track_index": 1, "clip_index": row}
        path = str((folder / f"{clip_id}.wav").resolve())
        expected += [
            ("create_audio_clip", {**where, "path": path}),
            ("set_clip_name", {**where, "name": clip_id}),
        ]
    assert fake.changes() == expected
    assert out.splitlines() == [f"{c}: track 1, row {r} (new)" for r, c in enumerate(CLIP_IDS)]


def test_send_replaces_a_clip_in_an_occupied_slot(fake: FakeLive, folder: Path) -> None:
    fake.tracks[1]["slots"][0] = True
    code, out, _ = run(fake, "send", str(folder), "--track", "Clips", "--only", "home-verse")
    assert code == 0
    where = {"track_index": 1, "clip_index": 0}
    assert [c for c, _ in fake.changes()] == ["delete_clip", "create_audio_clip", "set_clip_name"]
    assert fake.changes()[0] == ("delete_clip", where)
    assert "home-verse: track 1, row 0 (replaced)" in out


def test_paths_are_absolute(fake: FakeLive, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(folder.parent)
    assert run(fake, "send", folder.name, "--track", "1", "--only", "home-verse")[0] == 0
    path = next(p["path"] for c, p in fake.changes() if c == "create_audio_clip")
    assert Path(path).is_absolute() and Path(path) == (folder / "home-verse.wav").resolve()


def test_the_fake_refuses_a_relative_path_like_the_remote_script(fake: FakeLive) -> None:
    reply = fake.answer("create_audio_clip", {"track_index": 1, "clip_index": 0, "path": "a.wav"})
    assert reply == {
        "status": "error",
        "message": "Audio file path must be absolute (got: a.wav)",
    }
    assert fake.tracks[1]["slots"][0] is False


def test_put_clip_sends_an_absolute_path_for_a_relative_one(
    fake: FakeLive, folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(folder)
    with live.Live(port=fake.port) as connection:
        target = live.audio_track(connection, 1, [0])
        live.put_clip(connection, target, "home-verse", 0, Path("home-verse.wav"))
    path = next(p["path"] for c, p in fake.changes() if c == "create_audio_clip")
    assert path == str((folder / "home-verse.wav").resolve())
    assert fake.tracks[1]["slots"][0] is True


def test_only_and_scenes(fake: FakeLive, folder: Path) -> None:
    code, _, _ = run(
        fake,
        "send",
        str(folder),
        "--track",
        "1",
        "--only",
        "driving-chorus",
        "laid-back-verse",
        "--scenes",
        "driving-chorus=7",
    )
    assert code == 0
    named = [(p["clip_index"], p["name"]) for c, p in fake.changes() if c == "set_clip_name"]
    assert named == [(2, "laid-back-verse"), (7, "driving-chorus")]


def test_scenes_that_collide_are_refused(fake: FakeLive, folder: Path) -> None:
    code, _, err = run(fake, "send", str(folder), "--track", "1", "--scenes", "home-chorus=0")
    assert code == 1 and "both go to scene row 0" in err
    assert fake.commands == []


@pytest.mark.parametrize("track", ["0", "Drums"])
def test_a_midi_track_is_refused_and_nothing_changes(
    fake: FakeLive, folder: Path, track: str
) -> None:
    code, _, err = run(fake, "send", str(folder), "--track", track)
    assert code == 1
    assert "track 0 (Drums) is not an audio track" in err
    assert fake.changes() == []


def test_missing_track_and_too_few_slots(fake: FakeLive, folder: Path) -> None:
    code, _, err = run(fake, "send", str(folder), "--track", "5")
    assert code == 1 and "there is no track 5" in err
    fake.tracks[1]["slots"] = [False] * 4
    code, _, err = run(fake, "send", str(folder), "--track", "1")
    assert code == 1 and "row 4 needs more scenes" in err
    assert fake.changes() == []


def test_a_missing_file_stops_before_connecting(fake: FakeLive, folder: Path) -> None:
    (folder / "laid-back-chorus.wav").unlink()
    code, _, err = run(fake, "send", str(folder), "--track", "1")
    assert code == 1 and "laid-back-chorus: no file" in err
    assert fake.commands == []


def test_a_failed_connection_stops(folder: Path) -> None:
    out, err = io.StringIO(), io.StringIO()
    with socketserver.TCPServer(("127.0.0.1", 0), socketserver.BaseRequestHandler) as closed:
        port = closed.server_address[1]
    code = live.main(["send", str(folder), "--track", "1", "--port", str(port)], out=out, err=err)
    assert code == 1 and "cannot reach Live" in err.getvalue()


def test_tempo_warning(fake: FakeLive, folder: Path) -> None:
    fake.tempo = 120.0
    code, out, _ = run(fake, "send", str(folder), "--track", "1", "--only", "home-verse")
    assert code == 0
    assert "warning: Live's tempo is 120 BPM; the set is 88 BPM" in out
    fake.tempo = 88.0
    assert "warning" not in run(fake, "send", str(folder), "--track", "1")[1]


def test_an_error_reply_stops_with_its_message(fake: FakeLive, folder: Path) -> None:
    fake.refuse["create_audio_clip"] = "Live 12.0.5 or newer is needed"
    code, _, err = run(fake, "send", str(folder), "--track", "1")
    assert code == 1
    assert "Live refused create_audio_clip: Live 12.0.5 or newer is needed" in err


def test_a_reply_split_over_several_chunks(fake: FakeLive, folder: Path) -> None:
    fake.chunk = 3
    assert run(fake, "check")[0] == 0
    assert run(fake, "send", str(folder), "--track", "1")[0] == 0
    assert len(fake.changes()) == 12


@pytest.mark.parametrize("host", ["192.168.1.20", "example.com", "0.0.0.0"])
def test_only_loopback_hosts(host: str, folder: Path) -> None:
    with pytest.raises(live.LiveError, match="not a loopback address"):
        live.send_clips(folder, 1, host=host)
    for good in ("127.0.0.1", "::1", "localhost"):
        live.check_host(good)


def test_the_set_file_is_valid_and_matches_the_rows(tmp_path: Path) -> None:
    out = io.StringIO()
    assert live.main(["set-file", "--data", str(tmp_path)], out=out) == 0
    found = read_set(tmp_path / "sets" / "rhythm2set.json")
    assert found.name == "rhythm2set" and found.levels == ("verse", "chorus")
    assert found.channel == 16
    assert [(v.name, v.move) for v in found.variants] == [
        ("home", None),
        ("laid-back", "half-time"),
        ("driving", "hats-16ths"),
    ]
    for clip_id, row in live.DEFAULT_ROWS.items():
        variant, _, level = clip_id.rpartition("-")
        assert found.starts[variant][level] == 36 + row


def test_set_file_does_not_overwrite_an_edited_copy(tmp_path: Path) -> None:
    target = tmp_path / "sets" / "rhythm2set.json"
    target.parent.mkdir()
    edited = json.loads((Path(live.__file__).parent / "rhythm2set.json").read_text())
    edited["roles"] = {"kick": [1], "snare": [3], "hat": [7]}
    parse_set(edited)
    target.write_text(json.dumps(edited))
    err = io.StringIO()
    assert live.main(["set-file", "--data", str(tmp_path)], err=err) == 1
    assert "add --force" in err.getvalue()
    assert live.main(["set-file", "--data", str(tmp_path), "--force"], out=io.StringIO()) == 0
    assert "roles" not in json.loads(target.read_text())


def test_send_with_set_tempo(fake: FakeLive, folder: Path) -> None:
    fake.tempo = 120.0
    code, out, _ = run(fake, "send", str(folder), "--track", "1", "--only", "home-verse")
    assert code == 0 and "--set-tempo sets it" in out
    assert "set_tempo" not in [c for c, _ in fake.commands]
    code, out, _ = run(
        fake, "send", str(folder), "--track", "1", "--only", "home-verse", "--set-tempo"
    )
    assert code == 0
    assert ("set_tempo", {"tempo": 88.0}) in fake.changes() and fake.tempo == 88.0
    assert "Live's tempo set to 88 BPM (was 120)" in out
    fake.commands.clear()
    run(fake, "send", str(folder), "--track", "1", "--only", "home-verse", "--set-tempo")
    assert "set_tempo" not in [c for c, _ in fake.commands]  # already the set's


def test_set_file_with_a_tempo(tmp_path: Path) -> None:
    target = tmp_path / "sets" / "rhythm2set.json"
    assert live.main(["set-file", "--data", str(tmp_path), "--tempo", "92.456"]) == 0
    assert read_set(target).tempo == 92.46
    # a copy that differs only in its tempo is ours: replaced without --force
    live.install_set_file(tmp_path, False, tempo=101)
    assert read_set(target).tempo == 101
    assert live.main(["set-file", "--data", str(tmp_path)], out=io.StringIO()) == 0
    assert read_set(target).tempo == 88


def test_the_driving_moves_are_the_toolkits_but_laid_backs_and_varied() -> None:
    assert set(live.DRIVING_MOVES) == set(MOVES) - {"half-time", "varied"}
    assert set(live.CAPTIONS) == set(MOVES) - {"varied"}
    assert live.CAPTIONS["hats-16ths"] == "play 16th hats"
    assert live.CAPTIONS["half-time"] == "play half-time"


@pytest.mark.parametrize("move", live.DRIVING_MOVES)
def test_every_driving_move_makes_a_valid_set_file(tmp_path: Path, move: str) -> None:
    out = io.StringIO()
    code = live.main(["set-file", "--data", str(tmp_path), "--driving-move", move], out=out)
    assert code == 0
    found = read_set(tmp_path / "sets" / "rhythm2set.json")
    assert [(v.name, v.move) for v in found.variants][1:] == [
        ("laid-back", "half-time"),
        ("driving", move),
    ]
    assert live.moves_in(tmp_path) == {"laid-back": "half-time", "driving": move}


@pytest.mark.parametrize("bad", ["half-time", "varied", "swing", ""])
def test_a_bad_driving_move_is_refused_before_anything_is_written(tmp_path: Path, bad: str) -> None:
    err = io.StringIO()
    code = live.main(["set-file", "--data", str(tmp_path), "--driving-move", bad], err=err)
    assert code == 1 and not (tmp_path / "sets").exists()
    lines = err.getvalue().splitlines()
    assert len(lines) == 1 and "cannot lead to DRIVING" in lines[0]
    assert ", ".join(live.DRIVING_MOVES) in lines[0]


def test_an_older_set_file_with_another_move_is_rewritten(tmp_path: Path) -> None:
    target = tmp_path / "sets" / "rhythm2set.json"
    target.parent.mkdir()
    older = live.set_file_text(96, "four-on-the-floor")
    assert "driving with four on the floor." in older
    target.write_text(older)
    assert live.main(["set-file", "--data", str(tmp_path)], out=io.StringIO()) == 0
    found = read_set(target)
    assert found.variants[2].move == "hats-16ths" and found.tempo == 88


# --- play and reset (#24) -----------------------------------------------------------------


def test_play_fires_the_home_verse_and_starts_the_transport(fake: FakeLive) -> None:
    fake.tracks[1]["slots"][0] = True
    with live.Live(port=fake.port) as link:
        assert live.play(link, "Clips").index == 1
    assert fake.changes() == [
        ("fire_clip", {"track_index": 1, "clip_index": 0}),
        ("start_playback", {}),
    ]
    assert fake.playing


def test_play_refuses_an_empty_home_slot(fake: FakeLive) -> None:
    with live.Live(port=fake.port) as link, pytest.raises(live.LiveError, match="not in Live"):
        live.play(link, 1)
    assert fake.changes() == []


def test_reset_puts_the_playhead_at_the_start(fake: FakeLive) -> None:
    fake.playing = True
    with live.Live(port=fake.port) as link:
        assert live.reset(link) == live.STOPPED_AT_START
    assert fake.changes() == [("stop_playback", {}), ("set_arrangement_time", {"time": 0.0})]
    assert (fake.playing, fake.time) == (False, 0.0)


def test_reset_stops_twice_when_the_playhead_command_is_unknown(fake: FakeLive) -> None:
    fake.playing = True
    fake.unknown.add("set_arrangement_time")
    with live.Live(port=fake.port) as link:
        assert live.reset(link) == live.STOPPED_TWICE
    assert fake.changes() == [
        ("stop_playback", {}),
        ("set_arrangement_time", {"time": 0.0}),
        ("stop_playback", {}),
    ]
    assert (fake.playing, fake.time) == (False, 0.0)
    assert "sent stop twice" in live.STOPPED_TWICE


def test_reset_stops_twice_on_any_refusal_of_the_playhead_command(fake: FakeLive) -> None:
    fake.playing = True
    fake.refuse["set_arrangement_time"] = "time out of range"
    said: list[str] = []
    with live.Live(port=fake.port) as link:
        assert live.reset(link, log=said.append) == live.STOPPED_TWICE
    assert [c for c, _ in fake.changes()] == [
        "stop_playback",
        "set_arrangement_time",
        "stop_playback",
    ]
    assert (fake.playing, fake.time) == (False, 0.0)
    assert said == ["Live refused set_arrangement_time: time out of range"]


class Silent:
    """Answers the stop, then does not answer the playhead command (#24)."""

    def __init__(self) -> None:
        self.sent: list[str] = []

    def request(self, command: str, params: dict[str, Any] | None = None) -> Any:
        self.sent.append(command)
        if command == live.SET_PLAYHEAD:
            raise live.LiveError(f"{command}: no answer from Live (timed out)")
        return {}


def test_reset_fails_when_live_does_not_answer_the_playhead_command() -> None:
    silent, said = Silent(), []
    with pytest.raises(live.LiveError, match="no answer from Live"):
        live.reset(silent, log=said.append)  # type: ignore[arg-type]
    assert silent.sent == ["stop_playback", "set_arrangement_time"] and said == []
