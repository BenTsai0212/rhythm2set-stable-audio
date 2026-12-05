"""Retries of the Stability AI client (#11), with a scripted transport; nothing is sent."""

import json
from collections.abc import Mapping

import pytest

from rhythm2set.stability import ApiError, Client, ConnectionFailed

KEY = "sk-test-SECRET-4f9a"
ACCEPTED = (202, json.dumps({"id": "gen-1"}).encode())
AUDIO = (200, b"RIFFaudio")


class Script:
    """Answers each request with the next answer; an exception is raised instead."""

    def __init__(self, *answers: tuple[int, bytes] | Exception) -> None:
        self.answers = list(answers)
        self.sent: list[str] = []

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        self.sent.append(method)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def client(script: Script) -> tuple[Client, list[float], list[str]]:
    waits: list[float] = []
    lines: list[str] = []
    made = Client(
        key=KEY,
        base="http://api.test",
        transport=script,
        poll_seconds=0,
        sleep=waits.append,
        on_retry=lines.append,
    )
    return made, waits, lines


def test_a_503_while_polling_then_success() -> None:
    script = Script(ACCEPTED, (503, b"busy"), AUDIO)
    made, waits, lines = client(script)
    assert made.text_to_audio("x", 10, 1) == AUDIO[1]
    assert script.sent == ["POST", "GET", "GET"]
    assert waits == [2]
    assert lines == ["retrying: result answered status 503; try 2 of 4 in 2 s"]


def test_a_500_on_submit_then_success() -> None:
    script = Script((500, b"oops"), ACCEPTED, AUDIO)
    made, waits, lines = client(script)
    assert made.text_to_audio("x", 10, 1) == AUDIO[1]
    assert script.sent == ["POST", "POST", "GET"]
    assert waits == [2] and "text-to-audio answered status 500" in lines[0]


def test_a_429_waits_longer() -> None:
    script = Script((429, b"slow down"), (429, b"slow down"), ACCEPTED, AUDIO)
    made, waits, _ = client(script)
    assert made.text_to_audio("x", 10, 1) == AUDIO[1]
    assert waits == [10, 20]


def test_a_failed_connection_is_tried_again() -> None:
    script = Script(ACCEPTED, ConnectionFailed("could not reach the API: timed out"), AUDIO)
    made, waits, lines = client(script)
    assert made.text_to_audio("x", 10, 1) == AUDIO[1]
    assert waits == [2] and "timed out" in lines[0]


def test_gives_up_after_the_set_number_of_tries() -> None:
    script = Script(ACCEPTED, *[(502, b"bad gateway")] * 4)
    made, waits, lines = client(script)
    with pytest.raises(ApiError) as failed:
        made.text_to_audio("x", 10, 1)
    message = str(failed.value)
    assert message == "result failed with status 502: bad gateway (after 4 tries)"
    assert script.sent == ["POST"] + ["GET"] * 4
    assert waits == [2, 4, 8] and len(lines) == 3


def test_an_accepted_submit_is_not_sent_again() -> None:
    script = Script(ACCEPTED, (202, b"{}"), (503, b""), (503, b""), AUDIO)
    made, _, _ = client(script)
    assert made.text_to_audio("x", 10, 1) == AUDIO[1]
    assert script.sent.count("POST") == 1


@pytest.mark.parametrize("status", [400, 403, 422])
def test_answers_about_the_request_are_not_retried(status: int) -> None:
    script = Script((status, b"bad request"))
    made, waits, lines = client(script)
    with pytest.raises(ApiError, match=f"status {status}"):
        made.text_to_audio("x", 10, 1)
    assert (script.sent, waits, lines) == (["POST"], [], [])


def test_the_key_stays_out_of_the_final_error() -> None:
    script = Script(*[(500, f"echo Bearer {KEY}".encode())] * 4)
    made, _, lines = client(script)
    with pytest.raises(ApiError) as failed:
        made.text_to_audio("x", 10, 1)
    assert KEY not in str(failed.value) and "***" in str(failed.value)
    assert all(KEY not in line for line in lines)
