# Rhythm2Set × Stable Audio 3

Type a sentence, get a set, lead it with your finger drums.

Built at the Music Hackspace London hackathon for the Stable Audio 3 challenge.

## Demo

<!-- DEMO VIDEO: paste the video link or the uploaded file's URL on the next line -->
https://github.com/user-attachments/assets/5c407676-c0f1-4f2f-bcf8-22987d32a262

## Hackathon live demo

Played live at the Music Hackspace London hackathon on 6 December 2026, with captions that explain what the band hears.

https://github.com/user-attachments/assets/a21fff77-b118-4b56-8a93-ff03403264b3


## What it does

You type a sentence and a tempo, and Stable Audio 3 makes six clips with no drums: a verse and a chorus in three feels, Home, Laid back and Driving. The clips load into Ableton Live. You play the drums on an Akai MPC Sample, and what you play moves the band through the six clips. No button is pressed.

Rhythm2Set is a drum-driven arrangement experience: you play through a set with the drums, and what you play moves the arrangement along. This repo builds that experience with sounds made by Stable Audio 3. It generates the clips of a set, from the command line or from the play-set screen, and sends them into Ableton Live, where the toolkit's `play-set` launches them from the drums.

## How Stable Audio 3 is used

| Clip | Made with | From | Strength |
| --- | --- | --- | --- |
| `home-verse` | text-to-audio | the sentence | |
| `home-chorus` | audio-to-audio | `home-verse` | 0.85 |
| `laid-back-verse` | audio-to-audio | `home-verse` | 0.9 |
| `laid-back-chorus` | audio-to-audio | `laid-back-verse` | 0.85 |
| `driving-verse` | audio-to-audio | `home-verse` | 0.9 |
| `driving-chorus` | audio-to-audio | `driving-verse` | 0.85 |

What we heard while making sets:

- Audio-to-audio kept the tempo and the chords, so any clip can follow any other.
- At about 0.85 a clip sounded like the same piece in a fuller arrangement. At 0.9 it had a different feel.
- `no drums` has to come first in the prompt. Concrete instruments and adjectives worked better than genre names. Every prompt starts with `instrumental, no drums`, and the words added for each feel and part are in [`words.py`](src/rhythm2set/words.py).
- The API answers with whole seconds, so every clip is cut to exactly its bars.

The details are in [Generate a set](docs/generate.md).

## How you play it

Your home groove keeps the band at home. Two moves take it somewhere else:

```text
   1e&a 2e&a 3e&a 4e&a
H  x.x. x.x. x.x. x.x.
S  .... .... x... ....
K  x... .... .... ..x.
```

Half-time takes the band to Laid back: the snare on beat 3 only.

```text
   1e&a 2e&a 3e&a 4e&a
H  xxxx xxxx xxxx xxxx
S  .... x... .... x...
K  x... .... x.x. ....
```

16th hats take the band to Driving: kick and snare as at home.

```text
   1e&a 2e&a 3e&a 4e&a
H  x.x. x.x. .... ....
S  .... x... x.xx xxxx
K  x... .... x... x...
```

A fill in the last bar of a phrase (leave your groove from beat 3) moves between verse and chorus.

Changes happen on the line between four-bar phrases. A move counts once you have held it for two bars. Go back to your home groove and the band goes back home.

Pads 15 and 16 are Play and Reset for Live, and are never read as drums.

The rules are those of the toolkit's [play-set guide](https://github.com/BenTsai0212/mpc-iml-toolkit/blob/main/docs/play-set.md) (step 4).

## The page

- **Generate**: type a sentence, set the tempo in the BPM field (it follows Live's tempo), and watch the six clips arrive.
- **Edit one clip**: Add words, Change how far it moves from its source, Make again, or go back to the Previous version.
- **Out of date**: after a verse is made again, the clips made from it are marked. They are never remade without you asking.
- **Library**: the sets made so far. Open one again without calling the API, or pin it.
- **Play and Reset**: start and stop Live from the page or from pads 15 and 16.
- **Retries and Continue**: an API hiccup is tried again, and a set that stops part way can be finished with Continue.

The details are in [The page](docs/page.md).

## What you need

- An Akai MPC Sample and a Mac
- Ableton Live 12 (12.0.5 or newer) with the Remote Script named in the [one-time setup](docs/live.md#one-time-setup)
- Python 3.12 and [uv](https://docs.astral.sh/uv/)
- A Stability AI API key

Without the hardware or a key, you can still see what would be sent to Stable Audio 3. This command shows the prompts, calls nothing and costs nothing:

```bash
uv run python -m rhythm2set.generate "soulful boom bap, warm rhodes, late night" --out sets/first --plan
```

## Quick start

Install:

```bash
uv sync --locked
```

Do the [one-time setup](docs/live.md#one-time-setup) in Live. Then, with the MPC connected and Live open, start the engine and the page:

```bash
uv run python -m rhythm2set.start --live-track Clips
```

Generation needs your key in the environment variable `STABILITY_API_KEY`, set in the shell that runs the command. Never put the key in a file in the repo.

## More

- [Generate a set](docs/generate.md): the command, its options, retries, the exact length, the folder and its record, going back a version
- [The page](docs/page.md): making a set on the play-set screen, the library, the page driving Live
- [Live](docs/live.md): the one-time setup, the set file, the scenes, sending a set
- [Start](docs/start.md): the one command that starts everything, and its options

## Built with and thanks

- [mpc-iml-toolkit](https://github.com/BenTsai0212/mpc-iml-toolkit), the interactive machine learning toolkit for the Akai MPC Sample and a Mac. Rhythm2Set builds on it and installs it from git at a pinned commit.
- Stable Audio 3, by Stability AI
- Ableton Live
- The Remote Script of [ahujasid/ableton-mcp](https://github.com/ahujasid/ableton-mcp) (MIT)
- Music Hackspace

## About this repo

The work was done through Issues and pull requests by coding agents, with a person deciding and merging. [AGENTS.md](AGENTS.md), [docs/workflow/](docs/workflow/), [templates/](templates/) and [tools/workflow/](tools/workflow/) are that workflow (in Traditional Chinese). Coding agents follow [AGENTS.md](AGENTS.md) and [docs/workflow/agent-workflow.md](docs/workflow/agent-workflow.md).

Run the checks:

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

Licence: [MIT](LICENSE)
