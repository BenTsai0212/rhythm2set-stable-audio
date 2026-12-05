"""Generate the six clips of a set with Stable Audio 3 and keep a record on disk.

    uv run python -m rhythm2set.generate "<description>" --out <folder> [--plan]

Real generation needs ``STABILITY_API_KEY`` and costs credits; it is run by a person with
their own key. ``--plan`` prints what would be sent and calls nothing.
"""

import argparse
import dataclasses
import json
import os
import random
import shlex
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

from rhythm2set import audio, words
from rhythm2set.stability import API_BASE, KEY_VARIABLE, ApiError, Client

FORMAT = "rhythm2set-set"
FORMAT_VERSION = 1
MIN_SOURCE_SECONDS = 6.0
MAX_SOURCE_SECONDS = 380.0
MAX_SEED = 4294967294


@dataclass(frozen=True)
class ClipSpec:
    id: str
    column: str
    part: str
    source: str | None
    strength: float | None


# Dependency order: every clip comes after its source. Chorus clips default to 0.85,
# column verses to 0.9 (#9).
CLIPS: tuple[ClipSpec, ...] = (
    ClipSpec("home-verse", "home", "verse", None, None),
    ClipSpec("home-chorus", "home", "chorus", "home-verse", 0.85),
    ClipSpec("laid-back-verse", "laid-back", "verse", "home-verse", 0.9),
    ClipSpec("laid-back-chorus", "laid-back", "chorus", "laid-back-verse", 0.85),
    ClipSpec("driving-verse", "driving", "verse", "home-verse", 0.9),
    ClipSpec("driving-chorus", "driving", "chorus", "driving-verse", 0.85),
)
CLIP_IDS = tuple(clip.id for clip in CLIPS)


class SetupError(Exception):
    """The settings or the folder do not allow the run; nothing was sent."""


class BadAudio(ApiError):
    """The API answered with audio that cannot be cut to the clip's length (#13)."""


@dataclass(frozen=True)
class PlannedClip:
    id: str
    prompt: str
    source: str | None
    strength: float | None
    duration: float
    words: str = ""

    @property
    def requested(self) -> int:
        """Whole seconds asked of the API; the answer is cut to ``duration`` (#13)."""
        return audio.request_seconds(self.duration)


def duration_seconds(bars: int, bpm: float) -> float:
    """Length of ``bars`` bars of 4/4 at ``bpm``."""
    return bars * 4 * 60 / bpm


def prompt_for(clip: ClipSpec, description: str, bpm: float, extra: str = "") -> str:
    """The prompt for one clip: lead, part words, description, column words, extra, tempo."""
    parts = [
        words.LEAD,
        words.PART_WORDS[clip.part],
        description.strip(),
        words.COLUMN_WORDS[clip.column],
        extra.strip(),
        words.ENDING.format(bpm=f"{bpm:g}"),
    ]
    return ", ".join(part for part in parts if part)


def plan(
    description: str,
    bpm: float,
    bars: int,
    only: Sequence[str] = (),
    extra_words: dict[str, str] | None = None,
    strengths: dict[str, float] | None = None,
) -> list[PlannedClip]:
    if bpm <= 0 or bars <= 0:
        raise SetupError("--bpm and --bars must be greater than 0")
    duration = duration_seconds(bars, bpm)
    requested = audio.request_seconds(duration)
    if not MIN_SOURCE_SECONDS <= requested <= MAX_SOURCE_SECONDS:
        raise SetupError(
            f"{bars} bars at {bpm:g} BPM last {duration:.3f} s, asked as {requested} s; "
            "audio-to-audio needs "
            f"{MIN_SOURCE_SECONDS:g} to {MAX_SOURCE_SECONDS:g} s. Change --bars or --bpm."
        )
    extra_words = extra_words or {}
    strengths = strengths or {}
    for clip_id, value in strengths.items():
        spec = next(clip for clip in CLIPS if clip.id == clip_id)
        if spec.source is None:
            raise SetupError(f"{clip_id} is made from text and has no strength")
        if not 0 <= value <= 1:
            raise SetupError(f"strength for {clip_id} must be between 0 and 1")
    chosen = set(only) if only else set(CLIP_IDS)
    return [
        PlannedClip(
            id=clip.id,
            prompt=prompt_for(clip, description, bpm, extra_words.get(clip.id, "")),
            source=clip.source,
            strength=strengths.get(clip.id, clip.strength),
            duration=duration,
            words=extra_words.get(clip.id, "").strip(),
        )
        for clip in CLIPS
        if clip.id in chosen
    ]


