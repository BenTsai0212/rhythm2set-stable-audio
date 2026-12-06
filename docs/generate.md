# Generate a set

One command turns a short description into six eight-bar clips made with Stable Audio 3: a verse and a chorus for each of three columns, `home`, `laid-back` and `driving`. `home-verse` is made from text; the others are made from it with audio-to-audio.

See what would be sent first. This calls nothing and needs no key:

```bash
uv run python -m rhythm2set.generate "soulful boom bap, warm rhodes, late night" --out sets/first --plan
```

Real generation is run by a person with their own Stability AI key, read only from the environment variable `STABILITY_API_KEY`. Each clip costs credits (8 per successful generation, so 48 for a whole set). Coding agents and CI never call the real API. Set the variable in your shell, never in a file in the repo, then run:

```bash
uv run python -m rhythm2set.generate "soulful boom bap, warm rhodes, late night" --out sets/first
```

Options: `--bpm` (default 88), `--bars` (default 8), `--only <clip>…` to make only some clips (their sources must already be in the folder), `--words <clip>=<text>` for extra words in one clip's prompt, and `--strength <clip>=<0..1>` to change how far an audio-to-audio clip moves from its source. The words added for each column and part are in `src/rhythm2set/words.py`. A clip's prompt starts with `instrumental, no drums`, then the part words (chorus clips only), the description, the column words, any `--words` text, and the tempo last, for example `instrumental, no drums, warm rhodes, 88 BPM` for `home-verse`. The three chorus clips are made at strength 0.85 by default and the two column verses at 0.9.

A `5xx` or `429` answer from the API, or a connection that fails, is tried again up to four times with a growing wait (2, 4, 8 s; 10, 20, 40 s for `429`), and each new try prints a `retrying:` line. A run that still stops part way keeps the clips it made, and its error ends with the command that makes the missing ones with the same settings (`--only` with the missing clips).

Every clip is cut to the exact length of its bars before it is stored: the API answers with whole seconds whatever fraction is asked (8 bars at 90 BPM are 21.333 s, but came back as 21.000 s, half a beat short, so the clips drifted against the bar lines in Live). So each clip is asked for the length rounded up to a whole second (22 s here; `--plan` shows it on the `asked:` line) and cut to exactly `bars × 4 × 60 / bpm` seconds of frames at the file's own sample rate, with a 5 ms fade-out at the cut so the loop point does not click. An answer that is too short, or is not a PCM WAV file, fails that clip and nothing is stored for it.

The folder holds `<clip>.wav` for the current version of each clip and `set.json` (format `rhythm2set-set`, version 1) with each clip's prompt, seed, strength, source, duration (the exact musical length in seconds), frames, sample rate and version. `--plan` on an existing folder also lists the stored clips that are not the exact length of their bars, such as clips made before this cut was added; they are not changed, make them again with `--only`. Making a clip again keeps the earlier file as `<clip>.v<n>.wav`, and the clips made from it are marked `"stale": true` until they are made again. Nothing is remade automatically. The `sets/` folder is ignored by git: generated audio is never committed.

To go back one version of a clip (the current file is kept as `<clip>.v<n>.wav` and the earlier one becomes `<clip>.wav`; nothing is sent):

```bash
uv run python -m rhythm2set.previous sets/first laid-back-verse
```
