# crashcat

A Python 3.11+ command-line tool that parses, groups, stores, and ranks crash reports using only the standard library (`sqlite3`, `argparse`).

- Demo video: https://www.loom.com/share/8c4e51c6e12c4638a42e7d77b569a7d0
- Tested on: **Windows 11** with **Python 3.14.5rc1**

## Prerequisites

- **Python 3.11+** on your `PATH`
- **Git**

## Setup

The crash dataset is not committed to this repository (`data/` is in `.gitignore`). After cloning, create a `data/` folder inside `crash-categoriser/` and copy the provided dataset files (`labelled-sample.txt`, `reports-week1.txt`, `reports-week2.txt`, `reports-week3.txt`, `reports-week4.txt`) into it.

### Windows PowerShell

```powershell
cd crash-categoriser
mkdir data
# Copy labelled-sample.txt and reports-week1.txt .. reports-week4.txt into .\data\

python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

### macOS / Linux

```bash
cd crash-categoriser
mkdir -p data
# Copy labelled-sample.txt and reports-week1.txt .. reports-week4.txt into ./data/

python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

*(Use `pip install -e .` if you do not need `pytest`.)*

## Usage

By default, state is stored in `crashcat.db` in the current working directory. Pass `--db <path>` before any subcommand to use a different database file, and run `crashcat reset` before importing a different application's dataset.

### Windows PowerShell

```powershell
crashcat reset
crashcat import data\reports-week1.txt
crashcat import data\reports-week2.txt
crashcat import data\reports-week3.txt
crashcat import data\reports-week4.txt

crashcat issues
crashcat issues --all
crashcat show ISS-0005
crashcat show ISS-0007
crashcat reports ISS-0036 --limit 5
```

### macOS / Linux

```bash
crashcat reset
crashcat import data/reports-week1.txt
crashcat import data/reports-week2.txt
crashcat import data/reports-week3.txt
crashcat import data/reports-week4.txt

crashcat issues
crashcat issues --all
crashcat show ISS-0005
crashcat show ISS-0007
crashcat reports ISS-0036 --limit 5
```

## Tests, Evaluation, and Benchmarks

```bash
python -m pytest -q
python eval/eval_grouping.py
python eval/eval_grouping.py --holdout --seed 42
python eval/perturbation_report.py
python eval/integrity_check.py
python eval/benchmark.py --n 60000
```

## Assumptions

- **Valid report:** starts with `=== report <ID> ===` (non-empty ID), has a real ISO-8601 datetime `time`, non-empty `release` and `device`, `crashed` equal to `yes`/`no`, and a non-empty, non-HTML stack trace. `user` is optional (shown as `-`).
- **Duplicate:** a valid report whose ID was already imported. The first valid copy wins; invalid copies never mark an ID as seen.
- **Present in a file:** an issue is present in an import only if it has at least one valid, non-duplicate report in that file.
- **Lifecycle statuses:** `new`, `ongoing`, `back`, and `quiet` follow import processing order (`import_seq`), not file names. An empty file or a file with zero new valid reports (e.g. re-importing an already-seen file) does **not** advance the active window or change any status.
- **Timestamps:** ISO-8601 datetimes accept `T` or space separators and `Z` or `±hh:mm` offsets (naive values are treated as UTC). Stored times are normalized to UTC so `first_seen` and `last_seen` sort chronologically.
- **Ranking:** active issues sort before `quiet` issues, ordered by distinct non-null users in the current file, crashed reports in the current file, total reports in the current file, cumulative distinct users, and `issue_id`.
- **Package inference:** the app package prefix is never hard-coded; it is inferred once per database from the first 500 valid reports (longest prefix of at least 2 segments covering ~80% of traces) and cleared by `crashcat reset`.

## AI Usage

I used Antigravity as my coding agent throughout the project. I did the planning the architecture, breaking the implementation into smaller stages, writing prompts for each stage and reviewing the results.

I used AI to help with the implementation, evaluation scripts, testing setup and documentation. I independently ran the tests and evaluation scripts at each stage to account for and verify the agent's summaries.

I also caught and corrected several issues during development. For example, the initial grouping logic incorrectly split a real refactor into two separate issues. I also caught incorrect numbers in the perturbation results and discrepancies in the documentation. I experimented with different matching approaches and rejected weighted similarity because it introduced false matches.

I maintained the project through Git with separate commits for each development stage. By the end, I had 49 passing tests, an evaluation showing a pairwise F1 score of 0.9911, and an integrity check for the stored data.

Overall, AI handled a significant part of the coding, but I directed the development, reviewed the implementation, validated the results and made the final decisions about what worked and what needed changing.