def print_plan(clips: Sequence[PlannedClip], out: TextIO) -> None:
    for clip in clips:
        how = "text-to-audio" if clip.source is None else "audio-to-audio"
        print(f"{clip.id} ({how})", file=out)
        print(f"  prompt:   {clip.prompt}", file=out)
        print(f"  source:   {clip.source or 'none'}", file=out)
        strength = "none" if clip.strength is None else f"{clip.strength:g}"
        print(f"  strength: {strength}", file=out)
        print(f"  duration: {clip.duration:.3f} s", file=out)
        print(f"  asked:    {clip.requested} s, cut to the duration", file=out)


def check_lengths(folder: Path, record: dict[str, Any]) -> list[str]:
    """One line for each stored clip whose length is not the exact length of its bars,
    such as clips made before they were cut (#13). Nothing is changed."""
    bpm, bars = record.get("bpm"), record.get("bars")
    if not isinstance(bpm, int | float) or not isinstance(bars, int) or bpm <= 0:
        return []
    lines: list[str] = []
    for clip_id in record["clips"]:
        path = folder / f"{clip_id}.wav"
        if not path.exists():
            continue
        try:
            frames, rate = audio.measure(path)
        except audio.AudioError as problem:
            lines.append(f"{clip_id}: cannot be measured: {problem}")
            continue
        needed = audio.exact_frames(bars, bpm, rate)
        if frames != needed:
            lines.append(
                f"{clip_id}: {frames} frames ({frames / rate:.3f} s); {bars} bars at "
                f"{bpm:g} BPM are {needed} frames ({needed / rate:.3f} s); make it again"
            )
    return lines


# --- the record on disk ---------------------------------------------------------------


def load_record(folder: Path) -> dict[str, Any]:
    path = folder / "set.json"
    if not path.exists():
        return {"format": FORMAT, "format_version": FORMAT_VERSION, "clips": {}}
    record: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    if record.get("format") != FORMAT or record.get("format_version") != FORMAT_VERSION:
        raise SetupError(f"{path} is not a {FORMAT} file of version {FORMAT_VERSION}")
    return record


def mark_stale(record: dict[str, Any]) -> None:
    """A clip is out of date when its source has a newer version than the one it was made from."""
    clips: dict[str, Any] = record["clips"]
    for entry in clips.values():
        source = entry.get("source")
        if source is None:
            entry["stale"] = False
            continue
        current = clips.get(source, {}).get("version")
        entry["stale"] = current != entry.get("source_version")


def save_record(folder: Path, record: dict[str, Any]) -> None:
    mark_stale(record)
    ordered = {key: record["clips"][key] for key in CLIP_IDS if key in record["clips"]}
    record["clips"] = ordered
    path = folder / "set.json"
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def check_sources(folder: Path, record: dict[str, Any], clips: Sequence[PlannedClip]) -> None:
    made_in_run = {clip.id for clip in clips}
    for clip in clips:
        if clip.source is None or clip.source in made_in_run:
            continue
        if clip.source not in record["clips"] or not (folder / f"{clip.source}.wav").exists():
            raise SetupError(
                f"{clip.id} is made from {clip.source}, which is not in {folder}; "
                f"make it first or add it to --only"
            )


def check_timing(
    record: dict[str, Any], bpm: float, bars: int, clips: Sequence[PlannedClip]
) -> None:
    kept = [key for key in record["clips"] if key not in {clip.id for clip in clips}]
    if kept and (record.get("bpm") != bpm or record.get("bars") != bars):
        raise SetupError(
            f"set.json was made at {record.get('bpm')} BPM, {record.get('bars')} bars; "
            "use the same --bpm and --bars, or a new folder"
        )


def newest_version(entry: dict[str, Any]) -> int:
    """The highest version of a clip made so far, current or earlier."""
    versions = [int(entry["version"]), *(int(e["version"]) for e in entry.get("earlier", []))]
    return max(versions)


