# Rhythm2Set × Stable Audio 3

Rhythm2Set is a drum-driven arrangement experience: you play through a set with the drums, and what you play moves the arrangement along. This repo builds that experience with sounds made by Stable Audio 3. It can generate the clips of a set; playing them from the drums arrives in later Issues.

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

Options: `--bpm` (default 88), `--bars` (default 8), `--only <clip>…` to make only some clips (their sources must already be in the folder), `--words <clip>=<text>` for extra words in one clip's prompt, and `--strength <clip>=<0..1>` to change how far an audio-to-audio clip moves from its source. The words added for each column and part are in `src/rhythm2set/words.py`. A clip's prompt is the description, then `instrumental, no drums`, the column words, the part words, any `--words` text, and the tempo last, for example `warm rhodes, instrumental, no drums, 88 BPM` for `home-verse`.

The folder holds `<clip>.wav` for the current version of each clip and `set.json` (format `rhythm2set-set`, version 1) with each clip's prompt, seed, strength, source, duration and version. Making a clip again keeps the earlier file as `<clip>.v<n>.wav`, and the clips made from it are marked `"stale": true` until they are made again. Nothing is remade automatically. The `sets/` folder is ignored by git: generated audio is never committed.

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
