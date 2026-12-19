# Design

## 1. Same issue

**Chose.** Reports reduce to their deepest `Caused by:` root cause (ignoring `Suppressed:`), a cleaned message with volatile tokens replaced (`<URL>`, `<UUID>`, `<PATH>`, `<HEX>`, `#<HEX>`, `{<HEX>`, `@<HEX>`, `'<STR>'`, `"<STR>"`, `<NUM>`), and normalized app frames (no line numbers, `$1`/`$2` → `$N`, repeating cycles collapsed). The app prefix is inferred from the first 500 valid reports. Matching checks:

1. Exact SHA-256 fingerprint (root exception, cleaned message, top 5 app frames).
2. Jaccard similarity over `class.method` app frames (`SIMILARITY_THRESHOLD = 0.5`).
3. Same exception and message with equal method-name sequence or method Jaccard `>= 0.8`.
4. `<UUID>`-gated fallback: one existing issue for that exception+message, changed top frame, and shared caller frame.

**Rejected.** Baseline `exception + top frame` merged unrelated callers and split on framework frames. Weighted similarity (`0.45` crash-site + `0.30` message + `0.25` rest) added 3 merges (`F1 0.9290` at `0.5`, `0.9050` at `0.6`). An unrestricted specific-message fallback caused 3 false merges on generic helper frames.

**Evidence.** On `data/labelled-sample.txt` (500 reports, 37 issues), F1 rose from `0.9021` to `0.9911` with 0 merges (at `0.5`; `0.4` had 1 merge, `0.6` gave `0.9888`), and synthetic `io.aurora.billing` achieved 0 merges (`F1 >= 0.99`). Limitation: the sample is small and `0.5` was tuned on it (holdout `F1 0.9994` is not truly unseen).

| Configuration | Issues | F1 | ARI | Merges |
|---|---:|---:|---:|---:|
| Baseline (`exception + top frame`) | 36 | 0.9021 | 0.8966 | 4 |
| Without similarity matching | 56 | 0.9139 | 0.9093 | 0 |
| Without message cleaning | 71 | 0.9728 | 0.9712 | 0 |
| With line numbers | 50 | 0.9770 | 0.9757 | 0 |
| Full `crashcat` matcher | 39 | 0.9911 | 0.9906 | 0 |

| Perturbation (40% of reports) | OFF F1 | ON F1 | Merges |
|---|---:|---:|---:|
| All app classes renamed | 0.6936 | 0.9418 | 0 |
| Move 1 method | 0.8018 | 0.9650 | 0 |
| Rename 1 class | 0.7644 | 0.9463 | 0 |
| Rename 1 method | 0.8018 | 0.8080 | 0 |

## 2. Importance

**Chose.** Active issues precede `quiet` issues, ordered by: (1) current-file distinct non-null users, (2) current-file crashed reports, (3) current-file reports, (4) cumulative distinct users, and (5) `issue_id`. Missing users count toward reports and crashes only.

**Rejected.** Cumulative counts let old bugs hide new regressions. Weighted scores rely on arbitrary constants that are hard to explain.

**Evidence.** Week 2's 262-user tie resolved via crashes (`ISS-0034`: 273 crashed vs. `ISS-0007`: 0). Limitation: ranking reflects the latest import window, not rolling calendar days.

## 3. Identity

**Chose.** Issues get permanent monotonic IDs (`ISS-0001`, …) in SQLite. When a new release moves or renames code, reports try (1) exact fingerprint, (2) `class.method` Jaccard `0.5`, (3) method-name fallback, and (4) `<UUID>`-gated rule; a match attaches the new fingerprint variant to the existing issue (`idx_fingerprints_issue_id`) without changing its ID or first-seen title, while `crashcat show` pulls the latest release's trace.

**Rejected.** Content-hash IDs break when refactors shift fingerprints. Retroactive merging rewrites historical IDs.

**Evidence.** Real-data `ISS-0007` (week 1, `4.1.0`: 109, `4.2.0`: 116; week 2, `4.2.0`: 126) absorbed refactored `ISS-0042` (`DraftRepository.persistDraft`, `$2`, week 2 `4.3.0`: 149; week 3 `4.3.0`: 100, `4.4.0`: 120; week 4 `4.4.0`: 247) into 967 total reports. Limitation: a rename with a non-unique message is not caught.

## 4. Scale

**Chose.** `ingest_file()` buffers only the first 500 valid reports to infer `app_prefix`, then streams remaining reports into SQLite inside one transaction.

**Rejected.** Buffering every valid report before inserting caused `O(N)` peak traced memory.

**Evidence.** Streaming cut 60,000-report peak traced memory 59× (`310.57 MB` → `5.23 MB`, `93.149 s`, `1.552 s/1k`); best weekly run was `1.091 s/1k` (`reports-week2.txt`). At 1,000× (~6,000,000 reports/week), runtime is *projected* at `~9,312 s` (~2.6 hours at `1.552 s/1k`). Limitation: normalization CPU time (`normalize_trace` led `cProfile` at `2.117 s` of `3.85 s`) and database size from storing full stack traces and every report row break first; fixes are parallel parsing, storing trimmed traces, and an index from root exception to candidate issues.

| 60,000 reports | Time (s) | s/1k | Peak traced MB |
|---|---:|---:|---:|
| Before streaming | 80.185 | 1.336 | 310.57 |
| After streaming | 93.149 | 1.552 | 5.23 |
