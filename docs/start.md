# Start everything with one command

With the [one-time setup](live.md#one-time-setup) done, the MPC connected and Live open (or opened by the command), one command starts the engine and the page:

```bash
uv run python -m rhythm2set.start --live-track Clips
```

It checks that ports 6450, 6451 and 6452 are free (and stops, naming the ones in use, when they are not; connections the page left behind when the last run stopped do not count, so it can start again at once), writes the set file with the open set's tempo (an edited copy is left alone, with a warning), starts the engine (`python -m mpc_iml.engine mpc-iml-data --preset play-set --clock --takes mpc-iml-data/takes`), and starts the page with the sets folder as an absolute path (`sets` in the current folder by default), `--data mpc-iml-data`, the Live track and `--engine-set rhythm2set`, so the page asks the engine for the set `rhythm2set` once the engine answers. Ctrl-C stops both; when one of them stops by itself, the other is stopped too.

Options: `--live-track <index or name>` (or the environment variable `RHYTHM2SET_LIVE_TRACK`; without either, the page starts with Live off), `--live-set <file.als>` (or `RHYTHM2SET_LIVE_SET`) to open a Live set first with macOS `open`, `--driving-move <move>` (or `RHYTHM2SET_DRIVING_MOVE`; default `hats-16ths`, the same choices as `set-file`; a set file written with another move is rewritten), `--play-pad` and `--reset-pad` (passed to the page; defaults 15 and 16), `--reset-delay <seconds>` (or `RHYTHM2SET_RESET_DELAY`; off by default, passed to the page only when it is not 0; a value outside 0 to 10 or with more than two decimals is refused in one line before anything starts), `--sets`, `--data`, `--takes` (default `<data>/takes`) and `--no-browser`. Nothing in the repo names your own paths: keep your Live set where you like and pass it, or set the variables in your shell profile. Real generation still needs `STABILITY_API_KEY` in the shell that runs the command.
