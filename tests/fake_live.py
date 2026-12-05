"""A fake ableton-mcp Remote Script on a free local port (#5, #14); no test needs Live."""

import json
import os
import socketserver
from typing import Any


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
        elif command == "set_tempo":
            self.tempo = float(params["tempo"])
        elif command == "create_audio_clip" and not os.path.isabs(params["path"]):
            # the Remote Script's own message (#18)
            message = f"Audio file path must be absolute (got: {params['path']})"
            return {"status": "error", "message": message}
        elif command in ("create_audio_clip", "delete_clip"):
            slots = self.tracks[params["track_index"]]["slots"]
            slots[params["clip_index"]] = command == "create_audio_clip"
        return {"status": "success", "result": result}

    def changes(self) -> list[tuple[str, dict[str, Any]]]:
        return [(c, p) for c, p in self.commands if not c.startswith("get_")]
