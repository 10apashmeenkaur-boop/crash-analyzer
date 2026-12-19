"""Perturbation robustness tests against data/labelled-sample.txt."""

from __future__ import annotations

import re
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
EVAL_DIR = ROOT / "eval"
if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))

from eval_grouping import evaluate_matcher, load_labelled_reports
from crashcat.normalizer import infer_app_prefix, is_framework_frame
from crashcat.parser import ParseResult

_FRAME_LINE_RE = re.compile(r"^(\s*at\s+)([\w.$<>-]+)(\(([^)]*)\)\s*)$")
_FILE_LINE_RE = re.compile(r"^([^:]+):(\d+)$")


def shift_line_numbers(stack_trace: str, offset: int = 17) -> str:
    """Shift every numeric line number in stack frames by ``offset``."""
    out: list[str] = []
    for line in stack_trace.splitlines():
        match = _FRAME_LINE_RE.match(line)
        if not match:
            out.append(line)
            continue
        prefix, symbol, _, source = match.group(1), match.group(2), match.group(3), match.group(4)
        fl = _FILE_LINE_RE.match(source)
        if fl:
            new_source = f"{fl.group(1)}:{int(fl.group(2)) + offset}"
            out.append(f"{prefix}{symbol}({new_source})")
        else:
            out.append(line)
    return "\n".join(out)


def wrap_in_runtime_exception(stack_trace: str) -> str:
    """Wrap a stack trace in a synthetic outer RuntimeException Caused-by chain."""
    return (
        "java.lang.RuntimeException: Wrapper failure\n"
        "\tat android.app.ActivityThread.performLaunchActivity(ActivityThread.java:3660)\n"
        f"Caused by: {stack_trace}"
    )


def rename_app_classes(
    stack_trace: str,
    app_prefix: str,
    suffix: str = "Refactored",
) -> str:
    """Consistently rename every app class symbol in the stack trace."""
    class_map: dict[str, str] = {}

    def map_symbol(symbol: str) -> str:
        if is_framework_frame(symbol) or not symbol.startswith(app_prefix + "."):
            return symbol
        parts = symbol.split(".")
        if len(parts) < 2:
            return symbol
        pkg = ".".join(parts[:-2])
        cls = parts[-2]
        method = parts[-1]
        if cls not in class_map:
            class_map[cls] = f"{cls}{suffix}"
        return f"{pkg}.{class_map[cls]}.{method}" if pkg else f"{class_map[cls]}.{method}"

    out: list[str] = []
    for line in stack_trace.splitlines():
        match = _FRAME_LINE_RE.match(line)
        if match:
            out.append(f"{match.group(1)}{map_symbol(match.group(2))}{match.group(3)}")
        else:
            out.append(line)
    return "\n".join(out)


def rename_first_app_class(
    stack_trace: str,
    app_prefix: str,
    suffix: str = "Renamed",
) -> str:
    """Rename only the first app class encountered in the stack trace."""
    target_cls: str | None = None
    out: list[str] = []
    for line in stack_trace.splitlines():
        match = _FRAME_LINE_RE.match(line)
        if match and not is_framework_frame(match.group(2)) and match.group(2).startswith(app_prefix + "."):
            parts = match.group(2).split(".")
            if len(parts) >= 2:
                pkg = ".".join(parts[:-2])
                cls = parts[-2]
                method = parts[-1]
                if target_cls is None:
                    target_cls = cls
                if cls == target_cls:
                    new_sym = f"{pkg}.{cls}{suffix}.{method}" if pkg else f"{cls}{suffix}.{method}"
                    out.append(f"{match.group(1)}{new_sym}{match.group(3)}")
                    continue
        out.append(line)
    return "\n".join(out)


def move_first_app_method(stack_trace: str, app_prefix: str) -> str:
    """Move only the first app method to a different class in the same package."""
    moved = False
    out: list[str] = []
    for line in stack_trace.splitlines():
        match = _FRAME_LINE_RE.match(line)
        if (
            not moved
            and match
            and not is_framework_frame(match.group(2))
            and match.group(2).startswith(app_prefix + ".")
        ):
            parts = match.group(2).split(".")
            if len(parts) >= 2:
                pkg = ".".join(parts[:-2])
                method = parts[-1]
                new_sym = f"{pkg}.MovedHelper.{method}" if pkg else f"MovedHelper.{method}"
                out.append(f"{match.group(1)}{new_sym}{match.group(3)}")
                moved = True
                continue
        out.append(line)
    return "\n".join(out)


def rename_first_app_method(stack_trace: str, app_prefix: str) -> str:
    """Rename only the first app method encountered in the stack trace."""
    renamed = False
    out: list[str] = []
    for line in stack_trace.splitlines():
        match = _FRAME_LINE_RE.match(line)
        if (
            not renamed
            and match
            and not is_framework_frame(match.group(2))
            and match.group(2).startswith(app_prefix + ".")
        ):
            parts = match.group(2).split(".")
            if len(parts) >= 2:
                pkg_cls = ".".join(parts[:-1])
                method = parts[-1]
                out.append(f"{match.group(1)}{pkg_cls}.{method}V2{match.group(3)}")
                renamed = True
                continue
        out.append(line)
    return "\n".join(out)


