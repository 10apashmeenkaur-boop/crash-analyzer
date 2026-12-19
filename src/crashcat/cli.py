"""Command-line interface for crashcat."""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from crashcat import __version__
from crashcat.fingerprint import short_frame_name
from crashcat.normalizer import normalize_trace
from crashcat.ranking import RankedIssue, rank_issues
from crashcat.repository import CrashRepository
from crashcat.status import compute_statuses

DEFAULT_DB = Path("crashcat.db")
DEFAULT_ISSUE_LIMIT = 20
MAX_STACK_LINES = 40
_STATUS_ORDER = ("new", "ongoing", "back", "quiet")


def _short_date(ts: str) -> str:
    """Shorten an ISO-8601 timestamp to YYYY-MM-DD for compact table columns."""
    return ts[:10] if len(ts) >= 10 else ts


def _format_status_counts(ranked: Sequence[RankedIssue]) -> str:
    counts = Counter(item.status for item in ranked)
    parts = [f"{name}={counts.get(name, 0)}" for name in _STATUS_ORDER]
    return "Status counts: " + ", ".join(parts)


def _format_ranked_table(
    ranked: Sequence[RankedIssue],
    *,
    show_all: bool = False,
) -> str:
    total = len(ranked)
    if total == 0:
        return "No issues in database."

    shown = ranked if show_all else ranked[:DEFAULT_ISSUE_LIMIT]

    rows: list[tuple[str, ...]] = []
    for idx, item in enumerate(shown, start=1):
        releases = ",".join(item.releases)
        rows.append(
            (
                str(idx),
                item.issue_id,
                item.status,
                str(item.current_users),
                str(item.total_users),
                str(item.total_reports),
                _short_date(item.first_seen),
                _short_date(item.last_seen),
                releases,
                item.title,
            )
        )

    headers = (
        "RANK",
        "ISSUE",
        "STATUS",
        "CUR_USERS",
        "TOT_USERS",
        "REPORTS",
        "FIRST",
        "LAST",
        "RELEASES",
        "TITLE",
    )

    # Size all columns EXCEPT the last (title), so long titles never squeeze others.
    fixed_widths = [
        max(len(headers[col]), max(len(row[col]) for row in rows))
        for col in range(len(headers) - 1)
    ]

    def fmt_row(cols: tuple[str, ...]) -> str:
        prefix = "  ".join(cols[i].ljust(fixed_widths[i]) for i in range(len(fixed_widths)))
        return f"{prefix}  {cols[-1]}"

    lines = [fmt_row(headers)]
    sep = "  ".join("-" * w for w in fixed_widths) + "  " + ("-" * len(headers[-1]))
    lines.append(sep)
    for row in rows:
        lines.append(fmt_row(row))

    lines.append("")
    if len(shown) < total:
        lines.append(f"Showing top {len(shown)} of {total} issues (use --all to show all).")
    else:
        lines.append(f"Showing all {total} issues.")
    return "\n".join(lines)


def _release_sort_key(release: str) -> tuple[int, ...]:
    """Parse dotted numeric releases like ``4.10.0`` so they sort numerically."""
    parts = []
    for token in release.split("."):
        digits = "".join(ch for ch in token if ch.isdigit())
        if not digits:
            return ()
        parts.append(int(digits))
    return tuple(parts)


