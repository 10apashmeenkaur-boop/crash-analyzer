"""Tests for SQLite repository, lifecycle statuses, ranking, and restarts."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = ROOT / "tests"
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from synthetic import APP_PACKAGE as SYNTH_APP_PACKAGE, generate_synthetic_app_text

from crashcat.ranking import rank_issues
from crashcat.repository import CrashRepository
from crashcat.status import compute_statuses

STACK_A = (
    "java.lang.NullPointerException: alpha missing\n"
    "\tat org.acme.app.Alpha.run(Alpha.kt:10)\n"
    "\tat org.acme.app.Main.start(Main.kt:20)"
)
STACK_B = (
    "java.lang.IllegalStateException: beta failed\n"
    "\tat org.acme.app.Beta.exec(Beta.kt:15)\n"
    "\tat org.acme.app.Main.start(Main.kt:25)"
)
STACK_C = (
    "java.lang.ArithmeticException: gamma overflow\n"
    "\tat org.acme.app.Gamma.calc(Gamma.kt:30)\n"
    "\tat org.acme.app.Main.start(Main.kt:35)"
)


def _fmt(
    rid: str,
    time: str,
    release: str,
    user: str | None,
    crashed: str,
    stack: str,
) -> str:
    lines = [
        f"=== report {rid} ===",
        f"time: {time}",
        f"release: {release}",
    ]
    if user is not None:
        lines.append(f"user: {user}")
    lines.extend(
        [
            "device: TestPhone (Android 14)",
            f"crashed: {crashed}",
            "",
            stack,
        ]
    )
    return "\n".join(lines) + "\n"


def test_lifecycle_statuses_week1_to_week4(tmp_path: Path) -> None:
    db = tmp_path / "crashes.db"
    w1 = tmp_path / "w1.txt"
    w2 = tmp_path / "w2.txt"
    w3 = tmp_path / "w3.txt"
    w4 = tmp_path / "w4.txt"

    w1.write_text(_fmt("r1", "2026-11-01T10:00:00Z", "1.0.0", "u1", "yes", STACK_A), encoding="utf-8")
    w2.write_text(
        _fmt("r2", "2026-11-08T10:00:00Z", "1.0.0", "u2", "yes", STACK_A)
        + "\n"
        + _fmt("r3", "2026-11-08T11:00:00Z", "1.1.0", "u3", "yes", STACK_B),
        encoding="utf-8",
    )
    w3.write_text(_fmt("r4", "2026-11-15T10:00:00Z", "1.1.0", "u4", "yes", STACK_B), encoding="utf-8")
    w4.write_text(_fmt("r5", "2026-11-22T10:00:00Z", "1.2.0", "u5", "yes", STACK_A), encoding="utf-8")

    with CrashRepository(db) as repo:
        repo.ingest_file(w1)
        s1 = compute_statuses(repo.conn)
        assert s1 == {"ISS-0001": "new"}

        repo.ingest_file(w2)
        s2 = compute_statuses(repo.conn)
        assert s2 == {"ISS-0001": "ongoing", "ISS-0002": "new"}

        repo.ingest_file(w3)
        s3 = compute_statuses(repo.conn)
        assert s3 == {"ISS-0001": "quiet", "ISS-0002": "ongoing"}

        repo.ingest_file(w4)
        s4 = compute_statuses(repo.conn)
        assert s4 == {"ISS-0001": "back", "ISS-0002": "quiet"}

        # Check cumulative SQL totals on ISS-0001 (A)
        ranked = {r.issue_id: r for r in rank_issues(repo.conn)}
        a = ranked["ISS-0001"]
        assert a.total_reports == 3
        assert a.total_users == 3
        assert a.releases == ("1.0.0", "1.2.0")
        assert a.first_seen == "2026-11-01T10:00:00Z"
        assert a.last_seen == "2026-11-22T10:00:00Z"


def test_reimport_and_empty_file_change_nothing(tmp_path: Path) -> None:
    db = tmp_path / "crashes.db"
    w1 = tmp_path / "w1.txt"
    empty = tmp_path / "empty.txt"

    w1.write_text(_fmt("r1", "2026-11-01T10:00:00Z", "1.0.0", "u1", "yes", STACK_A), encoding="utf-8")
    empty.write_text("", encoding="utf-8")

    with CrashRepository(db) as repo:
        sum1 = repo.ingest_file(w1)
        assert (sum1.added, sum1.duplicates, sum1.invalid) == (1, 0, 0)
        assert compute_statuses(repo.conn) == {"ISS-0001": "new"}

        # Re-importing the exact same file -> all duplicates, status unchanged.
        sum2 = repo.ingest_file(w1)
        assert (sum2.added, sum2.duplicates, sum2.invalid) == (0, 1, 0)
        assert compute_statuses(repo.conn) == {"ISS-0001": "new"}

        # Empty file -> adds nothing, status unchanged.
        sum3 = repo.ingest_file(empty)
        assert (sum3.added, sum3.duplicates, sum3.invalid) == (0, 0, 0)
        assert compute_statuses(repo.conn) == {"ISS-0001": "new"}


def test_anonymous_users_and_ranking_order(tmp_path: Path) -> None:
    db = tmp_path / "crashes.db"
    w1 = tmp_path / "w1.txt"
    w2 = tmp_path / "w2.txt"

    # Week 1: C gets 3 cumulative users (will become quiet in week 2).
    w1.write_text(
        "\n".join(
            [
                _fmt("c1", "2026-11-01T01:00:00Z", "1.0.0", "u10", "yes", STACK_C),
                _fmt("c2", "2026-11-01T02:00:00Z", "1.0.0", "u11", "yes", STACK_C),
                _fmt("c3", "2026-11-01T03:00:00Z", "1.0.0", "u12", "yes", STACK_C),
            ]
        ),
        encoding="utf-8",
    )

    # Week 2:
    # - A: 1 named user + 2 anonymous users (3 reports, 3 crashed)
    # - B: 2 named users (2 reports, 1 crashed) -> MUST rank above A (more current users!)
    # - C: quiet -> MUST rank last despite 3 cumulative users
    w2.write_text(
        "\n".join(
            [
                _fmt("a1", "2026-11-08T01:00:00Z", "1.1.0", "u1", "yes", STACK_A),
                _fmt("a2", "2026-11-08T02:00:00Z", "1.1.0", None, "yes", STACK_A),
                _fmt("a3", "2026-11-08T03:00:00Z", "1.1.0", None, "yes", STACK_A),
                _fmt("b1", "2026-11-08T04:00:00Z", "1.1.0", "u2", "yes", STACK_B),
                _fmt("b2", "2026-11-08T05:00:00Z", "1.1.0", "u3", "no", STACK_B),
            ]
        ),
        encoding="utf-8",
    )

    with CrashRepository(db) as repo:
        repo.ingest_file(w1)
        repo.ingest_file(w2)
        ranked = rank_issues(repo.conn)

        assert [r.issue_id for r in ranked] == ["ISS-0003", "ISS-0002", "ISS-0001"]
        b, a, c = ranked
        assert (b.current_users, b.current_crashed, b.current_reports) == (2, 1, 2)
        assert (a.current_users, a.current_crashed, a.current_reports) == (1, 3, 3)
        assert c.status == "quiet"
        assert c.total_users == 3


def test_restart_preserves_issue_ids_and_reset_clears_all(tmp_path: Path) -> None:
    db = tmp_path / "crashes.db"
    w1 = tmp_path / "w1.txt"
    w2 = tmp_path / "w2.txt"

    w1.write_text(_fmt("r1", "2026-11-01T10:00:00Z", "1.0.0", "u1", "yes", STACK_A), encoding="utf-8")
    w2.write_text(
        _fmt("r2", "2026-11-08T10:00:00Z", "1.1.0", "u2", "yes", STACK_A)
        + "\n"
        + _fmt("r3", "2026-11-08T11:00:00Z", "1.1.0", "u3", "yes", STACK_B),
        encoding="utf-8",
    )

    repo1 = CrashRepository(db)
    repo1.ingest_file(w1)
    idx_rows = repo1.conn.execute(
        "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='fingerprints'"
    ).fetchall()
    assert any("idx_fingerprints_issue_id" == str(row["name"]) for row in idx_rows)
    repo1.close()

    # Reopen (simulates process restart).
    with CrashRepository(db) as repo2:
        summary = repo2.ingest_file(w2)
        assert summary.total_issues == 2
        statuses = compute_statuses(repo2.conn)
        assert statuses == {"ISS-0001": "ongoing", "ISS-0002": "new"}

        repo2.reset()
        assert repo2.count_issues() == 0
        assert repo2.load_seen_ids() == set()
        assert compute_statuses(repo2.conn) == {}
        assert rank_issues(repo2.conn) == []


def test_four_week_issue_counts_unchanged(tmp_path: Path) -> None:
    data_dir = ROOT / "data"
    if not (data_dir / "reports-week1.txt").exists():
        pytest.skip("data missing")

    db = tmp_path / "four_weeks.db"
    expected_issues = [39, 42, 43, 43]
    expected_statuses = [
        {"new": 39},
        {"new": 3, "ongoing": 38, "quiet": 1},
        {"new": 1, "ongoing": 39, "back": 1, "quiet": 2},
        {"ongoing": 38, "quiet": 5},
    ]

    with CrashRepository(db) as repo:
        for i in range(4):
            summary = repo.ingest_file(data_dir / f"reports-week{i + 1}.txt")
            assert summary.total_issues == expected_issues[i]
            status_counts = dict(Counter(compute_statuses(repo.conn).values()))
            assert status_counts == expected_statuses[i]


def test_reset_reinfer_app_prefix_for_new_app(tmp_path: Path) -> None:
    db = tmp_path / "switch_app.db"
    app1_file = tmp_path / "app1.txt"
    app2_file = tmp_path / "app2.txt"

    app1_file.write_text(
        _fmt("r1", "2026-11-01T10:00:00Z", "1.0.0", "u1", "yes", STACK_A),
        encoding="utf-8",
    )
    syn_text, _ = generate_synthetic_app_text(reports_per_issue=3, seed=7)
    app2_file.write_text(syn_text, encoding="utf-8")

    with CrashRepository(db) as repo:
        repo.ingest_file(app1_file)
        assert repo.get_meta("app_prefix") == "org.acme.app"

        repo.reset()
        assert repo.get_meta("app_prefix") is None

        repo.ingest_file(app2_file)
        assert repo.get_meta("app_prefix") == SYNTH_APP_PACKAGE


def test_ingest_continues_after_per_report_processing_error(tmp_path: Path, monkeypatch, capsys) -> None:
    import crashcat.repository as repo_mod

    db = tmp_path / "safe.db"
    f = tmp_path / "mixed.txt"
    f.write_text(
        "\n".join(
            [
                _fmt("r1", "2026-11-01T10:00:00Z", "1.0.0", "u1", "yes", STACK_A),
                _fmt("r_boom", "2026-11-01T10:01:00Z", "1.0.0", "u2", "yes", STACK_B),
                _fmt("r3", "2026-11-01T10:02:00Z", "1.0.0", "u3", "yes", STACK_A),
            ]
        ),
        encoding="utf-8",
    )

    real_normalize = repo_mod.normalize_trace

    def flaky_normalize(stack_trace: str, *, app_prefix: str | None = None):
        if "beta failed" in stack_trace:
            raise RuntimeError("simulated processing error")
        return real_normalize(stack_trace, app_prefix=app_prefix)

    monkeypatch.setattr(repo_mod, "normalize_trace", flaky_normalize)

    with CrashRepository(db) as repo:
        summary = repo.ingest_file(f)
        assert summary.added == 2
        assert summary.invalid == 1
        assert summary.duplicates == 0
        assert repo.load_seen_ids() == {"r1", "r3"}
        captured = capsys.readouterr()
        assert "internal: RuntimeError" in captured.err


def test_mixed_timestamp_formats_normalise_to_utc(tmp_path: Path) -> None:
    db = tmp_path / "tz.db"
    f = tmp_path / "mixed_tz.txt"
    f.write_text(
        "\n".join(
            [
                # 14:00+05:30 == 08:30Z (earliest!)
                _fmt("r_ist", "2026-11-01 14:00:00+05:30", "1.0.0", "u1", "yes", STACK_A),
                # 10:00Z (middle)
                _fmt("r_utc", "2026-11-01T10:00:00Z", "1.0.0", "u2", "yes", STACK_A),
                # 07:00-04:00 == 11:00Z (latest!)
                _fmt("r_edt", "2026-11-01T07:00:00-04:00", "1.0.0", "u3", "yes", STACK_A),
            ]
        ),
        encoding="utf-8",
    )
    with CrashRepository(db) as repo:
        repo.ingest_file(f)
        ranked = rank_issues(repo.conn)
        assert len(ranked) == 1
        assert ranked[0].first_seen == "2026-11-01T08:30:00Z"
        assert ranked[0].last_seen == "2026-11-01T11:00:00Z"


def test_processing_error_does_not_mark_id_seen_in_same_file(tmp_path: Path, monkeypatch) -> None:
    import crashcat.repository as repo_mod

    db = tmp_path / "retry.db"
    f = tmp_path / "retry.txt"
    f.write_text(
        "\n".join(
            [
                _fmt("r_retry", "2026-11-01T10:00:00Z", "1.0.0", "u1", "yes", STACK_B),
                _fmt("r_retry", "2026-11-01T10:01:00Z", "1.0.0", "u1", "yes", STACK_A),
            ]
        ),
        encoding="utf-8",
    )

    real_normalize = repo_mod.normalize_trace

    def fail_first_only(stack_trace: str, *, app_prefix: str | None = None):
        if "beta failed" in stack_trace:
            raise RuntimeError("boom")
        return real_normalize(stack_trace, app_prefix=app_prefix)

    monkeypatch.setattr(repo_mod, "normalize_trace", fail_first_only)

    with CrashRepository(db) as repo:
        summary = repo.ingest_file(f)
        assert summary.added == 1
        assert summary.invalid == 1
        assert summary.duplicates == 0
        assert repo.load_seen_ids() == {"r_retry"}


def test_ingest_peak_memory_does_not_grow_with_report_count(tmp_path: Path) -> None:
    import random
    import tracemalloc
    from synthetic import SPECS, _format_stack

    rng = random.Random(5)
    peaks: dict[int, float] = {}
    for target in (2_000, 10_000):
        out_path = tmp_path / f"stream_{target}.txt"
        with out_path.open("w", encoding="utf-8") as fh:
            for i in range(target):
                spec = SPECS[i % len(SPECS)]
                stack = _format_stack(spec, rng, use_renamed=(i % 10 >= 6))
                fh.write(
                    f"=== report m_{i:06d} ===\n"
                    f"time: 2026-10-01T12:00:00Z\n"
                    f"release: 2.0.0\n"
                    f"user: u_{i % 500}\n"
                    f"device: Linux\n"
                    f"crashed: yes\n\n"
                    f"{stack}\n\n"
                )

        with CrashRepository(tmp_path / f"mem_{target}.db") as repo:
            tracemalloc.start()
            s = repo.ingest_file(out_path)
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            assert s.added == target
            peaks[target] = peak / (1024 * 1024)

    # 5x more reports must NOT grow peak traced memory linearly.
    assert peaks[10_000] < peaks[2_000] + 0.5
