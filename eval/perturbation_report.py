"""Run all perturbation scenarios with fallbacks OFF and ON.

Usage:
    python eval/perturbation_report.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for path in (ROOT / "src", ROOT / "eval", ROOT / "tests"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from crashcat.normalizer import infer_app_prefix
from eval_grouping import evaluate_matcher, load_labelled_reports
from test_perturbation import (
    _apply,
    move_first_app_method,
    rename_app_classes,
    rename_first_app_class,
    rename_first_app_method,
    shift_line_numbers,
    wrap_in_runtime_exception,
)


def build_report() -> str:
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

    lines: list[str] = []
    configs = [
        ("FALLBACKS OFF (method OFF, specific OFF)", False),
        ("FALLBACKS ON (method ON, specific ON)", True),
    ]
    for label, enabled in configs:
        lines.append(f"=== {label} ===")
        lines.append(
            f"{'Scenario':<40} {'Issues':>6} {'P':>7} {'R':>7} {'F1':>7} {'ARI':>7} {'Splits':>6} {'Merges':>6}"
        )
        lines.append("-" * 94)
        for name, data, holdout in scenarios:
            m, _ = evaluate_matcher(
                data,
                use_method_fallback=enabled,
                use_specific_fallback=enabled,
                holdout=holdout,
                seed=42,
            )
            lines.append(
                f"{name:<40} {m.num_predicted_issues:>6} {m.precision:>7.4f} {m.recall:>7.4f} "
                f"{m.f1:>7.4f} {m.ari:>7.4f} {len(m.splits):>6} {len(m.merges):>6}"
            )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    output = build_report()
    out_path = ROOT / "eval" / "perturbation_results.txt"
    out_path.write_text(output, encoding="utf-8")
    print(output, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
