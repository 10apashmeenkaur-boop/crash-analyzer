# Design

## 1. Same issue

**Chose.** Each report is reduced to a signature: the deepest `Caused by:` root exception, its message with changing values replaced (`<UUID>`, `<NUM>`, `<URL>`, `<HEX>`), and the app's own frames with line numbers removed and `$1`/`$2` normalised. The app package is inferred from the data, never hard-coded. A report joins an existing issue by the first rule that matches:

1. Exact fingerprint (root exception, cleaned message, top 5 app frames).
2. `class.method` Jaccard similarity >= 0.5.
3. Same exception and non-empty message, with equal method-name sequence (or method Jaccard >= 0.8).
4. A `<UUID>`-gated rule: the exception and message belong to one issue only, the top frame changed, and a caller frame is shared.

If no rule matches, the report starts a new issue.

**Rejected.** Baseline "exception + top frame" merged unrelated callers (4 false merges). Weighted similarity (crash-site 0.45, message 0.30, rest 0.25) gave 3 false merges. An unrestricted version of rule 4 also gave 3. Rule 3 without the non-empty-message condition merged two unrelated no-message errors in an adversarial test; the condition fixed it at a small recall cost.

**Evidence.** On the 500 labelled reports (37 issues), F1 rose from 0.902 to 0.991 with 0 merges. Renaming every app class and package, and shuffling report order, left F1 and the weekly issue counts (39, 42, 43, 43) unchanged. Limitations: the sample is small and the 0.5 threshold was tuned on it, so the holdout F1 of 0.999 is not truly unseen; two different bugs with a generic message and shared callers can still merge.

| Configuration | Issues | F1 | Merges |
|---|---:|---:|---:|
| Baseline | 36 | 0.902 | 4 |
| No similarity matching | 56 | 0.914 | 0 |
| Without message cleaning | 71 | 0.973 | 0 |
| With line numbers | 50 | 0.977 | 0 |
| **Full matcher** | **39** | **0.991** | **0** |

## 2. Importance

**Chose.** Active issues first, ranked by distinct users in the current file, then crashed reports, then total reports in the current file, then cumulative users. Reports without a user count only as reports. Statuses (new, ongoing, back, quiet) depend only on which files held at least one valid, non-duplicate report for the issue.

**Rejected.** Cumulative counts, because old bugs would hide new regressions. A weighted score, because its constants are arbitrary and hard to explain.

**Evidence.** In week 2, two issues tied at 262 users; the tie broke on crashes (273 vs 0). Limitation: ranking covers the latest file, not a rolling window.

## 3. Identity

**Chose.** Permanent monotonic IDs (`ISS-0001`...) stored in SQLite. When a release moves or renames code, a report tries the four rules above. A match attaches the new fingerprint to the existing issue and keeps its ID and first-seen title.

**Rejected.** Content-hash IDs (they change when a refactor changes the fingerprint) and retroactive merging (it would rewrite old IDs).

**Evidence.** `ISS-0042` (`DraftRepository.persistDraft`, release 4.3.0) merged into `ISS-0007` (`DraftStore.autosave`, releases 4.1.0 and 4.2.0): one issue, 967 reports over four weeks. With 40% of reports renamed, F1 rose from 0.69 to 0.94 (all classes), 0.80 to 0.96 (moved method) and 0.76 to 0.94 (one class), with 0 merges. Limitation: a single renamed method barely improves (0.80 to 0.81), and a rename with a non-unique message is not caught.

## 4. Scale

**Chose.** Reports stream into SQLite in one transaction. Only the first 500 valid reports are held in memory (to infer the app package), and duplicate IDs are checked against the database's primary key instead of a Python set.

**Rejected.** Holding every seen report ID in memory, which made memory grow with the total number of reports.

**Evidence.** `eval/benchmark.py --n 100000` imports 100,000 synthetic reports in 34.5 s (0.35 s per 1,000) with 2.4 MB peak traced memory and a 55 MB database. At 1,000x (about 6 million reports a week) the *projected* time is about 2,070 s (35 minutes) on one core, and the database would grow by about 3.3 GB a week, because every full stack trace is stored. What breaks first is therefore time and disk, not memory; trace normalisation also dominated a profiled week-1 import. Fixes: parallel parsing, storing trimmed traces, batching the duplicate checks, and an index from root exception to candidate issues so similarity scans stay small. The synthetic benchmark has only 6 issues, so scan cost with thousands of issues is not covered by this measurement.