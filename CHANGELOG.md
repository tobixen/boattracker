# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this
project should adhere to [Semantic Versioning](https://semver.org/spec/v2.0.0.html) —
except that for pre-releases PEP 440 takes precedence.

## [Unreleased]

Nothing has been released yet; there are no tags. The entries below are the first pass at
making this a python project rather than a directory of scripts.

### Added

- The diary's "Time and positions" sections time passages by the chartplotter's own point
  count where the plotter segment is dated, from Track 8 (2025-02-21) on: a passage along a
  counted segment gets its departure, arrival and time under way to the minute where the
  phone or a photograph anchors it, and a journey stop the plotter moved straight through,
  without slowing, is no longer reported as a stop. Nor is an open-water stop where a
  full plotter track rolled over into the next one.
- `boattracker.nfl.date_segments` writes down which day each Raymarine plotter segment was
  recorded, in a ledger the owner can correct by hand. It dates from the phone track,
  photographs, journey fixes, diary headings and export file names, in that order of
  trust, and keeps the dates in the plotter's own order, which also dates a segment lying
  between two of one day.
- `tracker_archive --legs` cuts the raw feed into one leg per passage, stop to stop across
  the whole date range, with no cut at midnight or on the clock hour, which is the owner's
  rule for journey fixes since 2026-08-14. `--split-at UTC` (repeatable) also cuts a leg at
  a given instant, for a multi-day passage whose middle day should get a fix of its own.
- `boattracker.nfl.time_and_positions`: writes the diary's "Time and positions" sections for
  passage days from the phone tracks, the journey snapshot and GPS-tagged photographs. A
  stop counts only where the journey has a fix, and is reported at the fix's position, so a
  walk ashore with the phone is not a move. Each day takes its legs from the phone when the
  phone ran all day, otherwise from the journey, with each leg end re-timed by the phone
  wherever the phone saw it. Times are UTC; the diary day is the local day at the boat's
  position, which needs the new `diary` extra (`tzfpy`). Spots named `at sea` or `ashore
  (not the boat)` in PLACES.md are the owner's verdicts: a short stop at the first is folded
  into the passage as slow sailing, and track points at the second are dropped. A rerun
  replaces only its own sections in the range given, and names any day that lost one.
- `boattracker.nfl.import_phone_export`: moves an Organic Maps export out of the phone's
  Downloads mirror into a git repository of its own, one file per phone and one commit per
  export with `--commit`. Refuses an export that has lost recorded positions, coordinates or
  placemarks the committed copy holds, since these exports are cumulative and only ever grow.
  After committing it pushes to any remote `git-ai-remote-policy` marks as an auto-push
  backup.
- `boattracker.nfl.snapshot`: fetches the journey and writes it one vertex per line, so a
  single snapshot can be version controlled and each session's changes read off `git log
  -p`. Verifies the reformatted file parses back to the source before writing. `--raw`
  reproduces the blob the `curl` line in `IMPROVE-TRACKS.md` used to write, for the
  pre-write copies in `nfl-snapshots/` byte for byte and never overwrites one, and
  `--if-changed` suppresses a write when only the two calendar-derived counters moved. A key
  the layout does not know is kept and reported, since it means the API changed.
- `pyproject.toml`: a hatchling build with `hatch-vcs` versioning from git tags, ruff and
  pytest configuration, and `boattracker` / `boattracker-daemon` console entry points.
- A runtime config file, `~/.config/boattracker/config.toml`, layered under the
  environment variables: **environment > file > default**. `config.example.toml` documents
  every key. An unknown key is an error rather than a warning, because a typo that
  silently does nothing leaves the operator believing the tools were redirected.
- `boattracker.geo`: one haversine, in metres and nautical miles, replacing sixteen
  near-identical copies.
- `boattracker.config`: the data roots and boat identity, replacing hardcoded
  `/home/tobias/tracker` in thirty-one scripts.
- Test guards that no module in the package hardcodes a home path or leaves an interactive
  debugger call behind.
- `Makefile`, `CONTRIBUTING.md`, `.pre-commit-config.yaml`, `lychee.toml`, and GitHub
  Actions for tests (3.12–3.14) and link checking.
- `LICENSE` — the GPL-3.0 text the metadata has always claimed.

### Changed

- The track corpus moved out of the repository entirely (548 MB → 30 MB), to wherever
  `[paths] data` points, and the journey record with it.

- **Restructured to a `src/` layout.** The daemon is `boattracker.tracker` and the journey
  tools are `boattracker.nfl`; tests moved to `tests/`. Scripts that recorded how one past
  upload was built moved to `historic/`, which is not packaged, not linted and not
  expected to run — only their import lines were rewritten.
- `requires-python = ">=3.12"`. Python 3.10 and 3.11 both reach end of life on
  2026-10-31.

### Fixed

- `gpsparser.receive_data()` referenced `mypos`, a local of `main()`, so it would have
  raised `NameError` if anything had called it. Nothing did — it was superseded by
  `gt02a.Receiver` — and it is deleted. Found by the first ruff run.
- Files were opened and never closed in seventeen places across ten modules. They now go
  through `boattracker.files`, which also collapses the eight different spellings of "open
  a JSON file and parse it".
- `BlobError` is now raised `from` the underlying `ValueError`/`UnicodeDecodeError`, so a
  parse failure keeps the cause in its traceback.
- `test_parser.py` wrote 29 GPX, JSON and log files into the repository root on every
  run. It now runs in a temp directory. The daemon still writes them where it is started,
  which is intended.
- Non-hermetic tests: the suite read whatever `~/.config/boattracker/config.toml` happened
  to hold, and `test_config`'s teardown left every later test module bound to it.
- Required settings were resolved when a module was *imported*, so `--help` failed on a
  machine with nothing configured. They resolve when read now.
- `[paths] journey` could not be set without also setting `[paths] diary`, and blamed the
  wrong key when it was not.
- With no `[daemon] status_dir`, the anchor alarm read its override file from the working
  directory instead of treating it as absent.
- `read_text`/`write_text` took the locale's encoding rather than UTF-8.
- The daemon's error handlers caught with a bare `except:`, which also swallowed
  `KeyboardInterrupt`, `SystemExit` and asyncio's `CancelledError`. The connection
  handler now catches `Exception` and closes the socket in a `finally`, so a cancelled
  connection is reported as cancelled and still closed; the anchor alarm's override files
  catch only `OSError` and `ValueError`. Ruff's `E722` is enabled again.
- `tracker_archive --gaps` ignored `--from`/`--to` and listed every break in the archive.
  The archive now also holds 2023 .. 2025, and every run parsed all of it: with `--from` /
  `--to` the blobs outside the range are skipped unparsed (over five minutes to ~10 s for
  three weeks of 2021).

### Removed

- `BoatTracker/`, the Godot/emscripten web UI build output. The deployed copy on
  `solveig.oslo.no` is newer than the one that was committed here. The 13 MB `.wasm`
  remains in git history.
- `requests` was imported by the daemon and never used, so it is not a dependency.
