"""A small Stability AI client for Stable Audio 3, using only the standard library.

Both endpoints take ``multipart/form-data`` and answer ``202`` with an id; the result is
polled until it answers ``200`` with the audio.
"""

import json
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

API_BASE = "https://api.stability.ai"
KEY_VARIABLE = "STABILITY_API_KEY"
MODEL = "stable-audio-3"

# (method, url, headers, body) -> (status, body)
Transport = Callable[[str, str, Mapping[str, str], bytes | None], tuple[int, bytes]]


class ApiError(Exception):
    """The API answered with an error, or did not finish in time."""


def urllib_transport(
    method: str, url: str, headers: Mapping[str, str], body: bytes | None
) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=body, headers=dict(headers), method=method)
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return int(response.status), bytes(response.read())
    except urllib.error.HTTPError as error:
        return int(error.code), bytes(error.read())
    except urllib.error.URLError as error:
        raise ApiError(f"could not reach the API: {error.reason}") from None


def multipart(
    fields: Mapping[str, str], files: Mapping[str, tuple[str, bytes]]
) -> tuple[str, bytes]:
    """Encode form fields and files; returns the content type and the body."""
    boundary = uuid.uuid4().hex
    parts: list[bytes] = []
    for name, value in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode()
            + value.encode()
            + b"\r\n"
        )
    for name, (filename, data) in files.items():
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
                "Content-Type: audio/wav\r\n\r\n"
            ).encode()
            + data
            + b"\r\n"
        )
    parts.append(f"--{boundary}--\r\n".encode())
    return f"multipart/form-data; boundary={boundary}", b"".join(parts)


@dataclass
class Client:
    key: str
    base: str = API_BASE
    transport: Transport = urllib_transport
    poll_seconds: float = 2.0
    max_polls: int = 450
    sleep: Callable[[float], None] = field(default=time.sleep)

    def _headers(self) -> dict[str, str]:
        return {"authorization": f"Bearer {self.key}", "accept": "audio/*"}

    def _clean(self, text: str) -> str:
        """Keep the key out of any message built from a response."""
        return text.replace(self.key, "***") if self.key else text

    def _fail(self, what: str, status: int, body: bytes) -> ApiError:
        detail = self._clean(body[:500].decode("utf-8", "replace")).strip()
        return ApiError(f"{what} failed with status {status}: {detail}")

    def text_to_audio(self, prompt: str, duration: float, seed: int) -> bytes:
        return self._generate("text-to-audio", prompt, duration, seed, {}, {})

    def audio_to_audio(
        self, prompt: str, duration: float, seed: int, source: Path, strength: float
    ) -> bytes:
        files = {"audio": (source.name, source.read_bytes())}
        return self._generate(
            "audio-to-audio", prompt, duration, seed, {"strength": f"{strength:g}"}, files
        )

    def _generate(
        self,
        kind: str,
        prompt: str,
        duration: float,
        seed: int,
        extra: Mapping[str, str],
        files: Mapping[str, tuple[str, bytes]],
    ) -> bytes:
        fields = {
            "prompt": prompt,
            "model": MODEL,
            "duration": f"{duration:.3f}",
            "seed": str(seed),
            "output_format": "wav",
            **extra,
        }
        content_type, body = multipart(fields, files)
        headers = {**self._headers(), "content-type": content_type}
        url = f"{self.base}/v2beta/audio/stable-audio/{kind}"
        status, answer = self.transport("POST", url, headers, body)
        if status != 202:
            raise self._fail(kind, status, answer)
        try:
            generation = json.loads(answer)["id"]
        except (ValueError, KeyError, TypeError):
            raise self._fail(kind, status, answer) from None
        return self._poll(str(generation))

    def _poll(self, generation: str) -> bytes:
        url = f"{self.base}/v2beta/audio/results/{generation}"
        for _ in range(self.max_polls):
            status, answer = self.transport("GET", url, self._headers(), None)
            if status == 200:
                return answer
            if status != 202:
                raise self._fail("result", status, answer)
            self.sleep(self.poll_seconds)
        raise ApiError(f"result not ready after {self.max_polls} polls")
