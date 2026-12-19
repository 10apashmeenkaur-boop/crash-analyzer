# crashcat

A Python 3.11+ command-line tool that parses, groups, stores, and ranks crash reports using only the standard library (`sqlite3`, `argparse`).

Tested on **Windows 11** with **Python 3.14.5rc1**.

## Prerequisites

- **Python 3.11+** (ensure `python` is on your `PATH`)
- **Git**

## Setup

```powershell
git clone <repo-url>
cd crash-categoriser

# Create a data/ folder and copy your crash report files into it
# (data/ is not included in the repository)
mkdir data
# Place labelled-sample.txt and reports-week1.txt .. reports-week4.txt in .\data\

# Create and activate a virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# Install crashcat (use ".[dev]" to include pytest)
pip install -e .
pip install -e ".[dev]"
```

## Usage

```powershell
# Start clean and import weeks 1 to 4 in order
crashcat reset
crashcat import data\reports-week1.txt
crashcat import data\reports-week2.txt
crashcat import data\reports-week3.txt
crashcat import data\reports-week4.txt

# View the ranked issue list (top 20 by default; --all shows every issue)
crashcat issues
crashcat issues --all

# Inspect an issue (stable title, latest crash site, latest-release stack trace capped at 40 lines)
crashcat show ISS-0005
crashcat show ISS-0007

# List reports in an issue (optional --limit)
crashcat reports ISS-0036 --limit 5
```

### Database Options

- By default, state is stored in `crashcat.db` in the current working directory.
- Use `--db <path>` before any subcommand to target a different database file (e.g. `crashcat --db other.db issues`).
- Run `crashcat reset` (or `crashcat --db other.db reset`) before switching to a different application's dataset so the old `app_prefix`, seen report IDs, and issues are cleared.

## Tests, Evaluation, and Benchmarks

```powershell
# Run the test suite
pytest

# Evaluate grouping accuracy against data/labelled-sample.txt
python eval\eval_grouping.py
python eval\eval_grouping.py --holdout --seed 42

# Run the perturbation benchmark table
python eval\perturbation_report.py

# Run end-to-end integrity checks across weeks 1 to 4
python eval\integrity_check.py
```

## Assumptions

- **Valid report:** starts with `=== report <ID> ===` (non-empty ID), has a real ISO-8601 datetime `time`, non-empty `release` and `device`, `crashed` equal to `yes`/`no`, and a non-empty, non-HTML stack trace. `user` is optional (displayed as `-`).
- **Duplicate:** a valid report whose ID was already imported (first valid copy wins; invalid copies never mark an ID as seen). Re-importing a file adds nothing and leaves statuses unchanged.
- **Present in a file:** an issue is considered present in an import only if it has at least one valid, non-duplicate report in that file.
- **Processing order:** lifecycle statuses (`new`, `ongoing`, `back`, `quiet`) follow import processing order (`import_seq`), not file names.
- **No hard-coded apps:** the app's package prefix is inferred automatically from the first 500 valid reports of a new database.

## How AI Tools Were Used

This project was built with the **Antigravity** coding agent. I directed the architecture, requirements, and scope, reviewed each step's results and trade-offs, and required quantitative evaluation evidence (baseline comparison, ablation, threshold sweep, perturbation tests, real-data checks, and scale profiling) before accepting changes.
