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

The page opens on this computer only (`127.0.0.1`, port 6452 as in the toolkit); the rest of the screen and its connection to the engine are the toolkit's. The open set is `sets/current`; a new set replaces it when all six clips are made, and the set that was there is kept as `sets/set-<time>`. A clip being tried again after an API hiccup shows RETRYING. When a new set stops after its first clip (`home-verse`) was made, the clips made so far become the open set and the button reads Continue, which makes only the missing clips with the same description, tempo and bars; change the description and the button makes a new set again. A new set that stops before its first clip leaves the open set as it was. The **BPM** field next to the description sets the tempo of a new set: it shows Live's tempo (or `--bpm` without Live) until you type in it, keeps what you typed until the next set is made or the page is reloaded, and takes 20 to 300 BPM with at most two decimals; a tempo whose clips would be shorter than 6 s or longer than 380 s at the configured bars is refused in the page, as is text that is not a number, and nothing is sent. Continue, Make again and Remake keep the open set's tempo; the footer shows the tempo of the open set. `--bars` (default 8) is used for a new set, and `--bpm` (default 88) when Live's tempo cannot be read (see below); `--port`, `--engine-port`, `--reply-port` and `--no-browser` are the toolkit's.

### The library

The **LIBRARY** tab, next to PLAY, PADS and LIVE (key `4`), lists the sets made so far, so a new prompt never loses the set you liked; it is also the fallback when the API fails on stage. It lists every folder of the sets folder with a readable `set.json` and all six clips, the open set first and marked, then the others most recently used first: a name made from the description (click it for the whole description), the tempo, when it was last used, **Pin** and **Open**. Sets already in the sets folder from earlier runs (`set-<time>`) are listed without any step; folders with a missing clip or an unreadable record, `new`, `live` and `old` are not.

- **Open** makes that set the open set again, without calling the API. The set that was open goes back into the library with its clips and earlier versions. With `--live-track`, Live is first stopped at the start as Reset does (the page says so; press **Play** afterwards), Live's tempo is set to the set's and its six clips are sent as above; with `--data`, the set file is written with its tempo and the DRIVING move in use. Without `--live-track` the set is opened and nothing is sent to Live. Open is refused while a set is being made.
- **Five are kept.** Besides the open set, the library keeps at most five unpinned sets; when a new set is made or a set is opened, the least recently used unpinned ones beyond five are moved (never deleted) to `sets/old/`, which is not listed. A pinned set never counts towards the five and is never moved. "Used" is when the set was made or last opened.
- The last-used time and the pin are kept in `library.json` inside the set's folder, so they survive a restart and move with the folder. Folder names never come from the description, and the routes only take the identifier of a listed set.

### The page drives Live

With `--live-track <index or name>` (the audio track of the one-time setup below), the page works with Live open in the background, through the same Remote Script as `rhythm2set.live`:

