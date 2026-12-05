"""Cut a returned clip to the exact length of its bars, with the standard library only.

Stable Audio 3 answers with whole seconds whatever fraction is asked (#13), so a clip is
asked a little longer and cut here: the stored file has exactly the frames of its bars at
its tempo, in the returned file's own sample rate, channels and sample width, with a
short fade-out at the cut so the loop point does not click.
"""

import io
import math
import wave
from dataclasses import dataclass
from pathlib import Path

FADE_SECONDS = 0.005


class AudioError(Exception):
    """The audio cannot be cut to the needed length: unreadable, or too short."""


@dataclass(frozen=True)
class Cut:
    data: bytes
    frames: int
    sample_rate: int


def exact_frames(bars: int, bpm: float, sample_rate: int) -> int:
    """The frames of ``bars`` bars of 4/4 at ``bpm``."""
    return round(bars * 240 * sample_rate / bpm)


def request_seconds(seconds: float) -> int:
    """Whole seconds to ask for so that ``seconds`` can be cut from the answer."""
    return math.ceil(round(seconds, 6))


def _open(data: bytes) -> wave.Wave_read:
    try:
        return wave.open(io.BytesIO(data), "rb")
    except (wave.Error, EOFError) as problem:
        raise AudioError(f"the returned audio is not a PCM WAV file ({problem})") from None


def _fade_out(frames: bytes, channels: int, width: int, count: int) -> bytes:
    """Fade the last ``count`` frames linearly to silence; the last frame is silent."""
    size = channels * width
    total = len(frames) // size
    count = min(count, total)
    if count < 2:
        return frames
    out = bytearray(frames)
    start = total - count
    for index in range(count):
        gain = (count - 1 - index) / (count - 1)
        base = (start + index) * size
        for channel in range(channels):
            at = base + channel * width
            raw = bytes(out[at : at + width])
            if width == 1:  # 8-bit WAV is unsigned around 128
                value = round((raw[0] - 128) * gain) + 128
                out[at] = value
            else:
                value = round(int.from_bytes(raw, "little", signed=True) * gain)
                out[at : at + width] = value.to_bytes(width, "little", signed=True)
    return bytes(out)


def cut(data: bytes, bars: int, bpm: float) -> Cut:
    """``data`` cut to the exact frames of ``bars`` bars at ``bpm``, faded at the end."""
    with _open(data) as reader:
        channels = reader.getnchannels()
        width = reader.getsampwidth()
        rate = reader.getframerate()
        have = reader.getnframes()
        needed = exact_frames(bars, bpm, rate)
        if have < needed:
            raise AudioError(
                f"the returned audio has {have} frames ({have / rate:.3f} s); "
                f"{bars} bars at {bpm:g} BPM need {needed} ({needed / rate:.3f} s)"
            )
        frames = reader.readframes(needed)
    if len(frames) != needed * channels * width:
        raise AudioError("the returned audio ends before its header says it does")
    frames = _fade_out(frames, channels, width, max(2, round(rate * FADE_SECONDS)))
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as writer:
        writer.setnchannels(channels)
        writer.setsampwidth(width)
        writer.setframerate(rate)
        writer.writeframes(frames)
    return Cut(buffer.getvalue(), needed, rate)


def measure(path: Path) -> tuple[int, int]:
    """The frames and sample rate of a stored clip."""
    with _open(path.read_bytes()) as reader:
        return reader.getnframes(), reader.getframerate()
