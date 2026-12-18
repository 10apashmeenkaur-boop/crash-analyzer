"""SQL-backed cumulative totals and issue ranking."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from crashcat.status import IssueStatus, _active_import_seqs, compute_statuses


@dataclass(frozen=True)
class RankedIssue:
    """Issue summary combining current-file metrics, cumulative SQL totals, and status."""

    issue_id: str
    title: str
    status: IssueStatus
    current_users: int
    current_crashed: int
    current_reports: int
    total_users: int
    total_crashed: int
    total_reports: int
    releases: tuple[str, ...]
    first_seen: str
    last_seen: str


def rank_issues(
    conn: sqlite3.Connection,
    *,
    as_of_import_seq: int | None = None,
) -> list[RankedIssue]:
    """Return all issues known as of ``as_of_import_seq``, ranked by impact.

    Order:
    1. Non-quiet issues before quiet issues.
    2. Distinct non-null users in the current active file (DESC).
    3. Crashed reports in the current active file (DESC).
    4. Total reports in the current active file (DESC).
    5. Cumulative distinct non-null users across all files up to now (DESC).
    6. Issue ID (ASC) for deterministic ties.
    """
    active = _active_import_seqs(conn, up_to_seq=as_of_import_seq)
    if not active:
        return []

    current_seq = active[-1]
    statuses = compute_statuses(conn, as_of_import_seq=current_seq)

    rows = conn.execute(
        """
        SELECT
            i.issue_id,
            i.title,
            COUNT(DISTINCT CASE WHEN r.import_seq = :curr AND r.user_id IS NOT NULL THEN r.user_id END) AS current_users,
            SUM(CASE WHEN r.import_seq = :curr AND r.crashed = 1 THEN 1 ELSE 0 END) AS current_crashed,
            SUM(CASE WHEN r.import_seq = :curr THEN 1 ELSE 0 END) AS current_reports,
            COUNT(DISTINCT CASE WHEN r.user_id IS NOT NULL THEN r.user_id END) AS total_users,
            SUM(CASE WHEN r.crashed = 1 THEN 1 ELSE 0 END) AS total_crashed,
            COUNT(*) AS total_reports,
            GROUP_CONCAT(DISTINCT r.release) AS releases_csv,
            MIN(r.time) AS first_seen,
            MAX(r.time) AS last_seen
        FROM issues i
        JOIN reports r ON r.issue_id = i.issue_id
        WHERE r.import_seq <= :curr
        GROUP BY i.issue_id, i.title
        """,
        {"curr": current_seq},
    ).fetchall()

    ranked: list[RankedIssue] = []
    for row in rows:
        issue_id = str(row["issue_id"])
        status = statuses.get(issue_id, "quiet")
        releases_csv = str(row["releases_csv"] or "")
        releases = tuple(sorted(x for x in releases_csv.split(",") if x))
        ranked.append(
            RankedIssue(
                issue_id=issue_id,
                title=str(row["title"]),
                status=status,
                current_users=int(row["current_users"] or 0),
                current_crashed=int(row["current_crashed"] or 0),
                current_reports=int(row["current_reports"] or 0),
                total_users=int(row["total_users"] or 0),
                total_crashed=int(row["total_crashed"] or 0),
                total_reports=int(row["total_reports"] or 0),
                releases=releases,
                first_seen=str(row["first_seen"]),
                last_seen=str(row["last_seen"]),
            )
        )

    ranked.sort(
        key=lambda x: (
            1 if x.status == "quiet" else 0,
            -x.current_users,
            -x.current_crashed,
            -x.current_reports,
            -x.total_users,
            x.issue_id,
        )
    )
    return ranked
