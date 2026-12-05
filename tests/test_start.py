"""Tests for rhythm2set.start: its checks and what it starts, with fake processes.

No test starts the engine, the screen or Live.
"""

import io
import json
import socket
from pathlib import Path

import pytest
from mpc_iml.sets import read_set

from rhythm2set import live, start


class FakeChild:
    def __init__(self, argv: list[str], runs: int) -> None:
        self.argv = argv
        self.runs = runs
        self.stopped = False

    def poll(self) -> int | None:
        if self.stopped or self.runs <= 0:
            return 0
        self.runs -= 1
        return None

    def terminate(self) -> None:
        self.stopped = True

    def kill(self) -> None:
        self.stopped = True

    def wait(self, timeout: float | None = None) -> int:
        return 0


def free(kind: int) -> int:
    with socket.socket(socket.AF_INET, kind) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def test_taken_ports_are_named() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        udp.bind(("127.0.0.1", 0))
        port = udp.getsockname()[1]
        ports = [
            (port, socket.SOCK_DGRAM, "control"),
            (free(socket.SOCK_STREAM), socket.SOCK_STREAM, "page"),
        ]
        assert start.taken(ports) == [f"{port} (control)"]
    assert start.taken(ports) == []
    assert [p for p, _, _ in start.PORTS] == [6450, 6451, 6452]


