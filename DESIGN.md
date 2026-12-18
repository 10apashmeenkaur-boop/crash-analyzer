# Design Notes

## Goals

- Work on any application's crash reports (never hard-code app names or package prefixes).
- Never crash on malformed, truncated, or unexpected input.
- Use Python 3.11+ standard library (`sqlite3`, `argparse`) for runtime, `pytest` for tests.
- Keep code clear, modular, and simple.

## Architecture (TBD)

1. **Parser** (`src/crashcat/parser.py`): Tolerant streaming parser for report files.
2. **Storage** (`src/crashcat/db.py`): SQLite schema for raw reports, parsed metadata, and issue groups.
3. **Grouping** (`src/crashcat/grouper.py`): To be designed after inspecting `./data`.
4. **CLI** (`src/crashcat/cli.py`): `argparse`-based commands.
5. **Evaluation** (`eval/`): Clustering evaluation against `data/labelled-sample.txt`.
