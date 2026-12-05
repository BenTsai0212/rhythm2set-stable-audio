"""Tests for rhythm2set.audio: cutting a returned clip to the exact length of its bars."""

import io
import wave

import pytest
from fake_api import wav

from rhythm2set import audio


def test_request_seconds_rounds_up_to_whole_seconds() -> None:
    assert audio.request_seconds(21.333333) == 22
    assert audio.request_seconds(20.0) == 20
    assert audio.request_seconds(8 * 240 / 96) == 20


@pytest.mark.parametrize("width", [1, 2, 3, 4])
def test_cut_keeps_the_format_and_fades_to_silence(width: int) -> None:
    cut = audio.cut(wav(22.0, 8000, 2, width, 50), 8, 90)
    assert (cut.frames, cut.sample_rate) == (170667, 8000)
    with wave.open(io.BytesIO(cut.data), "rb") as reader:
        assert (reader.getnchannels(), reader.getsampwidth()) == (2, width)
        assert reader.getnframes() == 170667
        data = reader.readframes(170667)
    frame = 2 * width
    silent = (b"\x80" if width == 1 else b"\x00") * frame
    assert data[-frame:] == silent
    assert data[:frame] == wav(1 / 8000, 8000, 2, width, 50)[-frame:]


def test_cut_refuses_short_audio() -> None:
    with pytest.raises(audio.AudioError, match="168000 frames"):
        audio.cut(wav(21.0, 8000, 1, 2, 50), 8, 90)
