"""Evaluate crash report grouping against labelled ground truth.

Usage:
    python eval/eval_grouping.py
    python eval/eval_grouping.py --holdout --seed 42
"""

from __future__ import annotations

import argparse
import math
import random
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

# Allow running directly as `python eval/eval_grouping.py` without installing first.
_ROOT = Path(__file__).resolve().parent.parent
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from crashcat.matcher import IssueMatcher, SIMILARITY_THRESHOLD
from crashcat.normalizer import infer_app_prefix, normalize_trace
from crashcat.parser import ParseResult, parse_file

_FRAME_RE = re.compile(r"^\s*at\s+([^\s(]+)")


@dataclass(frozen=True)
class SplitIssue:
    """A true issue whose reports were spread across multiple predicted groups."""

    true_issue: str
    total_reports: int
    predicted_groups: tuple[tuple[str, int, tuple[str, ...]], ...]


@dataclass(frozen=True)
class MergedGroup:
    """A predicted group that combines reports from multiple true issues."""

    predicted_group: str
    total_reports: int
    true_issues: tuple[tuple[str, int, tuple[str, ...]], ...]


@dataclass(frozen=True)
class EvalMetrics:
    """Clustering quality metrics and error breakdown."""

    num_reports: int
    num_true_issues: int
    num_predicted_issues: int
    precision: float
    recall: float
    f1: float
    ari: float
    splits: tuple[SplitIssue, ...]
    merges: tuple[MergedGroup, ...]


def baseline_group_key(stack_trace: str) -> str:
    """Simple baseline key: exception type + top stack frame symbol."""
    lines = [ln for ln in stack_trace.splitlines() if ln.strip()]
    if not lines:
        return "UNKNOWN|<no-frame>"

    first_line = lines[0].strip()
    exc_type = first_line.split(":", 1)[0].strip() or "UNKNOWN"

    top_frame = "<no-frame>"
    for line in lines[1:]:
        match = _FRAME_RE.match(line)
        if match:
            top_frame = match.group(1)
            break

    return f"{exc_type}|{top_frame}"


