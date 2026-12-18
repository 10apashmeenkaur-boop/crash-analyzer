# crashcat

A Python 3.11+ command-line tool for parsing, storing, and categorising crash reports using SQLite (`sqlite3`) and `argparse`.

## Status

Project skeleton created. Data exploration in progress; parsing, storage, and grouping are not implemented yet.

## Layout

```text
crash-categoriser/
├── pyproject.toml
├── README.md
├── DESIGN.md
├── .gitignore
├── src/crashcat/
├── tests/
├── eval/
└── data/          # input crash report files (ignored by git)
```

## Setup

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"
pytest
```