def _keep_current(folder: Path, clip_id: str, entry: dict[str, Any]) -> list[dict[str, Any]]:
    """Move the current file of a clip aside as ``<clip>.v<n>.wav``; the earlier list
    with it added, in version order."""
    current = folder / f"{clip_id}.wav"
    kept_name = f"{clip_id}.v{entry['version']}.wav"
    if current.exists():
        current.replace(folder / kept_name)
    summary = {key: value for key, value in entry.items() if key not in {"earlier", "stale"}}
    summary["file"] = kept_name
    earlier = [*entry.get("earlier", []), summary]
    return sorted(earlier, key=lambda e: int(e["version"]))


def store_clip(
    folder: Path, record: dict[str, Any], clip: PlannedClip, seed: int, cut: audio.Cut
) -> int:
    clips: dict[str, Any] = record["clips"]
    previous = clips.get(clip.id)
    earlier: list[dict[str, Any]] = []
    version = 1
    current = folder / f"{clip.id}.wav"
    if previous is not None:
        version = newest_version(previous) + 1
        earlier = _keep_current(folder, clip.id, previous)
    temporary = folder / f"{clip.id}.wav.tmp"
    temporary.write_bytes(cut.data)
    temporary.replace(current)
    source_version = None if clip.source is None else clips[clip.source]["version"]
    clips[clip.id] = {
        "version": version,
        "file": current.name,
        "prompt": clip.prompt,
        "seed": seed,
        "strength": clip.strength,
        "words": clip.words,
        "source": clip.source,
        "source_version": source_version,
        "duration": clip.duration,
        "frames": cut.frames,
        "sample_rate": cut.sample_rate,
        "made_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "stale": False,
        "earlier": earlier,
    }
    return version


def previous(folder: Path, clip_id: str) -> int:
    """Make the version just below the current one of ``clip_id`` current again.

    Its file becomes ``<clip>.wav`` and the current one is kept as ``<clip>.v<n>.wav``;
    every version keeps its number. The clips made from it are marked out of date when
    they were made from another version. Returns the version now current.
    """
    if clip_id not in CLIP_IDS:
        raise SetupError(f"unknown clip {clip_id!r}; clips: {', '.join(CLIP_IDS)}")
    record = load_record(folder)
    entry = record["clips"].get(clip_id)
    if entry is None:
        raise SetupError(f"{clip_id} has not been made in {folder}")
    below = [e for e in entry.get("earlier", []) if int(e["version"]) < int(entry["version"])]
    if not below:
        raise SetupError(f"{clip_id} is at version {entry['version']}; there is no earlier one")
    back = max(below, key=lambda e: int(e["version"]))
    back_file = folder / str(back["file"])
    if not back_file.exists():
        raise SetupError(f"{back_file.name} is missing from {folder}")
    earlier = [e for e in _keep_current(folder, clip_id, entry) if e is not back]
    back_file.replace(folder / f"{clip_id}.wav")
    restored = {**back, "file": f"{clip_id}.wav", "stale": False, "earlier": earlier}
    record["clips"][clip_id] = restored
    save_record(folder, record)
    return int(back["version"])


def run(
    description: str,
    folder: Path,
    bpm: float,
    bars: int,
    clips: Sequence[PlannedClip],
    client: Client,
    out: TextIO,
    choose_seed: Callable[[], int],
    progress: Callable[[str, int | None], None] | None = None,
) -> None:
    """Make ``clips`` in order. ``progress`` is told ``(clip, None)`` before a clip is
    sent and ``(clip, version)`` once it is written."""
    folder.mkdir(parents=True, exist_ok=True)
    record = load_record(folder)
    record.update(description=description, bpm=bpm, bars=bars)
    for clip in clips:
        seed = choose_seed()
        if progress is not None:
            progress(clip.id, None)
        print(f"{clip.id}: generating (seed {seed})", file=out, flush=True)
        if clip.source is None:
            answer = client.text_to_audio(clip.prompt, clip.requested, seed)
        else:
            assert clip.strength is not None
            source = folder / f"{clip.source}.wav"
            answer = client.audio_to_audio(clip.prompt, clip.requested, seed, source, clip.strength)
        try:
            cut = audio.cut(answer, bars, bpm)
        except audio.AudioError as problem:
            raise BadAudio(f"{clip.id}: {problem}; nothing was stored") from None
        version = store_clip(folder, record, clip, seed, cut)
        save_record(folder, record)
        print(f"{clip.id}: version {version} written to {clip.id}.wav", file=out, flush=True)
        if progress is not None:
            progress(clip.id, version)
    stale = [key for key, entry in record["clips"].items() if entry.get("stale")]
    if stale:
        print(f"out of date (made from an older source): {', '.join(stale)}", file=out)


