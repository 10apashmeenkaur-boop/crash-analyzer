"""SQLite storage layer for crash reports, issues, fingerprints, and imports."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from crashcat.fingerprint import compute_fingerprint
from crashcat.matcher import Issue, IssueMatcher
from crashcat.normalizer import infer_app_prefix, normalize_trace
from crashcat.parser import parse_file

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS imports (
    import_seq INTEGER PRIMARY KEY AUTOINCREMENT,
    file_path TEXT NOT NULL,
    imported_at TEXT NOT NULL,
    valid_count INTEGER NOT NULL DEFAULT 0,
    duplicate_count INTEGER NOT NULL DEFAULT 0,
    invalid_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS issues (
    issue_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    root_exception TEXT NOT NULL,
    cleaned_message TEXT NOT NULL,
    app_frames_json TEXT NOT NULL,
    created_at_import INTEGER NOT NULL REFERENCES imports(import_seq)
);

CREATE TABLE IF NOT EXISTS fingerprints (
    fingerprint TEXT PRIMARY KEY,
    issue_id TEXT NOT NULL REFERENCES issues(issue_id)
);

CREATE INDEX IF NOT EXISTS idx_fingerprints_issue_id
    ON fingerprints(issue_id);

CREATE TABLE IF NOT EXISTS reports (
    report_id TEXT PRIMARY KEY,
    import_seq INTEGER NOT NULL REFERENCES imports(import_seq),
    issue_id TEXT NOT NULL REFERENCES issues(issue_id),
    time TEXT NOT NULL,
    release TEXT NOT NULL,
    user_id TEXT,
    device TEXT NOT NULL,
    crashed INTEGER NOT NULL,
    fingerprint TEXT NOT NULL,
    stack_trace TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_reports_issue_id
    ON reports(issue_id);

CREATE INDEX IF NOT EXISTS idx_reports_import_seq
    ON reports(import_seq);
"""


@dataclass(frozen=True)
class ImportSummary:
    """Summary of ingesting a single report file."""

    import_seq: int
    file_path: str
    added: int
    duplicates: int
    invalid: int
    total_issues: int


