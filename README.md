# Rhythm2Set × Stable Audio 3

Rhythm2Set is a drum-driven arrangement experience: you play through a set with the drums, and what you play moves the arrangement along. This repo builds that experience with sounds made by Stable Audio 3. It is at the setup stage; features arrive in later Issues.

It builds on [mpc-iml-toolkit](https://github.com/BenTsai0212/mpc-iml-toolkit), the interactive machine learning toolkit for the Akai MPC Sample and a Mac, installed from git at a pinned commit.

## Install

You need Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync --locked
```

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
