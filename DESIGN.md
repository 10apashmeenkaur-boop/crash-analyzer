# Design Notes

## Goals

- Work on any application's crash reports (never hard-code app names, package prefixes, or issue IDs).
- Never crash on malformed, truncated, binary, or empty input.
- Use Python 3.11+ standard library (`sqlite3`, `argparse`, `hashlib`, `re`, `datetime`) at runtime; `pytest` for tests.
- Keep code clear, modular, and simple.

## Architecture

1. **Parser** (`src/crashcat/parser.py`): Tolerant streaming parser (`iter_reports`, `parse_file`, `parse_text`). Validates report ID, ISO-8601 datetime, `release`, `device`, `crashed` (`yes`/`no`), and non-empty, non-HTML stack trace. `user` is optional. The first valid copy of a report ID wins; invalid copies never mark an ID as seen.
2. **Normalizer** (`src/crashcat/normalizer.py`): Extracts the deepest `Caused by:` root cause (ignoring `Suppressed:`), collapses repeated frame cycles (`StackOverflowError`), strips line numbers, normalizes anonymous/lambda class numbers (`$1` → `$N`), cleans volatile message values (`<URL>`, `<UUID>`, `<PATH>`, `<HEX>`, `#<HEX>`, `{<HEX>`, `@<HEX>`, `'<STR>'`, `"<STR>"`, `<NUM>`), and separates framework/library frames from app frames using generic prefixes plus `infer_app_prefix(...)`.
3. **Fingerprinting & Titles** (`src/crashcat/fingerprint.py`): Deterministic 16-char SHA-256 hash over root exception, cleaned message, and top 5 app frames (falling back to framework frames if none exist). Titles start with the root-cause exception and always end with `in Class.method` (first-seen title stays stable).
4. **Matcher** (`src/crashcat/matcher.py`): Assigns permanent sequential IDs (`ISS-0001`, …) and stores all fingerprint variants. Never merges issues after creation. Matching order:
   1. Exact fingerprint hit.
   2. Jaccard similarity over unique `class.method` app frames (`SIMILARITY_THRESHOLD = 0.5`), same root exception.
   3. Gated method-name fallback: same root exception and same cleaned message, equal ordered method-name sequence or method Jaccard `>= 0.8`.
   4. Gated specific-message fallback: `(root_exception, cleaned_message)` belongs to only one existing issue, message contains `<UUID>`, top app frame changed, and at least one normalized caller frame is shared.
5. **Storage & Lifecycle** (`src/crashcat/repository.py`, `status.py`, `ranking.py`): SQLite schema with `meta`, `imports` (by processing order `import_seq`), `issues`, `fingerprints` (indexed via `idx_fingerprints_issue_id`), and `reports`. Restores matcher state across restarts. Statuses (`new`, `ongoing`, `back`, `quiet`) only advance on imports with `valid_count > 0`. Cumulative totals are computed via SQL.
6. **CLI** (`src/crashcat/cli.py`): `argparse` commands `import`, `issues`, `show` (example stack trace from latest release, ties by latest report time, capped at 40 lines), `reports [--limit]`, and `reset`, with global `--db`.

## Scale Measurements

Measured with `tracemalloc` enabled (which adds overhead vs. normal runtime; `cProfile` on week 1 ran in **3.85 s** total).

### Weekly File Imports (Sequential, SQLite)

| File | Added | Issues | Time (s) | s / 1k | Peak MB |
|---|---:|---:|---:|---:|---:|
| `reports-week1.txt` | 5,525 | 39 | 8.664 | 1.568 | 33.05 |
| `reports-week2.txt` | 6,275 | 42 | 6.849 | 1.091 | 37.29 |
| `reports-week3.txt` | 6,272 | 43 | 8.858 | 1.412 | 39.51 |
| `reports-week4.txt` | 6,338 | 43 | 9.615 | 1.517 | 43.59 |

### Synthetic Scale

| Reports | Issues | Time (s) | s / 1k | Peak MB | Notes |
|---:|---:|---:|---:|---:|---|
| 60,000 | 32 | 80.185 | 1.336 | 310.57 | Measured end-to-end (parse + normalize + match + SQLite) |
| 600,000 | ~32 | ~802 (proj.) | ~1.336 | O(N) | Linear projection; streaming fix below makes memory O(1) |

### Matching Time Growth vs. Issue Count (1,000 worst-case similarity misses)

| Issues (same root exception) | Total (s) | ms / lookup |
|---:|---:|---:|
| 50 | 0.0828 | 0.0828 |
| 200 | 0.3544 | 0.3544 |
| 500 | 0.9033 | 0.9033 |

Exact fingerprint hits are `O(1)`; similarity fallback scans scale linearly `O(k)` with the number of existing issues sharing the same root exception.

### Profile Top 5 Functions (`reports-week1.txt`, `cProfile`: 3.85 s total)

| Function | `ncalls` | `cumtime` (s) | % of ingest |
|---|---:|---:|---:|
| `normalizer.normalize_trace` | 5,525 | 2.117 | 55% |
| `normalizer.parse_exception_chain` | 5,525 | 1.568 | 41% |
| `parser.parse_file` / `iter_reports` | 5,599 | 0.930 | 24% |
| `re.Pattern.match` | 989,558 | 0.668 | 17% |
| `normalizer.infer_app_prefix` | 1 | 0.430 | 11% |

### Proposed Optimization for Very Large Files (600k+)

Currently `ingest_file()` buffers all `valid_results` in memory to infer `app_prefix` on the very first import, which drives the 310 MB peak at 60k reports. Inferring `app_prefix` from only the first ~500 valid reports and streaming the remainder directly into SQLite would keep peak memory flat (`O(1)`, a few MB) even for 600k+ report files, without changing grouping behavior.