class CrashRepository:
    """SQLite-backed store with stable issue IDs across imports and restarts."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON;")
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> CrashRepository:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def reset(self) -> None:
        """Delete all stored reports, fingerprints, issues, imports, and metadata."""
        with self.conn:
            self.conn.execute("DELETE FROM reports")
            self.conn.execute("DELETE FROM fingerprints")
            self.conn.execute("DELETE FROM issues")
            self.conn.execute("DELETE FROM imports")
            self.conn.execute("DELETE FROM meta")
            self.conn.execute(
                "DELETE FROM sqlite_sequence WHERE name IN ('imports')"
            )

    def get_meta(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else None

    def set_meta(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def load_seen_ids(self) -> set[str]:
        rows = self.conn.execute("SELECT report_id FROM reports").fetchall()
        return {str(row["report_id"]) for row in rows}

    def load_matcher(self) -> IssueMatcher:
        """Restore an ``IssueMatcher`` with all persisted issues and fingerprints."""
        matcher = IssueMatcher()
        fp_by_issue: dict[str, set[str]] = {}
        for fp_row in self.conn.execute(
            "SELECT fingerprint, issue_id FROM fingerprints"
        ).fetchall():
            fp_by_issue.setdefault(str(fp_row["issue_id"]), set()).add(
                str(fp_row["fingerprint"])
            )

        count_by_issue: dict[str, int] = {}
        for cnt_row in self.conn.execute(
            "SELECT issue_id, COUNT(*) AS cnt FROM reports GROUP BY issue_id"
        ).fetchall():
            count_by_issue[str(cnt_row["issue_id"])] = int(cnt_row["cnt"])

        for row in self.conn.execute(
            "SELECT issue_id, title, root_exception, cleaned_message, app_frames_json "
            "FROM issues ORDER BY issue_id ASC"
        ).fetchall():
            issue_id = str(row["issue_id"])
            app_frames = tuple(json.loads(str(row["app_frames_json"])))
            issue = Issue(
                issue_id=issue_id,
                title=str(row["title"]),
                root_exception=str(row["root_exception"]),
                cleaned_message=str(row["cleaned_message"]),
                app_frames=app_frames,
                fingerprints=fp_by_issue.get(issue_id, set()),
                report_count=count_by_issue.get(issue_id, 0),
            )
            matcher.load_issue(issue)

        return matcher

    def latest_active_import_seq(self) -> int | None:
        """Return the most recent import_seq that added at least one valid report."""
        row = self.conn.execute(
            "SELECT MAX(import_seq) AS seq FROM imports WHERE valid_count > 0"
        ).fetchone()
        if row is None or row["seq"] is None:
            return None
        return int(row["seq"])

    def count_issues(self) -> int:
        row = self.conn.execute("SELECT COUNT(*) AS cnt FROM issues").fetchone()
        return int(row["cnt"]) if row else 0

    def ingest_file(self, path: str | Path) -> ImportSummary:
        """Parse, match, and persist a crash report file inside one transaction."""
        file_path = Path(path)
        seen_ids = self.load_seen_ids()
        matcher = self.load_matcher()
        existing_issue_ids = {i.issue_id for i in matcher.issues}
        existing_fps: dict[str, str] = {
            fp: i.issue_id for i in matcher.issues for fp in i.fingerprints
        }

        valid_results = []
        duplicate_count = 0
        invalid_count = 0

        for result in parse_file(file_path, seen_ids=seen_ids):
            if result.status == "valid":
                valid_results.append(result)
            elif result.status == "duplicate":
                duplicate_count += 1
            else:
                invalid_count += 1

        app_prefix = self.get_meta("app_prefix")
        if app_prefix is None and valid_results:
            app_prefix = infer_app_prefix(r.stack_trace for r in valid_results)

        imported_at = datetime.now(timezone.utc).isoformat()
        added = len(valid_results)

        with self.conn:
            if app_prefix is not None:
                self.set_meta("app_prefix", app_prefix)

            cur = self.conn.execute(
                "INSERT INTO imports (file_path, imported_at, valid_count, duplicate_count, invalid_count) "
                "VALUES (?, ?, ?, ?, ?)",
                (str(file_path), imported_at, added, duplicate_count, invalid_count),
            )
            import_seq = int(cur.lastrowid)

            for r in valid_results:
                assert r.report_id is not None
                assert r.time is not None
                assert r.release is not None
                assert r.device is not None
                assert r.crashed is not None

                trace = normalize_trace(r.stack_trace, app_prefix=app_prefix)
                issue = matcher.match(trace)

                if issue.issue_id not in existing_issue_ids:
                    self.conn.execute(
                        "INSERT INTO issues "
                        "(issue_id, title, root_exception, cleaned_message, app_frames_json, created_at_import) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (
                            issue.issue_id,
                            issue.title,
                            issue.root_exception,
                            issue.cleaned_message,
                            json.dumps(list(issue.app_frames)),
                            import_seq,
                        ),
                    )
                    existing_issue_ids.add(issue.issue_id)

                report_fp = compute_fingerprint(trace)
                for fp in issue.fingerprints:
                    if fp not in existing_fps:
                        self.conn.execute(
                            "INSERT OR IGNORE INTO fingerprints (fingerprint, issue_id) "
                            "VALUES (?, ?)",
                            (fp, issue.issue_id),
                        )
                        existing_fps[fp] = issue.issue_id

                self.conn.execute(
                    "INSERT INTO reports "
                    "(report_id, import_seq, issue_id, time, release, user_id, device, crashed, fingerprint, stack_trace) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        r.report_id,
                        import_seq,
                        issue.issue_id,
                        r.time,
                        r.release,
                        r.user,
                        r.device,
                        1 if r.crashed else 0,
                        report_fp,
                        r.stack_trace,
                    ),
                )

        return ImportSummary(
            import_seq=import_seq,
            file_path=str(file_path),
            added=added,
            duplicates=duplicate_count,
            invalid=invalid_count,
            total_issues=self.count_issues(),
        )
