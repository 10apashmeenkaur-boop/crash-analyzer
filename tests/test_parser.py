"""Unit tests for the tolerant crash report parser."""

from __future__ import annotations

from pathlib import Path

from crashcat.parser import parse_file, parse_text

VALID_STACK = (
    "java.lang.NullPointerException: boom\n"
    "\tat com.example.app.Main.run(Main.kt:12)\n"
    "\tat android.os.Handler.dispatchMessage(Handler.java:99)"
)


def make_report(
    report_id: str = "r_0001",
    *,
    time: str | None = "2026-11-02T00:02:01Z",
    release: str | None = "1.0.0",
    user: str | None = "u_123",
    device: str | None = "Pixel 8 (Android 14)",
    crashed: str | None = "yes",
    issue_id: str | None = None,
    body: str | None = VALID_STACK,
    header_line: str | None = None,
) -> str:
    lines: list[str] = [header_line if header_line is not None else f"=== report {report_id} ==="]
    if time is not None:
        lines.append(f"time: {time}")
    if release is not None:
        lines.append(f"release: {release}")
    if user is not None:
        lines.append(f"user: {user}")
    if device is not None:
        lines.append(f"device: {device}")
    if crashed is not None:
        lines.append(f"crashed: {crashed}")
    if issue_id is not None:
        lines.append(f"issue_id: {issue_id}")
    if body is not None:
        lines.append("")
        lines.append(body)
    return "\n".join(lines) + "\n"


def test_valid_report_all_fields() -> None:
    results = parse_text(make_report(crashed="yes", issue_id="issue-01"))
    assert len(results) == 1
    r = results[0]
    assert r.status == "valid"
    assert r.report_id == "r_0001"
    assert r.time == "2026-11-02T00:02:01Z"
    assert r.release == "1.0.0"
    assert r.user == "u_123"
    assert r.device == "Pixel 8 (Android 14)"
    assert r.crashed is True
    assert r.issue_id == "issue-01"
    assert r.stack_trace == VALID_STACK
    assert r.reason is None


def test_valid_report_crashed_no_and_missing_user() -> None:
    results = parse_text(make_report(user=None, crashed="no"))
    assert len(results) == 1
    r = results[0]
    assert r.status == "valid"
    assert r.user is None
    assert r.crashed is False


def test_header_with_no_id_is_invalid() -> None:
    text = (
        make_report(header_line="=== report  ===")
        + "\n"
        + make_report(header_line="=== report ===")
    )
    results = parse_text(text)
    assert [r.status for r in results] == ["invalid", "invalid"]
    assert all(r.report_id is None for r in results)


def test_missing_required_fields_are_invalid() -> None:
    cases = [
        make_report(report_id="r_no_time", time=None),
        make_report(report_id="r_no_release", release=None),
        make_report(report_id="r_no_device", device=None),
        make_report(report_id="r_no_crashed", crashed=None),
        make_report(report_id="r_empty_release", release=""),
        make_report(report_id="r_empty_device", device=""),
    ]
    results = parse_text("\n".join(cases))
    assert [r.status for r in results] == ["invalid"] * len(cases)


def test_invalid_timestamps_are_rejected() -> None:
    bad_times = [
        "yesterday",
        "2",
        "20",
        "2026-11-",
        "2026-11-04T",
        "2026-11-03T16:24:0",
        "2026-11-20",
        "2026-02-30T10:00:00Z",  # impossible calendar date
        "2026-13-01T10:00:00Z",  # month 13
        "2026-11-02T25:00:00Z",  # hour 25
    ]
    text = "\n".join(make_report(report_id=f"r_{i}", time=t) for i, t in enumerate(bad_times))
    results = parse_text(text)
    assert [r.status for r in results] == ["invalid"] * len(bad_times)


def test_invalid_crashed_values_are_rejected() -> None:
    bad_values = ["maybe", "true", "false", "1", ""]
    text = "\n".join(make_report(report_id=f"r_{i}", crashed=v) for i, v in enumerate(bad_values))
    results = parse_text(text)
    assert [r.status for r in results] == ["invalid"] * len(bad_values)


def test_truncated_reports_are_invalid() -> None:
    text = (
        "=== report r_trunc1 ===\n"
        "time: 2026-11-06T17:48:15Z\n"
        "release: 4.1.0\n"
        "user: u_95713\n"
        "de\n"
        "\n"
        "=== report r_trunc2 ===\n"
        "time: 2026-11-02T00:02:01Z\n"
        "release: 4.1.0\n"
        "device: Pixel 7 (Android 14)\n"
        "crashed: yes\n"
        "\n"
        "   \n"
    )
    results = parse_text(text)
    assert [r.status for r in results] == ["invalid", "invalid"]
    assert results[0].report_id == "r_trunc1"
    assert results[1].report_id == "r_trunc2"


