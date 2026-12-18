"""Issue lifecycle status calculation from SQLite import history."""

from __future__ import annotations

import sqlite3
from typing import Literal

IssueStatus = Literal["new", "ongoing", "back", "quiet"]


def _active_import_seqs(conn: sqlite3.Connection, up_to_seq: int | None = None) -> list[int]:
    """Return import_seq values (in processing order) that added >= 1 valid report."""
    if up_to_seq is None:
        rows = conn.execute(
            "SELECT import_seq FROM imports WHERE valid_count > 0 ORDER BY import_seq ASC"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT import_seq FROM imports WHERE valid_count > 0 AND import_seq <= ? "
            "ORDER BY import_seq ASC",
            (up_to_seq,),
        ).fetchall()
    return [int(row["import_seq"]) for row in rows]


def _issues_in_import(conn: sqlite3.Connection, import_seq: int) -> set[str]:
    rows = conn.execute(
        "SELECT DISTINCT issue_id FROM reports WHERE import_seq = ?",
        (import_seq,),
    ).fetchall()
    return {str(row["issue_id"]) for row in rows}


def _issues_before_import(conn: sqlite3.Connection, before_seq: int) -> set[str]:
    rows = conn.execute(
        "SELECT DISTINCT issue_id FROM reports WHERE import_seq < ?",
        (before_seq,),
    ).fetchall()
    return {str(row["issue_id"]) for row in rows}


def compute_statuses(
    conn: sqlite3.Connection,
    *,
    as_of_import_seq: int | None = None,
) -> dict[str, IssueStatus]:
    """Compute status for every issue known as of ``as_of_import_seq``.

    Re-importing a file with zero new valid reports (or an empty file) does not
    advance the active window, so statuses stay unchanged.
    """
    active = _active_import_seqs(conn, up_to_seq=as_of_import_seq)
    if not active:
        return {}

    current_seq = active[-1]
    prev_seq = active[-2] if len(active) >= 2 else None

    current_issues = _issues_in_import(conn, current_seq)
    prev_issues = _issues_in_import(conn, prev_seq) if prev_seq is not None else set()
    older_issues = _issues_before_import(conn, prev_seq) if prev_seq is not None else set()
    seen_before = prev_issues | older_issues

    statuses: dict[str, IssueStatus] = {}
    for issue_id in sorted(current_issues | seen_before):
        in_curr = issue_id in current_issues
        in_prev = issue_id in prev_issues
        in_older = issue_id in older_issues
        if in_curr and not seen_before.__contains__(issue_id):
            statuses[issue_id] = "new"
        elif in_curr and in_prev:
            statuses[issue_id] = "ongoing"
        elif in_curr and in_older:
            statuses[issue_id] = "back"
        else:
            statuses[issue_id] = "quiet"
    return statuses