def score_grouping(
    true_labels: Mapping[str, str],
    pred_labels: Mapping[str, str],
    *,
    max_examples: int = 3,
) -> EvalMetrics:
    """Compute pairwise P/R/F1, Adjusted Rand Index, splits, and merges.

    Both mappings are keyed by report ID. Only report IDs present in
    ``true_labels`` are evaluated (missing predictions default to unique
    singleton groups named ``__missing__:<report_id>``).
    """
    report_ids = sorted(true_labels.keys())
    n = len(report_ids)
    if n == 0:
        return EvalMetrics(
            num_reports=0,
            num_true_issues=0,
            num_predicted_issues=0,
            precision=1.0,
            recall=1.0,
            f1=1.0,
            ari=1.0,
            splits=(),
            merges=(),
        )

    contingency: dict[tuple[str, str], int] = Counter()
    true_counts: dict[str, int] = Counter()
    pred_counts: dict[str, int] = Counter()

    true_to_pred: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    pred_to_true: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))

    for rid in report_ids:
        t = true_labels[rid]
        p = pred_labels.get(rid, f"__missing__:{rid}")
        contingency[(t, p)] += 1
        true_counts[t] += 1
        pred_counts[p] += 1
        true_to_pred[t][p].append(rid)
        pred_to_true[p][t].append(rid)

    tp = sum(math.comb(c, 2) for c in contingency.values())
    sum_true = sum(math.comb(c, 2) for c in true_counts.values())
    sum_pred = sum(math.comb(c, 2) for c in pred_counts.values())
    total_pairs = math.comb(n, 2)

    if sum_pred == 0:
        precision = 1.0 if sum_true == 0 else 0.0
    else:
        precision = tp / sum_pred

    if sum_true == 0:
        recall = 1.0 if sum_pred == 0 else 0.0
    else:
        recall = tp / sum_true

    f1 = (2.0 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0

    if total_pairs == 0:
        ari = 1.0
    else:
        expected = (sum_true * sum_pred) / total_pairs
        max_index = 0.5 * (sum_true + sum_pred)
        denom = max_index - expected
        if denom == 0:
            ari = 1.0 if tp == expected else 0.0
        else:
            ari = (tp - expected) / denom

    splits: list[SplitIssue] = []
    for t_issue, p_map in sorted(true_to_pred.items()):
        if len(p_map) > 1:
            entries = tuple(
                (p_key, len(rids), tuple(rids[:max_examples]))
                for p_key, rids in sorted(p_map.items(), key=lambda kv: (-len(kv[1]), kv[0]))
            )
            splits.append(
                SplitIssue(
                    true_issue=t_issue,
                    total_reports=true_counts[t_issue],
                    predicted_groups=entries,
                )
            )

    merges: list[MergedGroup] = []
    for p_group, t_map in sorted(pred_to_true.items()):
        if len(t_map) > 1:
            entries = tuple(
                (t_key, len(rids), tuple(rids[:max_examples]))
                for t_key, rids in sorted(t_map.items(), key=lambda kv: (-len(kv[1]), kv[0]))
            )
            merges.append(
                MergedGroup(
                    predicted_group=p_group,
                    total_reports=pred_counts[p_group],
                    true_issues=entries,
                )
            )

    return EvalMetrics(
        num_reports=n,
        num_true_issues=len(true_counts),
        num_predicted_issues=len(pred_counts),
        precision=precision,
        recall=recall,
        f1=f1,
        ari=ari,
        splits=tuple(splits),
        merges=tuple(merges),
    )


def select_holdout_issues(
    true_issues: Sequence[str] | set[str],
    *,
    seed: int = 42,
) -> set[str]:
    """Deterministically select half of the true issue IDs for holdout scoring."""
    unique_sorted = sorted(set(true_issues))
    rng = random.Random(seed)
    k = len(unique_sorted) // 2
    return set(rng.sample(unique_sorted, k))


def load_labelled_reports(path: Path) -> list[ParseResult]:
    """Load valid reports that carry a ground-truth ``issue_id``."""
    reports: list[ParseResult] = []
    for result in parse_file(path):
        if result.status == "valid" and result.report_id and result.issue_id:
            reports.append(result)
    return reports


def evaluate_grouper(
    reports: Sequence[ParseResult],
    grouper: Callable[[str], str],
    *,
    holdout: bool = False,
    seed: int = 42,
) -> EvalMetrics:
    """Run ``grouper`` on labelled reports and return evaluation metrics."""
    true_all: dict[str, str] = {}
    pred_all: dict[str, str] = {}
    for report in reports:
        assert report.report_id is not None
        assert report.issue_id is not None
        true_all[report.report_id] = report.issue_id
        pred_all[report.report_id] = grouper(report.stack_trace)

    if holdout:
        selected = select_holdout_issues(set(true_all.values()), seed=seed)
        true_eval = {rid: iid for rid, iid in true_all.items() if iid in selected}
        pred_eval = {rid: pred_all[rid] for rid in true_eval}
    else:
        true_eval = true_all
        pred_eval = pred_all

    return score_grouping(true_eval, pred_eval)


def format_report(metrics: EvalMetrics, *, label: str = "baseline") -> str:
    """Format evaluation metrics as a human-readable report."""
    lines: list[str] = [
        f"=== Evaluation: {label} ===",
        f"Reports scored:   {metrics.num_reports}",
        f"True issues:      {metrics.num_true_issues}",
        f"Predicted issues: {metrics.num_predicted_issues}",
        f"Pairwise P:       {metrics.precision:.4f}",
        f"Pairwise R:       {metrics.recall:.4f}",
        f"Pairwise F1:      {metrics.f1:.4f}",
        f"ARI:              {metrics.ari:.4f}",
        "",
        f"Split true issues ({len(metrics.splits)}):",
    ]
    if not metrics.splits:
        lines.append("  (none)")
    else:
        for split in metrics.splits:
            lines.append(
                f"  - {split.true_issue} ({split.total_reports} reports -> {len(split.predicted_groups)} groups)"
            )
            for p_key, count, examples in split.predicted_groups:
                ex = ", ".join(examples)
                lines.append(f"      * {p_key} ({count}): [{ex}]")

    lines.append("")
    lines.append(f"Merged predicted issues ({len(metrics.merges)}):")
    if not metrics.merges:
        lines.append("  (none)")
    else:
        for merge in metrics.merges:
            lines.append(
                f"  - {merge.predicted_group} ({merge.total_reports} reports <- {len(merge.true_issues)} true issues)"
            )
            for t_issue, count, examples in merge.true_issues:
                ex = ", ".join(examples)
                lines.append(f"      * {t_issue} ({count}): [{ex}]")

    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="eval_grouping",
        description="Evaluate crash report grouping against labelled ground truth.",
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=_ROOT / "data" / "labelled-sample.txt",
        help="Path to labelled sample file (default: data/labelled-sample.txt).",
    )
    parser.add_argument(
        "--holdout",
        action="store_true",
        help="Score only a seeded random half of the true issues.",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed used with --holdout (default: 42).",
    )
    return parser


