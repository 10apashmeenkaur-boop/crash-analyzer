"""End-to-end integrity checks after importing weeks 1 to 4 in order.

Usage:
    python eval/integrity_check.py
"""

from __future__ import annotations

import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from crashcat.ranking import rank_issues
from crashcat.repository import CrashRepository
from crashcat.status import compute_statuses

WEEKS = [
    "reports-week1.txt",
    "reports-week2.txt",
    "reports-week3.txt",
    "reports-week4.txt",
]


def _count_headers(path: Path) -> int:
    count = 0
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.startswith("=== report"):
                count += 1
    return count


def main() -> int:
    data_dir = ROOT / "data"
    tmp_dir = Path(tempfile.mkdtemp(prefix="crashcat_integrity_"))
    db_path = tmp_dir / "integrity.db"

    all_passed = True

    def report(idx: int, name: str, ok: bool, detail: str) -> None:
        nonlocal all_passed
        status = "PASS" if ok else "FAIL"
        if not ok:
            all_passed = False
        print(f"[{status}] Check {idx}: {name} -- {detail}")

    with CrashRepository(db_path) as repo:
        repo.reset()

        summaries = []
        header_counts = []
        for fname in WEEKS:
            fpath = data_dir / fname
            header_counts.append(_count_headers(fpath))
            summaries.append(repo.ingest_file(fpath))

        # Check 1: Every stored report belongs to exactly one issue, no duplicate report IDs.
        dup_id_row = repo.conn.execute(
            "SELECT COUNT(*) AS cnt FROM ("
            "  SELECT report_id FROM reports GROUP BY report_id HAVING COUNT(*) > 1"
            ")"
        ).fetchone()
        dup_report_ids = int(dup_id_row["cnt"])
        orphan_row = repo.conn.execute(
            "SELECT COUNT(*) AS cnt FROM reports r "
            "LEFT JOIN issues i ON i.issue_id = r.issue_id "
            "WHERE i.issue_id IS NULL"
        ).fetchone()
        orphan_reports = int(orphan_row["cnt"])
        report(
            1,
            "One issue per report, unique report IDs",
            dup_report_ids == 0 and orphan_reports == 0,
            f"duplicate_report_ids={dup_report_ids}, orphan_reports={orphan_reports}",
        )

        # Check 2: Sum of per-issue report counts == total added == rows in reports table.
        total_added = sum(s.added for s in summaries)
        ranked_w4 = rank_issues(repo.conn)
        sum_per_issue = sum(item.total_reports for item in ranked_w4)
        rows_in_reports = int(
            repo.conn.execute("SELECT COUNT(*) AS cnt FROM reports").fetchone()["cnt"]
        )
        report(
            2,
            "Report count consistency",
            sum_per_issue == total_added == rows_in_reports == 24410,
            f"sum_per_issue={sum_per_issue}, total_added={total_added}, reports_rows={rows_in_reports}",
        )

        # Check 3: Per week, added + duplicates + invalid == "=== report" header count.
        wk_parts = []
        wk_ok = True
        for fname, s, hcnt in zip(WEEKS, summaries, header_counts):
            total = s.added + s.duplicates + s.invalid
            if total != hcnt:
                wk_ok = False
            wk_parts.append(f"{fname}: {s.added}+{s.duplicates}+{s.invalid}={total} (headers={hcnt})")
        report(3, "Per-week header totals match", wk_ok, "; ".join(wk_parts))

        # Check 4: first_seen <= last_seen, users <= reports, releases subset of actual releases.
        c4_bad = 0
        for item in ranked_w4:
            if item.first_seen > item.last_seen:
                c4_bad += 1
            if item.total_users > item.total_reports:
                c4_bad += 1
            actual_rels = {
                str(r["release"])
                for r in repo.conn.execute(
                    "SELECT DISTINCT release FROM reports WHERE issue_id = ?",
                    (item.issue_id,),
                ).fetchall()
            }
            if set(item.releases) != actual_rels:
                c4_bad += 1
        report(
            4,
            "Issue dates, user<=report bounds, release sets",
            c4_bad == 0,
            f"issues_checked={len(ranked_w4)}, violations={c4_bad}",
        )

        # Check 5: Every issue has >= 1 report; status counts sum to total issues.
        empty_issues = len(
            repo.conn.execute(
                "SELECT i.issue_id FROM issues i "
                "LEFT JOIN reports r ON r.issue_id = i.issue_id "
                "GROUP BY i.issue_id HAVING COUNT(r.report_id) = 0"
            ).fetchall()
        )
        statuses_w4 = compute_statuses(repo.conn)
        status_counts = dict(sorted(Counter(statuses_w4.values()).items()))
        total_issues = repo.count_issues()
        status_sum = sum(status_counts.values())
        report(
            5,
            "Non-empty issues and status sum equals total",
            empty_issues == 0 and status_sum == total_issues,
            f"empty_issues={empty_issues}, status_sum={status_sum}, total_issues={total_issues}, counts={status_counts}",
        )

        # Check 6: Re-import of week 4 adds 0 reports and changes no status.
        reimport = repo.ingest_file(data_dir / WEEKS[-1])
        statuses_after_reimport = compute_statuses(repo.conn)
        report(
            6,
            "Re-import week 4 is a no-op",
            reimport.added == 0 and statuses_after_reimport == statuses_w4,
            f"added={reimport.added}, duplicates={reimport.duplicates}, invalid={reimport.invalid}, statuses_unchanged={statuses_after_reimport == statuses_w4}",
        )

        snapshot_before_close = {
            item.issue_id: item.total_reports for item in rank_issues(repo.conn)
        }

    # Check 7: Close and reopen DB; issue IDs and counts unchanged.
    with CrashRepository(db_path) as reopened:
        ranked_reopened = rank_issues(reopened.conn)
        snapshot_after_reopen = {item.issue_id: item.total_reports for item in ranked_reopened}
        report(
            7,
            "Close and reopen preserves IDs and counts",
            snapshot_before_close == snapshot_after_reopen,
            f"issues_before={len(snapshot_before_close)}, issues_after={len(snapshot_after_reopen)}, identical={snapshot_before_close == snapshot_after_reopen}",
        )

        # Check 8: Top 10 non-increasing by current-file distinct users (quiet issues last).
        top10 = ranked_reopened[:10]
        active_top10 = [item for item in top10 if item.status != "quiet"]
        quiet_indices = [i for i, item in enumerate(ranked_reopened) if item.status == "quiet"]
        active_indices = [i for i, item in enumerate(ranked_reopened) if item.status != "quiet"]
        quiet_last = (not quiet_indices) or (max(active_indices) < min(quiet_indices))
        non_increasing = all(
            active_top10[i].current_users >= active_top10[i + 1].current_users
            for i in range(len(active_top10) - 1)
        )
        top10_users = [item.current_users for item in active_top10]
        report(
            8,
            "Top 10 ranking order and quiet issues last",
            non_increasing and quiet_last,
            f"top10_cur_users={top10_users}, quiet_last={quiet_last}",
        )

    print(f"\nOverall: {'PASS' if all_passed else 'FAIL'}")
    return 0 if all_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
