"""Tests for rhythm2set.live against a fake local Remote Script server.

No test needs Live.
"""

import io
import json
import socketserver
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from mpc_iml.sets import parse_set, read_set

from rhythm2set import live
from rhythm2set.generate import CLIP_IDS


class FakeLive:
    """Answers the ableton-mcp commands from a small model of a Live set."""

    def __init__(self) -> None:
        self.tempo = 88.0
        self.tracks: list[dict[str, Any]] = [
            {"name": "Drums", "is_audio_track": False, "slots": [False] * 8},
            {"name": "Clips", "is_audio_track": True, "slots": [False] * 8},
        ]
        self.commands: list[tuple[str, dict[str, Any]]] = []
        self.refuse: dict[str, str] = {}
        self.chunk = 0
        """When above 0, each reply is sent in chunks of this many bytes."""
        fake = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                buffer = b""
                while True:
                    data = self.request.recv(4096)
                    if not data:
                        return
                    buffer += data
                    try:
                        message = json.loads(buffer.decode("utf-8"))
                    except ValueError:
                        continue
                    buffer = b""
                    reply = json.dumps(fake.answer(message["type"], message["params"])).encode()
                    step = fake.chunk or len(reply)
                    for start in range(0, len(reply), step):
                        self.request.sendall(reply[start : start + step])

        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]

    def answer(self, command: str, params: dict[str, Any]) -> dict[str, Any]:
        self.commands.append((command, params))
        if command in self.refuse:
            return {"status": "error", "message": self.refuse[command]}
        result: Any = {}
        if command == "get_session_info":
            result = {"tempo": self.tempo, "track_count": len(self.tracks)}
        elif command == "get_track_info":
            track = self.tracks[params["track_index"]]
            slots = [{"index": i, "has_clip": has} for i, has in enumerate(track["slots"])]
            result = {
                "name": track["name"],
                "is_audio_track": track["is_audio_track"],
                "clip_slots": slots,
            }
        elif command in ("create_audio_clip", "delete_clip"):
            slots = self.tracks[params["track_index"]]["slots"]
            slots[params["clip_index"]] = command == "create_audio_clip"
        return {"status": "success", "result": result}

    def changes(self) -> list[tuple[str, dict[str, Any]]]:
        return [(c, p) for c, p in self.commands if not c.startswith("get_")]


@pytest.fixture
def fake() -> Iterator[FakeLive]:
    server = FakeLive()
    thread = threading.Thread(target=server.server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.server.shutdown()
    server.server.server_close()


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
        ("driving", "four-on-the-floor"),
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