- The BPM field follows Live's tempo, rounded to two decimals. A new set is made at the field's tempo, and Live's tempo is set to it first, so you never need to switch to Live's window; the footer says what happened. When Live cannot be reached, the set is still made at the field's tempo and the page says so.
- Each clip goes into its scene row as soon as it is made (new set, Continue, Make again, Remake) and after Previous, replacing what is there, so you can start on `home-verse` while the rest arrives. What is sent is a copy in `sets/live/`, because the set folders are renamed and Previous swaps files while Live keeps the path it loaded; these copies are never moved or deleted. When the set's tempo is not Live's, Live's tempo is set to the set's, and the footer says so.
- A send that fails never fails the clip: it is kept, its cell shows a small ring for "not in Live", the footer says what went wrong, and **Send to Live** sends every clip of the set again.
- The page does not send anything when it opens. When it opens a set whose clips are not in Live yet (for example after sends failed in an earlier run), their cells show the ring; press **Send to Live** once Live is open and the track is ready.
- Paths sent to Live are always absolute, because Live refuses a relative one: the sets folder is resolved when the page starts, so the default relative `sets` works from whatever folder you run the command in.
- A click on a ready clip's name launches it in Live; Live's launch quantisation decides when. This is for listening in context and setting up; during a performance the engine switches scenes from your drums as before. The clip the engine is on is filled with its column's colour.
- **Play** and **Reset**, in the block's header, start and stop Live without its window. **Play** launches `home-verse` on the track and starts the transport; it is refused when there is no open set or `home-verse` is not in Live. **Reset** stops the transport and puts Live back at the start, and leaves Live stopped with the clips in their slots. The page says which way it went: `Live stopped at the start` (the playhead was set to the start), or `Live stopped (sent stop twice; check that Live is at 1.1.1)` when Live refuses the playhead command (`set_arrangement_time`) with any error, for example a Remote Script that does not know it or does not take its parameter; it then sends stop a second time, as pressing Live's stop button twice does, and prints what Live said in the terminal. A Live that does not answer is reported as an error. Reset then Play gives the engine a fresh home: Live sends a clock Start from the beginning, and `play-set` begins its map again at bar 0; nothing is sent to the engine, and the page keeps showing the clip the engine reports. Without `--live-track` both buttons are disabled.
- **Pads 15 and 16** of the MPC are Play and Reset, so a performance starts and ends from the drums: one hit, any velocity, does what one press of the button does. `play-set` never reads these two pads as drums. The screen itself watches the engine's pad counts (`pad-hits`), so this works with the page in the background or closed. Only hits made while the screen runs act: the counts in the engine's first reply, and after the engine starts again, are only the starting point. Several hits seen in one reply act once. The result shows where the buttons' results show, with the pad named (`pad 15: Live plays home verse`, `pad 16: Live stopped at the start`, or why it was refused), in the page and in the terminal. `--play-pad` and `--reset-pad` choose the pads (15 or 16, `0` for none; defaults 15 and 16), and the buttons' tooltips name them. Without `--live-track` the pads do nothing.
- **A Reset that waits** (off by default): with `--reset-delay <seconds>` (0 to 10, at most two decimals; default `0`), Reset from the button or the reset pad answers at once and stops Live that many seconds later, the same way Reset does. The page and the terminal say so when it is asked (`Live stops in 1 s`, or `pad 16: Live stops in 1 s` from the pad) and give the usual line once Live has stopped. While it waits, another Reset or a Play (button or pad) is not acted on and says `Live is about to stop`; the first Reset still happens, once. Open in the library still stops Live at once. With the default `0`, Reset behaves as described above.
- With `--data <folder>` (the engine's data folder), a new set also writes the set file with its tempo, so the engine's screen does not warn of a tempo mismatch.

Without `--live-track` nothing is sent to Live and the footer says how to turn it on. `--live-host` (a loopback address, default `127.0.0.1`) and `--live-port` (default `9877`) reach the Remote Script; `--engine-set <name>` asks the engine for that set once it answers.

As with the command above, real generation is run by a person with their own key in `STABILITY_API_KEY`, set in the shell that starts the screen, and costs credits. Without the key the page still opens and plays the clips already made; Generate says which variable to set. Coding agents and CI never call the real API and do not open the page.

## Play a set from the drums in Live

The clips go into Ableton Live as the scenes of one audio track, and the toolkit's `play-set` launches those scenes from your drums. The commands below that reach Live are run by a person with Live open; coding agents and CI never touch a real Live.

### One-time setup

1. **The Remote Script.** Install the Remote Script of [ahujasid/ableton-mcp](https://github.com/ahujasid/ableton-mcp) (MIT) as its README describes, and select it as a Control Surface in Live's Settings > Link, Tempo & MIDI. It listens on `127.0.0.1:9877` and takes commands without a password, so the commands here only talk to a loopback address. Loading audio needs Live 12.0.5 or newer.
2. **An audio track for the clips** and **six scenes**, one row for each clip from the top: `home-verse`, `home-chorus`, `laid-back-verse`, `laid-back-chorus`, `driving-verse`, `driving-chorus`.
3. **A drum rack track** played from the MPC Sample, as in the toolkit's [play-set guide](https://github.com/BenTsai0212/mpc-iml-toolkit/blob/main/docs/play-set.md) (step 1).
4. **The set file.** This package ships `rhythm2set.json`, a set file for `play-set` whose variants are `home`, `laid-back` (move `half-time`) and `driving` (move `hats-16ths` by default: three hat hits on odd 16th steps, kick and snare as at home), each with a verse and a chorus. Copy it to the engine's data folder and check it:

```bash
uv run python -m rhythm2set.live set-file
```

```bash
uv run python -m mpc_iml.sets check mpc-iml-data/sets/rhythm2set.json
```

`set-file` writes `mpc-iml-data/sets/rhythm2set.json` (`--data <folder>` for another data folder, `--tempo <bpm>` for the tempo written in it, default 88; `--driving-move <move>` for the move that leads to `driving`: `double-time`, `four-on-the-floor`, `hats-16ths` (default), `hats-8ths`, `lighter` or `heavier`). It does not replace a copy you have edited unless you add `--force`; a copy that differs only in its tempo and its `driving` move is replaced. The page's DRIVING column says which move to play (`play 16th hats` by default).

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

Each clip replaces whatever is in its slot and is named with its clip id. Before changing anything, `send` checks that every clip has its file, that Live answers, and that the track exists and is an audio track with enough clip slots; otherwise it stops with a message and changes nothing. It prints one line per clip, and a warning when Live's tempo is not the set's; with `--set-tempo` it sets Live's tempo to the set's instead and says so. Options: `--only <clip>…` sends only those clips, `--scenes <clip>=<row>` puts a clip in another row, and `--host` (a loopback address, default `127.0.0.1`) and `--port` (default `9877`) reach the Remote Script. Then play as in step 4 of the play-set guide.

## Start everything with one command

With the one-time setup done, the MPC connected and Live open (or opened by the command), one command starts the engine and the page:

```bash
uv run python -m rhythm2set.start --live-track Clips
```

It checks that ports 6450, 6451 and 6452 are free (and stops, naming the ones in use, when they are not; connections the page left behind when the last run stopped do not count, so it can start again at once), writes the set file with the open set's tempo (an edited copy is left alone, with a warning), starts the engine (`python -m mpc_iml.engine mpc-iml-data --preset play-set --clock --takes mpc-iml-data/takes`), and starts the page with the sets folder as an absolute path (`sets` in the current folder by default), `--data mpc-iml-data`, the Live track and `--engine-set rhythm2set`, so the page asks the engine for the set `rhythm2set` once the engine answers. Ctrl-C stops both; when one of them stops by itself, the other is stopped too.

Options: `--live-track <index or name>` (or the environment variable `RHYTHM2SET_LIVE_TRACK`; without either, the page starts with Live off), `--live-set <file.als>` (or `RHYTHM2SET_LIVE_SET`) to open a Live set first with macOS `open`, `--driving-move <move>` (or `RHYTHM2SET_DRIVING_MOVE`; default `hats-16ths`, the same choices as `set-file`; a set file written with another move is rewritten), `--play-pad` and `--reset-pad` (passed to the page; defaults 15 and 16), `--reset-delay <seconds>` (or `RHYTHM2SET_RESET_DELAY`; off by default, passed to the page only when it is not 0; a value outside 0 to 10 or with more than two decimals is refused in one line before anything starts), `--sets`, `--data`, `--takes` (default `<data>/takes`) and `--no-browser`. Nothing in the repo names your own paths: keep your Live set where you like and pass it, or set the variables in your shell profile. Real generation still needs `STABILITY_API_KEY` in the shell that runs the command.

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
