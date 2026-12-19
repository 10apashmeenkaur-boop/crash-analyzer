"""Generalisation, fuzzing, trace-style, and accuracy regression tests."""

from __future__ import annotations

import random
import string
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
EVAL_DIR = ROOT / "eval"
TESTS_DIR = ROOT / "tests"
for p in (EVAL_DIR, TESTS_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from eval_grouping import evaluate_matcher, load_labelled_reports, score_grouping
from synthetic import APP_PACKAGE, generate_synthetic_app_text

from crashcat.matcher import IssueMatcher
from crashcat.normalizer import infer_app_prefix, normalize_trace
from crashcat.parser import parse_file, parse_text


def test_parser_fuzz_never_raises(tmp_path: Path) -> None:
    rng = random.Random(7)

    # 1. Random printable + control junk
    junk = "".join(rng.choice(string.printable + "\x00\x01\x0b\x0c") for _ in range(5000))
    parse_text(junk)

    # 2. Truncated real-looking report at every cut point
    sample = (
        "=== report r_fuzz ===\n"
        "time: 2026-11-02T00:02:01Z\n"
        "release: 1.0.0\n"
        "user: u_1\n"
        "device: Phone (Android 14)\n"
        "crashed: yes\n\n"
        "java.lang.NullPointerException: boom\n"
        "\tat org.acme.App.run(App.kt:12)\n"
    )
    for cut in range(len(sample) + 1):
        results = parse_text(sample[:cut])
        assert isinstance(results, list)

    # 3. Arbitrary binary bytes
    bin_file = tmp_path / "binary.txt"
    bin_file.write_bytes(bytes(rng.randint(0, 255) for _ in range(4096)))
    assert isinstance(list(parse_file(bin_file)), list)

    # 4. Huge single line (500 KB)
    huge_file = tmp_path / "huge.txt"
    huge_file.write_text(
        "=== report r_big ===\ntime: 2026-11-02T00:00:00Z\nrelease: 1.0\ndevice: X\ncrashed: yes\n\n"
        + ("A" * 500_000)
        + "\n",
        encoding="utf-8",
    )
    results = list(parse_file(huge_file))
    assert len(results) == 1

    # 5. File with no reports
    empty_file = tmp_path / "no_reports.txt"
    empty_file.write_text("just log lines\nnothing structured here\n", encoding="utf-8")
    assert list(parse_file(empty_file)) == []

    # 6. File with only invalid reports
    invalid_only = tmp_path / "invalid_only.txt"
    invalid_only.write_text(
        "=== report  ===\ntime: bad\n\n<html>502</html>\n\n"
        "=== report r_trunc ===\nrelease: \n",
        encoding="utf-8",
    )
    inv_results = list(parse_file(invalid_only))
    assert len(inv_results) == 2
    assert all(r.status == "invalid" for r in inv_results)


def test_synthetic_different_app_pipeline() -> None:
    text, truth = generate_synthetic_app_text(reports_per_issue=12, seed=123)
    parsed = [r for r in parse_text(text) if r.status == "valid" and r.report_id]
    assert len(parsed) == len(truth)

    prefix = infer_app_prefix(r.stack_trace for r in parsed)
    assert prefix == APP_PACKAGE

    matcher = IssueMatcher()
    pred: dict[str, str] = {}
    for r in parsed:
        assert r.report_id is not None
        trace = normalize_trace(r.stack_trace, app_prefix=prefix)
        pred[r.report_id] = matcher.match(trace).issue_id

    metrics = score_grouping(truth, pred)
    assert len(metrics.merges) == 0
    assert metrics.f1 >= 0.99


def test_non_android_server_and_framework_only_traces() -> None:
    spring_trace_1 = (
        "org.springframework.dao.DataIntegrityViolationException: Duplicate key 42\n"
        "\tat org.springframework.jdbc.core.JdbcTemplate.update(JdbcTemplate.java:900)\n"
        "\tat com.example.orders.OrderRepo.insert(OrderRepo.java:55)\n"
        "\tat com.example.orders.OrderService.create(OrderService.java:31)\n"
        "\tat java.lang.reflect.Method.invoke(Native Method)"
    )
    spring_trace_2 = (
        "org.springframework.dao.DataIntegrityViolationException: Duplicate key 999\n"
        "\tat org.springframework.jdbc.core.JdbcTemplate.update(JdbcTemplate.java:905)\n"
        "\tat com.example.orders.OrderRepo.insert(OrderRepo.java:58)\n"
        "\tat com.example.orders.OrderService.create(OrderService.java:34)\n"
        "\tat java.lang.reflect.Method.invoke(Native Method)"
    )
    fw_only_1 = (
        "java.lang.OutOfMemoryError: Java heap space\n"
        "\tat java.util.Arrays.copyOf(Arrays.java:3512)\n"
        "\tat java.io.ByteArrayOutputStream.grow(ByteArrayOutputStream.java:114)"
    )
    fw_only_2 = (
        "java.lang.OutOfMemoryError: Java heap space\n"
        "\tat java.util.Arrays.copyOf(Arrays.java:3514)\n"
        "\tat java.io.ByteArrayOutputStream.grow(ByteArrayOutputStream.java:118)"
    )

    prefix = infer_app_prefix([spring_trace_1, spring_trace_2, fw_only_1, fw_only_2])
    matcher = IssueMatcher()

    s1 = matcher.match(normalize_trace(spring_trace_1, app_prefix=prefix))
    s2 = matcher.match(normalize_trace(spring_trace_2, app_prefix=prefix))
    assert s1.issue_id == s2.issue_id

    f1 = matcher.match(normalize_trace(fw_only_1, app_prefix=prefix))
    f2 = matcher.match(normalize_trace(fw_only_2, app_prefix=prefix))
    assert f1.issue_id == f2.issue_id
    assert f1.issue_id != s1.issue_id


def test_labelled_sample_accuracy_regression() -> None:
    sample_path = ROOT / "data" / "labelled-sample.txt"
    if not sample_path.exists():
        pytest.skip("data missing")
    reports = load_labelled_reports(sample_path)
    metrics, _ = evaluate_matcher(reports)
    assert metrics.f1 >= 0.98, f"Expected F1 >= 0.98, got {metrics.f1:.4f}"
    assert len(metrics.merges) == 0, f"Expected 0 merges, got {len(metrics.merges)}"


def test_non_java_trace_styles_parse_cleanly() -> None:
    py_trace = (
        "ValueError: bad input 42\n"
        '  File "/app/service/orders.py", line 88, in create_order\n'
        '  File "/app/api/routes.py", line 19, in handle'
    )
    js_trace = (
        "TypeError: Cannot read property 'id' of null\n"
        "    at OrderView.render (/src/views/order.js:42:13)\n"
        "    at App.mount (/src/app.js:12:5)"
    )
    swift_trace = (
        "EXC_BAD_ACCESS: KERN_INVALID_ADDRESS\n"
        "0   MyApp   0x0000000104a1b2c0 CartViewController.checkout + 124\n"
        "1   MyApp   0x0000000104a1b300 AppDelegate.didTapBuy + 64"
    )
    p = normalize_trace(py_trace)
    j = normalize_trace(js_trace)
    s = normalize_trace(swift_trace)
    assert p.app_frames == ("orders.py.create_order", "routes.py.handle")
    assert j.app_frames == ("OrderView.render", "App.mount")
    assert s.app_frames == (
        "MyApp.CartViewController.checkout",
        "MyApp.AppDelegate.didTapBuy",
    )


def test_ingest_file_fuzz_never_raises(tmp_path: Path) -> None:
    import re
    from crashcat.repository import CrashRepository

    header_re = re.compile(r"^=== report(?:[ \t]+([^\s=]+))?[ \t]*===[ \t]*$", re.MULTILINE)
    rng = random.Random(99)

    def check_file(path: Path, expected_headers: int | None = None) -> None:
        with CrashRepository(tmp_path / f"{path.stem}.db") as repo:
            summary = repo.ingest_file(path)
            if expected_headers is not None:
                assert summary.added + summary.duplicates + summary.invalid == expected_headers

    # 1. Random binary bytes
    bin_file = tmp_path / "fuzz_bin.txt"
    bin_file.write_bytes(bytes(rng.randint(0, 255) for _ in range(4096)))
    check_file(bin_file)

    # 2. Report truncated at every offset
    base = (
        "=== report r_trunc ===\n"
        "time: 2026-11-02T00:00:00Z\nrelease: 1.0.0\ndevice: X\ncrashed: yes\n\n"
        "java.lang.NullPointerException: ok\n\tat org.acme.App.run(App.kt:1)\n"
    )
    for cut in (0, 5, 15, 30, 50, 75, 100, len(base) - 1, len(base)):
        tf = tmp_path / f"fuzz_cut_{cut}.txt"
        text = base[:cut]
        tf.write_text(text, encoding="utf-8")
        check_file(tf, len(header_re.findall(text)))

    # 3. Odd headers + control characters + valid + HTML + 500 KB single-line trace
    huge_line = "A" * 500_000
    combo = (
        "=== report r_good ===\n"
        "time: 2026-11-02T00:00:00Z\nrelease: 1.0.0\ndevice: X\ncrashed: yes\n\n"
        "java.lang.NullPointerException: ok\n\tat org.acme.App.run(App.kt:1)\n\n"
        "=== report r_bad_html ===\n"
        "time: 2026-11-02T00:01:00Z\nrelease: 1.0.0\ndevice: X\ncrashed: yes\n\n"
        "<html><body>502</body></html>\n\n"
        "=== report  ===\n"
        "garbage\x00\x01\x02\n\n"
        "=== report ===\n"
        "time: not-a-date\n\n"
        "=== report r_huge ===\n"
        "time: 2026-11-02T00:02:00Z\nrelease: 1.0.0\ndevice: X\ncrashed: yes\n\n"
        f"{huge_line}\n"
    )
    combo_file = tmp_path / "fuzz_combo.txt"
    combo_file.write_text(combo, encoding="utf-8")
    check_file(combo_file, len(header_re.findall(combo)))