def _format_issue_detail(
    repo: CrashRepository,
    issue_id: str,
) -> str | None:
    statuses = compute_statuses(repo.conn)
    ranked_map = {item.issue_id: item for item in rank_issues(repo.conn)}
    item = ranked_map.get(issue_id)
    if item is None:
        return None

    # Pick example stack trace from the most recent release; ties -> latest report time.
    candidates = repo.conn.execute(
        "SELECT report_id, release, time, stack_trace FROM reports WHERE issue_id = ?",
        (issue_id,),
    ).fetchall()
    sample_row = (
        max(
            candidates,
            key=lambda r: (
                _release_sort_key(str(r["release"])),
                str(r["release"]),
                str(r["time"]),
                str(r["report_id"]),
            ),
        )
        if candidates
        else None
    )

    latest_crash_site = "-"
    if sample_row is not None:
        app_prefix = repo.get_meta("app_prefix")
        trace = normalize_trace(str(sample_row["stack_trace"]), app_prefix=app_prefix)
        frames = trace.app_frames if trace.app_frames else trace.framework_frames
        if frames:
            latest_crash_site = short_frame_name(frames[0])

    lines = [
        f"Issue:             {item.issue_id}",
        f"Title:             {item.title}",
        f"Latest crash site: {latest_crash_site}",
        f"Status:            {statuses.get(issue_id, item.status)}",
        f"Reports:           {item.total_reports} (current file: {item.current_reports})",
        f"Users:             {item.total_users} (current file: {item.current_users})",
        f"Releases:          {', '.join(item.releases) if item.releases else '-'}",
        f"First:             {item.first_seen}",
        f"Last:              {item.last_seen}",
    ]

    if sample_row is not None:
        trace_lines = str(sample_row["stack_trace"]).splitlines()
        lines.append("")
        lines.append(
            f"Example stack trace ({sample_row['report_id']}, "
            f"release {sample_row['release']}, {sample_row['time']}):"
        )
        if len(trace_lines) > MAX_STACK_LINES:
            lines.extend(trace_lines[:MAX_STACK_LINES])
            cut = len(trace_lines) - MAX_STACK_LINES
            lines.append(f"... ({cut} more line{'s' if cut != 1 else ''} cut)")
        else:
            lines.extend(trace_lines)

    return "\n".join(lines)


def _cmd_import(args: argparse.Namespace) -> int:
    file_path = Path(args.file)
    if not file_path.exists():
        print(f"Error: file not found: {file_path}", file=sys.stderr)
        return 1
    if not file_path.is_file():
        print(f"Error: not a file: {file_path}", file=sys.stderr)
        return 1

    with CrashRepository(args.db) as repo:
        issues_before = repo.count_issues()
        try:
            summary = repo.ingest_file(file_path)
        except OSError as exc:
            print(f"Error: could not read file {file_path}: {exc}", file=sys.stderr)
            return 1
        new_issues = summary.total_issues - issues_before
        ranked = rank_issues(repo.conn)

    print(f"Import #{summary.import_seq}: {summary.file_path}")
    print(
        f"Summary: added={summary.added:,}, duplicates={summary.duplicates:,}, "
        f"invalid={summary.invalid:,}, new_issues={new_issues}"
    )

    if summary.added == 0 and summary.duplicates > 0 and summary.invalid == 0:
        print("All valid reports were duplicates; nothing was added and statuses did not change.")
    elif summary.added == 0 and summary.duplicates > 0:
        print(
            "No new valid reports were added (all valid reports were duplicates); "
            "statuses did not change."
        )
    elif summary.added == 0 and summary.duplicates == 0 and summary.invalid == 0:
        print("File was empty (no reports found); nothing changed.")
    elif summary.added == 0:
        print("No valid reports were added; statuses did not change.")

    if not ranked:
        print("No issues in database yet.")
        return 0

    print(_format_status_counts(ranked))
    print("")
    print(_format_ranked_table(ranked, show_all=args.all))
    return 0


def _cmd_issues(args: argparse.Namespace) -> int:
    with CrashRepository(args.db) as repo:
        ranked = rank_issues(repo.conn)

    if not ranked:
        print("No issues in database yet. Run: crashcat import <file>")
        return 0

    print(_format_status_counts(ranked))
    print("")
    print(_format_ranked_table(ranked, show_all=args.all))
    return 0


def _cmd_show(args: argparse.Namespace) -> int:
    with CrashRepository(args.db) as repo:
        if repo.count_issues() == 0:
            print("Error: database is empty. Run: crashcat import <file>", file=sys.stderr)
            return 1
        detail = _format_issue_detail(repo, args.issue_id)

    if detail is None:
        print(f"Error: unknown issue ID: {args.issue_id}", file=sys.stderr)
        return 1

    print(detail)
    return 0


