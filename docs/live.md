# Play a set from the drums in Live

The clips go into Ableton Live as the scenes of one audio track, and the toolkit's `play-set` launches those scenes from your drums. The commands below that reach Live are run by a person with Live open; coding agents and CI never touch a real Live.

## One-time setup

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

## Send a set

See Live's tempo and tracks, changing nothing:

```bash
uv run python -m rhythm2set.live check
```

Load the six clips of a generated set into one audio track, by index or by name:

```bash
uv run python -m rhythm2set.live send sets/first --track 0
```

Each clip replaces whatever is in its slot and is named with its clip id. Before changing anything, `send` checks that every clip has its file, that Live answers, and that the track exists and is an audio track with enough clip slots; otherwise it stops with a message and changes nothing. It prints one line per clip, and a warning when Live's tempo is not the set's; with `--set-tempo` it sets Live's tempo to the set's instead and says so. Options: `--only <clip>…` sends only those clips, `--scenes <clip>=<row>` puts a clip in another row, and `--host` (a loopback address, default `127.0.0.1`) and `--port` (default `9877`) reach the Remote Script. Then play as in step 4 of the play-set guide.