def test_html_body_is_invalid() -> None:
    html_bodies = [
        "<html><body><h1>502 Bad Gateway</h1></body></html>",
        "<!DOCTYPE html>\n<html><head><title>Error</title></head></html>",
        "  <div>service unavailable</div>",
    ]
    text = "\n".join(
        make_report(report_id=f"r_html_{i}", body=body) for i, body in enumerate(html_bodies)
    )
    results = parse_text(text)
    assert [r.status for r in results] == ["invalid"] * len(html_bodies)
    assert all("html" in (r.reason or "").lower() for r in results)


def test_duplicate_first_valid_wins_even_if_later_differs() -> None:
    first = make_report(report_id="r_dup", release="1.0.0", body=VALID_STACK)
    second = make_report(
        report_id="r_dup",
        release="2.0.0",
        body="java.lang.IllegalStateException: different\n\tat com.example.Other.f(Other.kt:1)",
    )
    results = parse_text(first + "\n" + second)
    assert [r.status for r in results] == ["valid", "duplicate"]
    assert results[0].release == "1.0.0"
    assert results[1].release == "2.0.0"


def test_invalid_copy_does_not_count_as_seen() -> None:
    bad_first = make_report(report_id="r_retry", body="")
    good_second = make_report(report_id="r_retry", body=VALID_STACK)
    results = parse_text(bad_first + "\n" + good_second)
    assert [r.status for r in results] == ["invalid", "valid"]


def test_valid_then_invalid_same_id_reports_invalid_not_duplicate() -> None:
    good_first = make_report(report_id="r_mix", body=VALID_STACK)
    bad_second = make_report(report_id="r_mix", device=None, body="")
    results = parse_text(good_first + "\n" + bad_second)
    assert [r.status for r in results] == ["valid", "invalid"]


def test_duplicates_across_files_share_seen_ids() -> None:
    seen: set[str] = set()
    file1 = parse_text(make_report(report_id="r_shared"), seen_ids=seen)
    file2 = parse_text(make_report(report_id="r_shared"), seen_ids=seen)
    assert file1[0].status == "valid"
    assert file2[0].status == "duplicate"


def test_empty_junk_preamble_and_crlf_never_crash() -> None:
    assert parse_text("") == []
    assert parse_text("random junk\nno headers here\n\x00\x01\xff") == []

    crlf_text = (
        "some preamble junk before the first report\r\n"
        "\r\n"
        + make_report(report_id="r_crlf").replace("\n", "\r\n")
    )
    results = parse_text(crlf_text)
    assert len(results) == 1
    assert results[0].status == "valid"
    assert results[0].report_id == "r_crlf"


def test_parse_file_handles_bad_utf8_bytes(tmp_path: Path) -> None:
    bad_file = tmp_path / "bad_utf8.txt"
    payload = (
        b"=== report r_bin ===\n"
        b"time: 2026-11-02T00:02:01Z\n"
        b"release: 1.0.0\n"
        b"device: TestPhone (Android 14)\n"
        b"crashed: yes\n\n"
        b"java.lang.RuntimeException: bad \xff\xfe byte\n"
        b"\tat com.example.App.main(App.kt:1)\n"
    )
    bad_file.write_bytes(payload)
    results = list(parse_file(bad_file))
    assert len(results) == 1
    assert results[0].status == "valid"
    assert results[0].report_id == "r_bin"


def test_parse_file_handles_bom_crlf_and_zero_byte(tmp_path: Path) -> None:
    bom_file = tmp_path / "bom.txt"
    bom_file.write_bytes(b"\xef\xbb\xbf" + make_report(report_id="r_bom").encode("utf-8"))
    bom_res = list(parse_file(bom_file))
    assert len(bom_res) == 1
    assert bom_res[0].status == "valid"
    assert bom_res[0].report_id == "r_bom"

    crlf_file = tmp_path / "crlf.txt"
    crlf_file.write_bytes(make_report(report_id="r_crlf_file").replace("\n", "\r\n").encode("utf-8"))
    crlf_res = list(parse_file(crlf_file))
    assert len(crlf_res) == 1
    assert crlf_res[0].status == "valid"
    assert crlf_res[0].report_id == "r_crlf_file"

    zero_file = tmp_path / "empty.txt"
    zero_file.write_bytes(b"")
    assert list(parse_file(zero_file)) == []