def _cmd_reports(args: argparse.Namespace) -> int:
    if args.limit is not None and args.limit <= 0:
        print("Error: --limit must be a positive integer.", file=sys.stderr)
        return 1

    with CrashRepository(args.db) as repo:
        if repo.count_issues() == 0:
            print("Error: database is empty. Run: crashcat import <file>", file=sys.stderr)
            return 1

        exists = repo.conn.execute(
            "SELECT 1 FROM issues WHERE issue_id = ?",
            (args.issue_id,),
        ).fetchone()
        if exists is None:
            print(f"Error: unknown issue ID: {args.issue_id}", file=sys.stderr)
            return 1

        total_row = repo.conn.execute(
            "SELECT COUNT(*) AS cnt FROM reports WHERE issue_id = ?",
            (args.issue_id,),
        ).fetchone()
        total_reports = int(total_row["cnt"]) if total_row else 0

        if args.limit is not None:
            rows = repo.conn.execute(
                "SELECT report_id, time, release, user_id, crashed FROM reports "
                "WHERE issue_id = ? ORDER BY time ASC, report_id ASC LIMIT ?",
                (args.issue_id, args.limit),
            ).fetchall()
        else:
            rows = repo.conn.execute(
                "SELECT report_id, time, release, user_id, crashed FROM reports "
                "WHERE issue_id = ? ORDER BY time ASC, report_id ASC",
                (args.issue_id,),
            ).fetchall()

    headers = ("REPORT_ID", "TIME", "RELEASE", "USER", "CRASHED")
    table_rows = [
        (
            str(r["report_id"]),
            str(r["time"]),
            str(r["release"]),
            str(r["user_id"]) if r["user_id"] is not None else "-",
            "yes" if int(r["crashed"]) == 1 else "no",
        )
        for r in rows
    ]
    widths = [
        max(len(headers[i]), max((len(tr[i]) for tr in table_rows), default=0))
        for i in range(len(headers))
    ]

    print(f"Reports for {args.issue_id}:")
    print("  ".join(headers[i].ljust(widths[i]) for i in range(len(headers))))
    print("  ".join("-" * widths[i] for i in range(len(headers))))
    for tr in table_rows:
        print("  ".join(tr[i].ljust(widths[i]) for i in range(len(headers))))
    print("")
    if len(table_rows) < total_reports:
        print(f"Showing {len(table_rows)} of {total_reports} reports.")
    else:
        print(f"Showing all {total_reports} reports.")
    return 0


def _cmd_reset(args: argparse.Namespace) -> int:
    with CrashRepository(args.db) as repo:
        repo.reset()
    print(f"Database reset: {args.db}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="crashcat",
        description="Parse, store, and categorise crash reports.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB,
        help="Path to SQLite database (default: crashcat.db).",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Re-raise unexpected exceptions with full traceback.",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    p_import = subparsers.add_parser("import", help="Import and group a crash report file.")
    p_import.add_argument("file", help="Path to crash report file.")
    p_import.add_argument("--all", action="store_true", help="Show all issues instead of top 20.")
    p_import.set_defaults(func=_cmd_import)

    p_issues = subparsers.add_parser("issues", help="Show ranked issues for the latest import.")
    p_issues.add_argument("--all", action="store_true", help="Show all issues instead of top 20.")
    p_issues.set_defaults(func=_cmd_issues)

    p_show = subparsers.add_parser("show", help="Show details and sample stack trace for an issue.")
    p_show.add_argument("issue_id", help="Permanent issue ID (e.g. ISS-0001).")
    p_show.set_defaults(func=_cmd_show)

    p_reports = subparsers.add_parser("reports", help="List reports belonging to an issue.")
    p_reports.add_argument("issue_id", help="Permanent issue ID (e.g. ISS-0001).")
    p_reports.add_argument("--limit", type=int, default=None, help="Maximum number of reports to show.")
    p_reports.set_defaults(func=_cmd_reports)

    p_reset = subparsers.add_parser("reset", help="Clear all stored crash data.")
    p_reset.set_defaults(func=_cmd_reset)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except Exception as exc:
        if args.debug:
            raise
        print(f"error: {exc}", file=sys.stderr)
        return 1
