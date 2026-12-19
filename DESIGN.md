# Design

## 1. Same issue

**Chose.** Each report is reduced to a signature: the deepest `Caused by:` root exception, its message with changing values replaced (`<UUID>`, `<NUM>`, `<URL>`, `<HEX>`), and the app's own frames with line numbers removed and `$1`/`$2` normalised. The app package is inferred from the data, never hard-coded. A report joins an existing issue by the first rule that matches:

1. Exact fingerprint (root exception, cleaned message, top 5 app frames).
2. `class.method` Jaccard similarity >= 0.5.
3. Same exception and message, with equal method-name sequence (or method Jaccard >= 0.8).
4. A `<UUID>`-gated rule: the exception and message belong to one issue only, the top frame changed, and a caller frame is shared.

**Rejected.** Baseline "exception + top frame" merged unrelated callers (4 false merges). Weighted similarity (crash-site 0.45, message 0.30, rest 0.25) gave 3 false merges. An unrestricted version of rule 4 also gave 3.

**Evidence.** On the 500 labelled reports (37 issues), F1 rose from 0.902 to 0.991 with 0 merges. A synthetic second app (`io.aurora.billing`) also gave 0 merges. Limitation: the sample is small and the 0.5 threshold was tuned on it, so the holdout F1 of 0.999 is not truly unseen.

| Configuration | Issues | F1 | Merges |
|---|---:|---:|---:|
| Baseline | 36 | 0.902 | 4 |
| No similarity matching | 56 | 0.914 | 0 |
| Without message cleaning | 71 | 0.973 | 0 |
| With line numbers | 50 | 0.977 | 0 |
| **Full matcher** | **39** | **0.991** | **0** |

## 2. Importance

**Chose.** Active issues first, ranked by distinct users in the current file, then crashed reports, then total reports in the current file, then cumulative users. Reports without a user count only as reports.

**Rejected.** Cumulative counts, because old bugs would hide new regressions. A weighted score, because its constants are arbitrary and hard to explain.

**Evidence.** In week 2, two issues tied at 262 users; the tie broke on crashes (273 vs 0). Limitation: ranking covers the latest file, not a rolling window.

## 3. Identity

**Chose.** Permanent monotonic IDs (`ISS-0001`...) stored in SQLite. When a release moves or renames code, a report tries the four rules above. A match attaches the new fingerprint to the existing issue and keeps its ID and first-seen title.

**Rejected.** Content-hash IDs (they change when a refactor changes the fingerprint) and retroactive merging (it would rewrite old IDs).

**Evidence.** `ISS-0042` (`DraftRepository.persistDraft`, release 4.3.0) merged into `ISS-0007` (`DraftStore.autosave`, releases 4.1.0 and 4.2.0): one issue, 967 reports over four weeks. With 40% of reports renamed, F1 rose from 0.69 to 0.94 (all classes), 0.80 to 0.97 (moved method) and 0.76 to 0.95 (one class), with 0 merges. Limitation: a single renamed method barely improves (0.80 to 0.81), and a rename with a non-unique message is not caught.

## 4. Scale

**Chose.** Only the first 500 valid reports are held in memory (to infer the app package); the rest stream into SQLite in one transaction.

**Rejected.** Buffering the whole file, which used memory proportional to file size.

**Evidence.** At 60,000 reports, peak traced memory fell from 310.6 MB to 5.2 MB (1.55 s per 1,000 reports). At 1,000x (about 6 million reports a week) the *projected* time is about 9,300 s (2.6 hours). What breaks first is CPU time in trace normalisation (55% of a profiled week-1 import) and database size, since every full stack trace is stored. Fixes: parallel parsing, storing trimmed traces, and an index from root exception to candidate issues so similarity scans stay small.