def evaluate_matcher(
    reports: Sequence[ParseResult],
    *,
    include_line_numbers: bool = False,
    clean_messages: bool = True,
    use_similarity: bool = True,
    use_method_fallback: bool = True,
    use_specific_fallback: bool = True,
    use_message: bool = True,
    similarity_threshold: float = SIMILARITY_THRESHOLD,
    holdout: bool = False,
    seed: int = 42,
) -> tuple[EvalMetrics, IssueMatcher]:
    """Run ``IssueMatcher`` on labelled reports and return metrics and matcher state."""
    app_prefix = infer_app_prefix(r.stack_trace for r in reports)
    matcher = IssueMatcher(
        similarity_threshold=similarity_threshold,
        use_similarity=use_similarity,
        use_method_fallback=use_method_fallback,
        use_specific_fallback=use_specific_fallback,
        use_message=use_message,
    )

    true_all: dict[str, str] = {}
    pred_all: dict[str, str] = {}
    for report in reports:
        assert report.report_id is not None
        assert report.issue_id is not None
        trace = normalize_trace(
            report.stack_trace,
            app_prefix=app_prefix,
            include_line_numbers=include_line_numbers,
            clean_messages=clean_messages,
        )
        issue = matcher.match(trace)
        true_all[report.report_id] = report.issue_id
        pred_all[report.report_id] = issue.issue_id

    if holdout:
        selected = select_holdout_issues(set(true_all.values()), seed=seed)
        true_eval = {rid: iid for rid, iid in true_all.items() if iid in selected}
        pred_eval = {rid: pred_all[rid] for rid in true_eval}
    else:
        true_eval = true_all
        pred_eval = pred_all

    return score_grouping(true_eval, pred_eval), matcher


def format_ablation_table(reports: Sequence[ParseResult], *, holdout: bool, seed: int) -> str:
    """Compare F1/ARI across key normalizer and matcher settings."""
    configs = [
        ("Full (no lines, clean msg, sim ON)", False, True, True),
        ("With line numbers", True, True, True),
        ("Without message cleaning", False, False, True),
        ("Without similarity matching", False, True, False),
    ]
    lines = [
        "",
        "=== Ablation Table ===",
        f"{'Configuration':<36} {'Issues':>6} {'P':>7} {'R':>7} {'F1':>7} {'ARI':>7}",
        "-" * 74,
    ]
    for name, inc_lines, clean_msg, use_sim in configs:
        m, _ = evaluate_matcher(
            reports,
            include_line_numbers=inc_lines,
            clean_messages=clean_msg,
            use_similarity=use_sim,
            holdout=holdout,
            seed=seed,
        )
        lines.append(
            f"{name:<36} {m.num_predicted_issues:>6} "
            f"{m.precision:>7.4f} {m.recall:>7.4f} {m.f1:>7.4f} {m.ari:>7.4f}"
        )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    reports = load_labelled_reports(args.input)

    base_metrics = evaluate_grouper(
        reports,
        baseline_group_key,
        holdout=args.holdout,
        seed=args.seed,
    )
    suffix = f" [holdout, seed={args.seed}]" if args.holdout else ""
    print(format_report(base_metrics, label=f"baseline (exception + top frame){suffix}"))
    print()

    real_metrics, matcher = evaluate_matcher(
        reports,
        holdout=args.holdout,
        seed=args.seed,
    )
    print(format_report(real_metrics, label=f"crashcat matcher{suffix}"))
    print(
        f"\nInferred app prefix: {infer_app_prefix(r.stack_trace for r in reports)} "
        f"| Total issues created: {len(matcher.issues)}"
    )
    print(format_ablation_table(reports, holdout=args.holdout, seed=args.seed))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
