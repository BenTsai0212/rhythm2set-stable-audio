# Rhythm2Set × Stable Audio 3

Rhythm2Set is a drum-driven arrangement experience: you play through a set with the drums, and what you play moves the arrangement along. This repo builds that experience with sounds made by Stable Audio 3. It generates the clips of a set, from the command line or from the play-set screen, and sends them into Ableton Live, where the toolkit's `play-set` launches them from the drums.

It builds on [mpc-iml-toolkit](https://github.com/BenTsai0212/mpc-iml-toolkit), the interactive machine learning toolkit for the Akai MPC Sample and a Mac, installed from git at a pinned commit.

## Install

You need Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync --locked
```

## Generate a set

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

## Make a set from the play-set screen

The play-set screen of mpc-iml-toolkit, with its "The band plays" block turned into the place where a set is made: type a description, press Generate, watch the six clips arrive, listen to each with PLAY, and use EDIT to add words, change how far a clip moves from its source, make it again or go back to the previous version. After a verse is made again, the clips made from it turn orange, and "Remake N out of date" remakes them in dependency order.

```bash
uv run python -m rhythm2set.screen --sets sets
```

The page opens on this computer only (`127.0.0.1`, port 6452 as in the toolkit); the rest of the screen and its connection to the engine are the toolkit's. The open set is `sets/current`; a new set replaces it when all six clips are made, and the set that was there is kept as `sets/set-<time>`. A clip being tried again after an API hiccup shows RETRYING. When a new set stops after its first clip (`home-verse`) was made, the clips made so far become the open set and the button reads Continue, which makes only the missing clips with the same description, tempo and bars; change the description and the button makes a new set again. A new set that stops before its first clip leaves the open set as it was. `--bpm` (default 88) and `--bars` (default 8) are used for a new set; `--port`, `--engine-port`, `--reply-port` and `--no-browser` are the toolkit's.

As with the command above, real generation is run by a person with their own key in `STABILITY_API_KEY`, set in the shell that starts the screen, and costs credits. Without the key the page still opens and plays the clips already made; Generate says which variable to set. Coding agents and CI never call the real API and do not open the page.

## Play a set from the drums in Live

The clips go into Ableton Live as the scenes of one audio track, and the toolkit's `play-set` launches those scenes from your drums. The commands below that reach Live are run by a person with Live open; coding agents and CI never touch a real Live.

### One-time setup

1. **The Remote Script.** Install the Remote Script of [ahujasid/ableton-mcp](https://github.com/ahujasid/ableton-mcp) (MIT) as its README describes, and select it as a Control Surface in Live's Settings > Link, Tempo & MIDI. It listens on `127.0.0.1:9877` and takes commands without a password, so the commands here only talk to a loopback address. Loading audio needs Live 12.0.5 or newer.
2. **An audio track for the clips** and **six scenes**, one row for each clip from the top: `home-verse`, `home-chorus`, `laid-back-verse`, `laid-back-chorus`, `driving-verse`, `driving-chorus`.
3. **A drum rack track** played from the MPC Sample, as in the toolkit's [play-set guide](https://github.com/BenTsai0212/mpc-iml-toolkit/blob/main/docs/play-set.md) (step 1).
4. **The set file.** This package ships `rhythm2set.json`, a set file for `play-set` whose variants are `home`, `laid-back` (move `half-time`) and `driving` (move `four-on-the-floor`), each with a verse and a chorus. Copy it to the engine's data folder and check it:

```bash
uv run python -m rhythm2set.live set-file
```

```bash
uv run python -m mpc_iml.sets check mpc-iml-data/sets/rhythm2set.json
```

`set-file` writes `mpc-iml-data/sets/rhythm2set.json` (`--data <folder>` for another data folder). It does not replace a copy you have edited unless you add `--force`.

5. **Map the scenes to the notes** (channel 16), as in step 3 of the play-set guide, choosing the set `rhythm2set`:

| Scene row | Clip | Note |
| --- | --- | --- |
| 0 | `home-verse` | 36 |
| 1 | `home-chorus` | 37 |
| 2 | `laid-back-verse` | 38 |
| 3 | `laid-back-chorus` | 39 |
| 4 | `driving-verse` | 40 |
| 5 | `driving-chorus` | 41 |

### Send a set

See Live's tempo and tracks, changing nothing:

```bash
uv run python -m rhythm2set.live check
```

Load the six clips of a generated set into one audio track, by index or by name:

```bash
uv run python -m rhythm2set.live send sets/first --track 0
```

Each clip replaces whatever is in its slot and is named with its clip id. Before changing anything, `send` checks that every clip has its file, that Live answers, and that the track exists and is an audio track with enough clip slots; otherwise it stops with a message and changes nothing. It prints one line per clip, and a warning when Live's tempo is not the set's. Options: `--only <clip>…` sends only those clips, `--scenes <clip>=<row>` puts a clip in another row, and `--host` (a loopback address, default `127.0.0.1`) and `--port` (default `9877`) reach the Remote Script. Then play as in step 4 of the play-set guide.

## Run the checks

```bash
uv run ruff check
uv run ruff format --check
uv run mypy
uv run pytest
```

The workflow tool tests need Node 22:

```bash
npm test --prefix tools/workflow
```

## Workflow

Coding agents follow [AGENTS.md](AGENTS.md) and [docs/workflow/agent-workflow.md](docs/workflow/agent-workflow.md).

## Licence

[MIT](LICENSE)
