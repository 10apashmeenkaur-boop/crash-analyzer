"""Unit tests for the crashcat CLI (calling main() with temp databases)."""

from __future__ import annotations

import io
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from crashcat.cli import MAX_STACK_LINES, main


def _run(argv: list[str]) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


def _make_report(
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
    lines.extend(["device: Pixel 8 (Android 14)", f"crashed: {crashed}", "", stack])
    return "\n".join(lines) + "\n"


def test_cli_import_reimport_issues_show_reports_reset(tmp_path: Path) -> None:
    db = tmp_path / "cli.db"
    f1 = tmp_path / "w1.txt"

    long_stack = "\n".join(
        ["java.lang.StackOverflowError: stack size 8192KB"]
        + [f"\tat org.acme.app.Tree.visit(Tree.kt:{i})" for i in range(1, MAX_STACK_LINES + 15)]
    )
    f1.write_text(
        _make_report("r1", "2026-11-01T10:00:00Z", "1.0.0", "u1", "yes", long_stack)
        + "\n"
        + _make_report("r2", "2026-11-01T11:00:00Z", "1.0.0", None, "no", long_stack),
        encoding="utf-8",
    )

    # Empty DB handling
    code, out, err = _run(["--db", str(db), "issues"])
    assert code == 0
    assert "No issues" in out

    code, out, err = _run(["--db", str(db), "show", "ISS-0001"])
    assert code == 1
    assert "empty" in err.lower()

    # First import
    code, out, err = _run(["--db", str(db), "import", str(f1)])
    assert code == 0
    assert "added=2" in out
    assert "duplicates=0" in out
    assert "new_issues=1" in out
    assert "Status counts: new=1, ongoing=0, back=0, quiet=0" in out
    assert "CUR_USERS" in out and "TOT_USERS" in out
    assert "in Tree.visit" in out
    assert "Showing all 1 issues." in out

    # Re-import same file -> all duplicates message, nothing changed
    code, out, err = _run(["--db", str(db), "import", str(f1)])
    assert code == 0
    assert "added=0" in out
    assert "duplicates=2" in out
    assert "duplicates" in out.lower()
    assert "new=1" in out

    # issues command
    code, out, err = _run(["--db", str(db), "issues"])
    assert code == 0
    assert "ISS-0001" in out

    # show command truncates stack trace at 40 lines and says how many were cut
    code, out, err = _run(["--db", str(db), "show", "ISS-0001"])
    assert code == 0
    assert "ISS-0001" in out
    assert "Reports:  2" in out
    assert "Users:    1" in out
    assert "more lines cut" in out

    # reports command with --limit and anonymous user shown as "-"
    code, out, err = _run(["--db", str(db), "reports", "ISS-0001", "--limit", "1"])
    assert code == 0
    assert "r1" in out
    assert "Showing 1 of 2 reports." in out

    code, out, err = _run(["--db", str(db), "reports", "ISS-0001"])
    assert code == 0
    assert "  -  " in out or " - " in out
    assert "Showing all 2 reports." in out

    # reset command
    code, out, err = _run(["--db", str(db), "reset"])
    assert code == 0
    assert "Database reset" in out

    code, out, err = _run(["--db", str(db), "issues"])
    assert code == 0
    assert "No issues" in out


def test_cli_errors_without_traceback(tmp_path: Path) -> None:
    db = tmp_path / "err.db"

    # Missing file
    code, out, err = _run(["--db", str(db), "import", str(tmp_path / "nope.txt")])
    assert code == 1
    assert "not found" in err.lower()

    # Directory passed instead of file
    code, out, err = _run(["--db", str(db), "import", str(tmp_path)])
    assert code == 1
    assert "not a file" in err.lower()

    # Unknown issue ID on non-empty DB
    f = tmp_path / "one.txt"
    f.write_text(
        _make_report(
            "r1",
            "2026-11-01T10:00:00Z",
            "1.0.0",
            "u1",
            "yes",
            "java.lang.RuntimeException: boom\n\tat org.acme.App.main(App.kt:1)",
        ),
        encoding="utf-8",
    )
    _run(["--db", str(db), "import", str(f)])

    code, out, err = _run(["--db", str(db), "show", "ISS-9999"])
    assert code == 1
    assert "unknown issue" in err.lower()

    code, out, err = _run(["--db", str(db), "reports", "ISS-9999"])
    assert code == 1
    assert "unknown issue" in err.lower()

    code, out, err = _run(["--db", str(db), "reports", "ISS-0001", "--limit", "0"])
    assert code == 1
    assert "positive" in err.lower()


def test_cli_top_20_and_all_flag(tmp_path: Path) -> None:
    db = tmp_path / "many.db"
    f = tmp_path / "many.txt"
    blocks = [
        _make_report(
            f"r_{i}",
            "2026-11-01T10:00:00Z",
            "1.0.0",
            f"u_{i}",
            "yes",
            f"java.lang.IllegalStateException: unique bug\n\tat org.acme.Bug{i}.crash{i}(Bug{i}.kt:1)",
        )
        for i in range(25)
    ]
    f.write_text("\n".join(blocks), encoding="utf-8")

    code, out, err = _run(["--db", str(db), "import", str(f)])
    assert code == 0
    assert "Showing top 20 of 25 issues" in out

    code, out, err = _run(["--db", str(db), "issues", "--all"])
    assert code == 0
    assert "Showing all 25 issues." in out