def _apply(
    reports: list[ParseResult],
    transform: Callable[[int, str], str],
) -> list[ParseResult]:
    return [
        ParseResult(
            status=r.status,
            report_id=r.report_id,
            time=r.time,
            release=r.release,
            user=r.user,
            device=r.device,
            crashed=r.crashed,
            issue_id=r.issue_id,
            stack_trace=transform(i, r.stack_trace),
            source_file=r.source_file,
            line_number=r.line_number,
        )
        for i, r in enumerate(reports)
    ]


def test_line_number_shift_does_not_change_scores() -> None:
    sample_path = ROOT / "data" / "labelled-sample.txt"
    if not sample_path.exists():
        pytest.skip("data missing")
    reports = load_labelled_reports(sample_path)
    base, _ = evaluate_matcher(reports)
    shifted, _ = evaluate_matcher(_apply(reports, lambda _, s: shift_line_numbers(s, 17)))
    assert abs(shifted.f1 - base.f1) < 1e-9
    assert abs(shifted.ari - base.ari) < 1e-9
    assert len(shifted.merges) == 0


def test_caused_by_wrapping_does_not_change_scores() -> None:
    sample_path = ROOT / "data" / "labelled-sample.txt"
    if not sample_path.exists():
        pytest.skip("data missing")
    reports = load_labelled_reports(sample_path)
    base, _ = evaluate_matcher(reports)
    wrapped, _ = evaluate_matcher(
        _apply(reports, lambda i, s: wrap_in_runtime_exception(s) if i % 3 == 0 else s)
    )
    assert abs(wrapped.f1 - base.f1) < 1e-9
    assert abs(wrapped.ari - base.ari) < 1e-9
    assert len(wrapped.merges) == 0


def test_rename_and_refactor_perturbations_keep_zero_merges() -> None:
    sample_path = ROOT / "data" / "labelled-sample.txt"
    if not sample_path.exists():
        pytest.skip("data missing")
    reports = load_labelled_reports(sample_path)
    prefix = infer_app_prefix(r.stack_trace for r in reports)
    assert prefix is not None

    base, _ = evaluate_matcher(reports)
    assert len(base.merges) == 0

    renamed_40, _ = evaluate_matcher(
        _apply(reports, lambda i, s: rename_app_classes(s, prefix) if i % 5 < 2 else s)
    )
    assert len(renamed_40.merges) == 0
    assert renamed_40.f1 >= 0.94

    moved, _ = evaluate_matcher(
        _apply(reports, lambda i, s: move_first_app_method(s, prefix) if i % 5 < 2 else s)
    )
    assert len(moved.merges) == 0
    assert moved.f1 >= 0.96

    one_cls, _ = evaluate_matcher(
        _apply(reports, lambda i, s: rename_first_app_class(s, prefix) if i % 5 < 2 else s)
    )
    assert len(one_cls.merges) == 0
    assert one_cls.f1 >= 0.94

    one_method, _ = evaluate_matcher(
        _apply(reports, lambda i, s: rename_first_app_method(s, prefix) if i % 5 < 2 else s)
    )
    assert len(one_method.merges) == 0


if __name__ == "__main__":
    sample_path = ROOT / "data" / "labelled-sample.txt"
    reports = load_labelled_reports(sample_path)
    prefix = infer_app_prefix(r.stack_trace for r in reports)
    assert prefix is not None

    scenarios = [
        ("Unperturbed (full)", reports, False),
        ("Unperturbed (holdout, seed=42)", reports, True),
        ("Line numbers shifted (+17)", _apply(reports, lambda _, s: shift_line_numbers(s, 17)), False),
        (
            "Every 3rd wrapped in Caused by",
            _apply(reports, lambda i, s: wrap_in_runtime_exception(s) if i % 3 == 0 else s),
            False,
        ),
        (
            "40% all app classes renamed",
            _apply(reports, lambda i, s: rename_app_classes(s, prefix) if i % 5 < 2 else s),
            False,
        ),
        (
            "40% move 1 method to another class",
            _apply(reports, lambda i, s: move_first_app_method(s, prefix) if i % 5 < 2 else s),
            False,
        ),
        (
            "40% rename 1 class in stack",
            _apply(reports, lambda i, s: rename_first_app_class(s, prefix) if i % 5 < 2 else s),
            False,
        ),
        (
            "40% rename 1 method in stack",
            _apply(reports, lambda i, s: rename_first_app_method(s, prefix) if i % 5 < 2 else s),
            False,
        ),
        (
            "Combined (lines + wrap + 40% rename)",
            _apply(
                reports,
                lambda i, s: (
                    wrap_in_runtime_exception(
                        rename_app_classes(shift_line_numbers(s, 17), prefix)
                    )
                    if i % 5 < 2
                    else shift_line_numbers(s, 17)
                ),
            ),
            False,
        ),
    ]

    for label, flag in [("BEFORE (method fallback OFF)", False), ("AFTER (method fallback ON)", True)]:
        print(f"\n=== {label} ===")
        print(f"{'Scenario':<40} {'Issues':>6} {'P':>7} {'R':>7} {'F1':>7} {'ARI':>7} {'Splits':>6} {'Merges':>6}")
        print("-" * 94)
        for name, data, holdout in scenarios:
            m, _ = evaluate_matcher(data, use_method_fallback=flag, holdout=holdout, seed=42)
            print(
                f"{name:<40} {m.num_predicted_issues:>6} {m.precision:>7.4f} {m.recall:>7.4f} "
                f"{m.f1:>7.4f} {m.ari:>7.4f} {len(m.splits):>6} {len(m.merges):>6}"
            )
