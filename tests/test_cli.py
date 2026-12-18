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
    assert "Reports:" in out and "2" in out
    assert "Users:" in out and "1" in out
    assert "Latest crash site: Tree.visit" in out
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


def test_cli_show_picks_latest_release_and_keeps_title_stable(tmp_path: Path) -> None:
    db = tmp_path / "latest.db"
    w1 = tmp_path / "w1.txt"
    w2 = tmp_path / "w2.txt"

    old_stack = (
        "java.lang.IllegalStateException: Record 09a9025e-6c10-2eb0-8758-9da865c6beb5 locked\n"
        "\tat org.acme.app.OldStore.save(OldStore.kt:12)\n"
        "\tat org.acme.app.Editor$onEdit$1.invoke(Editor.kt:40)"
    )
    new_stack_early = (
        "java.lang.IllegalStateException: Record 11b2025e-6c10-2eb0-8758-9da865c6beb5 locked\n"
        "\tat org.acme.app.NewRepo.persist(NewRepo.kt:22)\n"
        "\tat org.acme.app.Editor$onEdit$2.invoke(Editor.kt:55)"
    )
    new_stack_latest = (
        "java.lang.IllegalStateException: Record 22c3025e-6c10-2eb0-8758-9da865c6beb5 locked\n"
        "\tat org.acme.app.NewRepo.persist(NewRepo.kt:25)\n"
        "\tat org.acme.app.Editor$onEdit$2.invoke(Editor.kt:58)"
    )

    w1.write_text(
        _make_report("r_old", "2026-11-01T10:00:00Z", "1.9.0", "u1", "yes", old_stack),
        encoding="utf-8",
    )
    w2.write_text(
        _make_report("r_new_1", "2026-11-08T10:00:00Z", "1.10.0", "u2", "yes", new_stack_early)
        + "\n"
        + _make_report("r_new_2", "2026-11-08T12:00:00Z", "1.10.0", "u3", "yes", new_stack_latest),
        encoding="utf-8",
    )

    assert _run(["--db", str(db), "import", str(w1)])[0] == 0
    assert _run(["--db", str(db), "import", str(w2)])[0] == 0

    code, out, err = _run(["--db", str(db), "show", "ISS-0001"])
    assert code == 0
    # Title stays anchored to first-seen crash site.
    assert "Title:             IllegalStateException: Record <UUID> locked in OldStore.save" in out
    # Latest crash site reflects refactored frame from release 1.10.0.
    assert "Latest crash site: NewRepo.persist" in out
    # Example stack trace is the latest report in the highest numeric release (1.10.0 > 1.9.0).
    assert "Example stack trace (r_new_2, release 1.10.0, 2026-11-08T12:00:00Z):" in out
    assert "NewRepo.persist(NewRepo.kt:25)" in out