# --- command line ---------------------------------------------------------------------


def _pairs(values: Sequence[str], option: str) -> dict[str, str]:
    pairs: dict[str, str] = {}
    for value in values:
        clip_id, sep, text = value.partition("=")
        if not sep:
            raise SetupError(f"{option} takes <clip id>=<value>, got {value!r}")
        if clip_id not in CLIP_IDS:
            raise SetupError(f"{option}: unknown clip {clip_id!r}; clips: {', '.join(CLIP_IDS)}")
        pairs[clip_id] = text
    return pairs


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m rhythm2set.generate",
        description="Generate the six clips of a set with Stable Audio 3.",
        epilog=f"Real generation reads the key from {KEY_VARIABLE} and costs credits.",
    )
    p.add_argument("description", help="a short description of the music")
    p.add_argument("--out", required=True, type=Path, help="the set folder")
    p.add_argument("--bpm", type=float, default=88)
    p.add_argument("--bars", type=int, default=8)
    p.add_argument("--only", nargs="+", choices=CLIP_IDS, default=[], metavar="CLIP")
    p.add_argument("--words", action="append", default=[], metavar="CLIP=TEXT")
    p.add_argument("--strength", action="append", default=[], metavar="CLIP=0..1")
    p.add_argument("--plan", action="store_true", help="print what would be sent and stop")
    return p


def main(
    argv: Sequence[str] | None = None,
    *,
    client: Client | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
    choose_seed: Callable[[], int] | None = None,
    api_base: str = API_BASE,
    poll_seconds: float = 2.0,
    retry_seconds: float = 2.0,
) -> int:
    out = out or sys.stdout
    err = err or sys.stderr
    args = parser().parse_args(argv)
    try:
        extra = _pairs(args.words, "--words")
        strengths: dict[str, float] = {}
        for clip_id, text in _pairs(args.strength, "--strength").items():
            try:
                strengths[clip_id] = float(text)
            except ValueError:
                raise SetupError(f"--strength for {clip_id} must be a number") from None
        clips = plan(args.description, args.bpm, args.bars, args.only, extra, strengths)
        folder: Path = args.out
        record = load_record(folder)
        check_sources(folder, record, clips)
        check_timing(record, args.bpm, args.bars, clips)
        if args.plan:
            print_plan(clips, out)
            wrong = check_lengths(folder, record)
            if wrong:
                print("stored clips that are not the exact length of their bars:", file=out)
                for line in wrong:
                    print(f"  {line}", file=out)
            return 0
        if client is None:
            key = os.environ.get(KEY_VARIABLE, "").strip()
            if not key:
                raise SetupError(
                    f"{KEY_VARIABLE} is not set; set it to your Stability AI key. Nothing was sent."
                )
            client = Client(
                key=key, base=api_base, poll_seconds=poll_seconds, retry_seconds=retry_seconds
            )
    except SetupError as error:
        print(f"error: {error}", file=err)
        return 2
    if client.on_retry is None:
        client = dataclasses.replace(
            client, on_retry=lambda line: print(line, file=out, flush=True)
        )
    seeder = choose_seed or (lambda: random.SystemRandom().randint(1, MAX_SEED))
    made: list[str] = []

    def progress(clip_id: str, version: int | None) -> None:
        if version is not None:
            made.append(clip_id)

    try:
        run(args.description, folder, args.bpm, args.bars, clips, client, out, seeder, progress)
    except ApiError as error:
        print(f"error: {error}", file=err)
        missing = [clip.id for clip in clips if clip.id not in made]
        if made:
            print(f"made: {', '.join(made)}; to continue: {continuing(args, missing)}", file=err)
        return 1
    return 0


def continuing(args: argparse.Namespace, missing: Sequence[str]) -> str:
    """The command that makes ``missing`` with the same settings (#11)."""
    words = [
        *("--bpm", f"{args.bpm:g}", "--bars", str(args.bars)),
        *(f"--words={pair}" for pair in args.words if pair.partition("=")[0] in missing),
        *(f"--strength={pair}" for pair in args.strength if pair.partition("=")[0] in missing),
    ]
    command = ["uv", "run", "python", "-m", "rhythm2set.generate", args.description]
    command += ["--out", str(args.out), *words, "--only", *missing]
    return shlex.join(command)


if __name__ == "__main__":
    sys.exit(main())
