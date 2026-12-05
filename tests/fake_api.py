"""A fake local Stability AI server shared by the tests; no test calls the real API."""

import io
import json
import threading
import wave
import zlib
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

KEY = "sk-test-SECRET-4f9a"


def wav(seconds: float, rate: int, channels: int, width: int, level: int) -> bytes:
    """A PCM WAV of ``seconds`` whose every sample is ``level`` (offset by 128 at 8 bits)."""
    sample = (level + 128 if width == 1 else level).to_bytes(width, "little", signed=width > 1)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as writer:
        writer.setnchannels(channels)
        writer.setsampwidth(width)
        writer.setframerate(rate)
        writer.writeframes(sample * channels * round(seconds * rate))
    return buffer.getvalue()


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
        self.fail_after: int | None = None
        """With ``result_status``: results fail only once this many clips were made."""
        self.busy_polls = 0
        """This many polls answer ``503`` before the usual answers."""
        self.made = 0
        self.seconds: float | None = None
        """The length of the returned audio; by default the ``duration`` asked."""
        self.rate, self.channels, self.width = 8000, 1, 2
        self.body: bytes | None = None
        """When set, returned instead of a WAV."""
        self.hold: threading.Semaphore | None = None
        """When set, every submit waits for one release before it is answered."""
        self._polls: dict[str, int] = {}
        self._prompts: dict[str, str] = {}
        self._durations: dict[str, float] = {}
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
                if api.hold is not None:
                    api.hold.acquire(timeout=10)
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
                api._durations[generation] = float(fields["duration"])
                self._answer(202, json.dumps({"id": generation}).encode())

            def do_GET(self) -> None:
                api.sent.append(
                    Sent("GET", self.path, {k.lower(): v for k, v in self.headers.items()})
                )
                generation = self.path.rsplit("/", 1)[1]
                if api.busy_polls > 0:
                    api.busy_polls -= 1
                    self._answer(503, b'{"errors": ["busy"]}')
                    return
                api._polls[generation] = api._polls.get(generation, 0) + 1
                failing = api.result_status != 200 and (
                    api.fail_after is None or api.made >= api.fail_after
                )
                if api._polls[generation] == 1:
                    self._answer(202, b'{"status": "in-progress"}')
                elif failing:
                    detail = self.headers["authorization"] if api.echo_key_in_error else "boom"
                    self._answer(api.result_status, f'{{"errors": ["{detail}"]}}'.encode())
                else:
                    api.made += 1
                    self._answer(200, api.audio(generation))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def audio(self, generation: str) -> bytes:
        """The answer for one generation: its level depends on the prompt, so clips made
        from different prompts differ."""
        if self.body is not None:
            return self.body
        level = zlib.crc32(self._prompts[generation].encode()) % 100 + 20
        seconds = self._durations[generation] if self.seconds is None else self.seconds
        return wav(seconds, self.rate, self.channels, self.width, level)

    def posts(self) -> list[Sent]:
        return [request for request in self.sent if request.method == "POST"]