def test_a_port_whose_listener_just_closed_is_free() -> None:
    """After the screen stops, its page's connections stay in TIME_WAIT (#21)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = server.getsockname()[1]
        with socket.create_connection(("127.0.0.1", port)) as client:
            conn, _ = server.accept()
            conn.close()
            assert client.recv(1) == b""
    ports = [(port, socket.SOCK_STREAM, "the screen's page")]
    assert start.taken(ports) == []
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as again:
        again.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        again.bind(("127.0.0.1", port))


def test_a_port_with_a_live_listener_is_in_use() -> None:
    for host in ("127.0.0.1", "0.0.0.0"):
        for reuse in (False, True):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
                if reuse:
                    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                server.bind((host, 0))
                server.listen()
                port = server.getsockname()[1]
                ports = [(port, socket.SOCK_STREAM, "page")]
                assert start.taken(ports) == [f"{port} (page)"], (host, reuse)


def test_a_taken_port_starts_nothing(tmp_path: Path) -> None:
    out = io.StringIO()
    spawned: list[list[str]] = []
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tcp:
        tcp.bind(("127.0.0.1", 0))
        tcp.listen()
        port = tcp.getsockname()[1]
        code = start.main(
            ["--data", str(tmp_path / "data")],
            environ={},
            spawn=lambda argv: spawned.append(argv) or FakeChild(argv, 0),
            ports=[(port, socket.SOCK_STREAM, "the screen's page")],
            out=out,
        )
    assert code == 2 and spawned == []
    assert f"in use: {port} (the screen's page)" in out.getvalue()
    assert not (tmp_path / "data").exists()


def test_starts_the_engine_and_the_screen_and_stops_both(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    current = tmp_path / "sets" / "current"
    current.mkdir(parents=True)
    record = {"format": "rhythm2set-set", "format_version": 1, "bpm": 91.5, "clips": {}}
    (current / "set.json").write_text(json.dumps(record))
    children: list[FakeChild] = []

    def spawn(argv: list[str]) -> FakeChild:
        children.append(FakeChild(argv, 2 if not children else 50))
        return children[-1]

    out = io.StringIO()
    code = start.main(
        [], environ={"RHYTHM2SET_LIVE_TRACK": "Clips"}, spawn=spawn, ports=[], out=out, tick=0
    )
    assert code == 0
    engine, screen = (child.argv for child in children)
    assert engine[1:] == [
        "-m",
        "mpc_iml.engine",
        "mpc-iml-data",
        "--preset",
        "play-set",
        "--clock",
        "--takes",
        str(Path("mpc-iml-data") / "takes"),
    ]
    assert screen[1:] == [
        "-m",
        "rhythm2set.screen",
        "--sets",
        str(tmp_path.resolve() / "sets"),
        "--data",
        "mpc-iml-data",
        "--engine-set",
        "rhythm2set",
        "--driving-move",
        "hats-16ths",
        "--play-pad",
        "15",
        "--reset-pad",
        "16",
        "--live-track",
        "Clips",
    ]
    assert all(child.stopped or child.runs <= 0 for child in children)
    assert children[1].stopped  # the engine stopped, so the screen was stopped
    assert read_set(tmp_path / "mpc-iml-data" / "sets" / "rhythm2set.json").tempo == 91.5
    assert "one of them stopped" in out.getvalue()


def test_options_and_no_track(tmp_path: Path) -> None:
    children: list[FakeChild] = []

    def spawn(argv: list[str]) -> FakeChild:
        children.append(FakeChild(argv, 0))
        return children[-1]

    out = io.StringIO()
    args = ["--data", str(tmp_path / "d"), "--sets", str(tmp_path / "s"), "--no-browser"]
    args += ["--takes", str(tmp_path / "t")]
    assert start.main(args, environ={}, spawn=spawn, ports=[], out=out, tick=0) == 0
    engine, screen = (child.argv for child in children)
    assert engine[-1] == str(tmp_path / "t")
    assert "--live-track" not in screen and screen[-1] == "--no-browser"
    assert Path(screen[screen.index("--sets") + 1]).is_absolute()
    assert "add --live-track or set RHYTHM2SET_LIVE_TRACK" in out.getvalue()
    found = read_set(tmp_path / "d" / "sets" / "rhythm2set.json")
    assert found.tempo == 88 and found.variants[2].move == "hats-16ths"


@pytest.mark.parametrize(
    ("argv", "environ"),
    [
        (["--driving-move", "double-time"], {}),
        ([], {"RHYTHM2SET_DRIVING_MOVE": "double-time"}),
        (["--driving-move", "double-time"], {"RHYTHM2SET_DRIVING_MOVE": "heavier"}),
    ],
)
def test_the_driving_move_can_be_chosen(
    tmp_path: Path, argv: list[str], environ: dict[str, str]
) -> None:
    children: list[FakeChild] = []

    def spawn(command: list[str]) -> FakeChild:
        children.append(FakeChild(command, 0))
        return children[-1]

    args = ["--data", str(tmp_path / "d"), "--sets", str(tmp_path / "s"), *argv]
    assert start.main(args, environ=environ, spawn=spawn, ports=[], out=io.StringIO()) == 0
    found = read_set(tmp_path / "d" / "sets" / "rhythm2set.json")
    assert found.variants[2].move == "double-time"
    screen = children[1].argv
    assert screen[screen.index("--driving-move") + 1] == "double-time"


def test_an_older_set_file_is_rewritten_with_the_new_move(tmp_path: Path) -> None:
    target = tmp_path / "d" / "sets" / "rhythm2set.json"
    target.parent.mkdir(parents=True)
    target.write_text(live.set_file_text(88, "four-on-the-floor"))
    args = ["--data", str(tmp_path / "d"), "--sets", str(tmp_path / "s")]
    spawn = lambda argv: FakeChild(argv, 0)  # noqa: E731
    assert start.main(args, environ={}, spawn=spawn, ports=[], out=io.StringIO()) == 0
    assert read_set(target).variants[2].move == "hats-16ths"


@pytest.mark.parametrize(
    ("argv", "environ"),
    [(["--driving-move", "half-time"], {}), ([], {"RHYTHM2SET_DRIVING_MOVE": "swing"})],
)
def test_a_bad_driving_move_starts_and_writes_nothing(
    tmp_path: Path, argv: list[str], environ: dict[str, str]
) -> None:
    spawned: list[list[str]] = []
    out = io.StringIO()
    args = ["--data", str(tmp_path / "d"), *argv]
    code = start.main(
        args,
        environ=environ,
        spawn=lambda command: spawned.append(command) or FakeChild(command, 0),
        ports=[],
        out=out,
    )
    assert code == 2 and spawned == [] and not (tmp_path / "d").exists()
    lines = out.getvalue().splitlines()
    assert len(lines) == 1 and "cannot lead to DRIVING" in lines[0]
    assert "four-on-the-floor" in lines[0]


def test_a_missing_live_set_starts_nothing(tmp_path: Path) -> None:
    out = io.StringIO()
    environ = {"RHYTHM2SET_LIVE_SET": str(tmp_path / "missing.als")}
    code = start.main([], environ=environ, spawn=lambda argv: FakeChild(argv, 0), ports=[], out=out)
    assert code == 2 and "no Live set at" in out.getvalue()


def test_defaults_hold_no_personal_paths() -> None:
    args = start.parser({}).parse_args([])
    assert (args.sets, args.data, args.takes) == (Path("sets"), Path("mpc-iml-data"), None)
    assert args.live_track is None and args.live_set is None


def test_the_pads_are_passed_on_and_checked(tmp_path: Path) -> None:
    children: list[FakeChild] = []

    def spawn(command: list[str]) -> FakeChild:
        children.append(FakeChild(command, 0))
        return children[-1]

    args = ["--data", str(tmp_path / "d"), "--sets", str(tmp_path / "s")]
    args += ["--play-pad", "16", "--reset-pad", "0"]
    assert start.main(args, environ={}, spawn=spawn, ports=[], out=io.StringIO()) == 0
    screen = children[1].argv
    assert screen[screen.index("--play-pad") + 1] == "16"
    assert screen[screen.index("--reset-pad") + 1] == "0"
    for bad in (["--play-pad", "3"], ["--reset-pad", "x"], ["--play-pad", "16"]):
        with pytest.raises(SystemExit):
            start.main(bad, environ={}, spawn=spawn, ports=[], out=io.StringIO())
    assert len(children) == 2
