"""Unit tests for eval/eval_grouping.py scoring and baseline logic."""

from __future__ import annotations

import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVAL_DIR = ROOT / "eval"
if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))

from eval_grouping import (
    baseline_group_key,
    score_grouping,
    select_holdout_issues,
)


def test_perfect_grouping() -> None:
    true = {"r1": "A", "r2": "A", "r3": "B", "r4": "B", "r5": "C"}
    pred = {"r1": "g1", "r2": "g1", "r3": "g2", "r4": "g2", "r5": "g3"}

    m = score_grouping(true, pred)
    assert m.num_reports == 5
    assert m.num_true_issues == 3
    assert m.num_predicted_issues == 3
    assert math.isclose(m.precision, 1.0)
    assert math.isclose(m.recall, 1.0)
    assert math.isclose(m.f1, 1.0)
    assert math.isclose(m.ari, 1.0)
    assert m.splits == ()
    assert m.merges == ()


def test_all_merged_into_one_group() -> None:
    true = {"r1": "A", "r2": "A", "r3": "B", "r4": "B"}
    pred = {"r1": "g", "r2": "g", "r3": "g", "r4": "g"}

    # True pairs: (r1,r2), (r3,r4) -> 2
    # Pred pairs: C(4,2) = 6, TP = 2 -> P = 2/6, R = 1.0, F1 = 0.5, ARI = 0.0
    m = score_grouping(true, pred)
    assert math.isclose(m.precision, 2 / 6)
    assert math.isclose(m.recall, 1.0)
    assert math.isclose(m.f1, 0.5)
    assert math.isclose(m.ari, 0.0)
    assert m.splits == ()
    assert len(m.merges) == 1
    assert m.merges[0].predicted_group == "g"
    assert m.merges[0].total_reports == 4


def test_all_split_into_singletons() -> None:
    true = {"r1": "A", "r2": "A", "r3": "B", "r4": "B"}
    pred = {"r1": "p1", "r2": "p2", "r3": "p3", "r4": "p4"}

    m = score_grouping(true, pred)
    assert math.isclose(m.precision, 0.0)
    assert math.isclose(m.recall, 0.0)
    assert math.isclose(m.f1, 0.0)
    assert math.isclose(m.ari, 0.0)
    assert len(m.splits) == 2
    assert {s.true_issue for s in m.splits} == {"A", "B"}
    assert m.merges == ()


def test_mixed_split_and_merge() -> None:
    # True: A={r1,r2,r3}, B={r4,r5}  -> sum_true = C(3,2)+C(2,2) = 4
    # Pred: g1={r1,r2}, g2={r3,r4}, g3={r5} -> sum_pred = C(2,2)+C(2,2) = 2
    # TP = (r1,r2) -> 1
    # P = 1/2 = 0.5, R = 1/4 = 0.25, F1 = 2*(0.5*0.25)/(0.75) = 1/3
    # expected = (4*2)/C(5,2) = 0.8, max_index = 0.5*(4+2) = 3.0
    # ARI = (1 - 0.8) / (3.0 - 0.8) = 0.2 / 2.2
    true = {"r1": "A", "r2": "A", "r3": "A", "r4": "B", "r5": "B"}
    pred = {"r1": "g1", "r2": "g1", "r3": "g2", "r4": "g2", "r5": "g3"}

    m = score_grouping(true, pred)
    assert math.isclose(m.precision, 0.5)
    assert math.isclose(m.recall, 0.25)
    assert math.isclose(m.f1, 1 / 3)
    assert math.isclose(m.ari, 0.2 / 2.2)

    assert {s.true_issue for s in m.splits} == {"A", "B"}
    assert len(m.merges) == 1
    assert m.merges[0].predicted_group == "g2"
    assert {ti for ti, _, _ in m.merges[0].true_issues} == {"A", "B"}


def test_empty_input() -> None:
    m = score_grouping({}, {})
    assert m.num_reports == 0
    assert math.isclose(m.f1, 1.0)
    assert math.isclose(m.ari, 1.0)


def test_holdout_is_seeded_and_half() -> None:
    issues = [f"issue-{i:02d}" for i in range(10)]
    h1 = select_holdout_issues(issues, seed=42)
    h2 = select_holdout_issues(issues, seed=42)
    h3 = select_holdout_issues(issues, seed=99)
    assert h1 == h2
    assert len(h1) == 5
    assert h1 != h3


def test_baseline_group_key() -> None:
    trace = (
        "java.lang.NullPointerException: Attempt to invoke method\n"
        "\tat com.example.FeedAdapter.bind(FeedAdapter.kt:88)\n"
        "\tat android.view.View.draw(View.java:100)"
    )
    assert (
        baseline_group_key(trace)
        == "java.lang.NullPointerException|com.example.FeedAdapter.bind"
    )
    assert baseline_group_key("java.io.IOException: closed") == "java.io.IOException|<no-frame>"
    assert baseline_group_key("") == "UNKNOWN|<no-frame>"


def test_missing_predictions_treated_as_singletons() -> None:
    true = {"r1": "A", "r2": "A", "r3": "B"}
    pred = {"r1": "g1", "r3": "g2"}  # r2 missing from predictions

    m = score_grouping(true, pred)
    assert m.num_reports == 3
    assert m.num_predicted_issues == 3
    assert math.isclose(m.precision, 0.0)
    assert math.isclose(m.recall, 0.0)
    assert math.isclose(m.f1, 0.0)
    assert math.isclose(m.ari, 0.0)
    assert {s.true_issue for s in m.splits} == {"A"}


def test_extra_predictions_not_in_true_labels_are_ignored() -> None:
    true = {"r1": "A", "r2": "A"}
    pred = {"r1": "g1", "r2": "g1", "r_extra": "g1"}

    m = score_grouping(true, pred)
    assert m.num_reports == 2
    assert math.isclose(m.precision, 1.0)
    assert math.isclose(m.recall, 1.0)
    assert math.isclose(m.f1, 1.0)
    assert math.isclose(m.ari, 1.0)


def test_singleton_and_degenerate_edge_cases() -> None:
    # Single report (0 pairs)
    m_one = score_grouping({"r1": "A"}, {"r1": "g1"})
    assert m_one.num_reports == 1
    assert math.isclose(m_one.precision, 1.0)
    assert math.isclose(m_one.recall, 1.0)
    assert math.isclose(m_one.f1, 1.0)
    assert math.isclose(m_one.ari, 1.0)

    # All true singletons & all predicted singletons
    m_sing = score_grouping({"r1": "A", "r2": "B", "r3": "C"}, {"r1": "p1", "r2": "p2", "r3": "p3"})
    assert math.isclose(m_sing.precision, 1.0)
    assert math.isclose(m_sing.recall, 1.0)
    assert math.isclose(m_sing.f1, 1.0)
    assert math.isclose(m_sing.ari, 1.0)

    # All true singletons vs all predicted in one group
    m_over = score_grouping({"r1": "A", "r2": "B", "r3": "C"}, {"r1": "g", "r2": "g", "r3": "g"})
    assert math.isclose(m_over.precision, 0.0)
    assert math.isclose(m_over.recall, 0.0)
    assert math.isclose(m_over.f1, 0.0)
    assert math.isclose(m_over.ari, 0.0)
    assert len(m_over.merges) == 1

    # Everything in one true issue and one predicted group (denom == 0)
    m_all = score_grouping({"r1": "A", "r2": "A", "r3": "A"}, {"r1": "g", "r2": "g", "r3": "g"})
    assert math.isclose(m_all.precision, 1.0)
    assert math.isclose(m_all.recall, 1.0)
    assert math.isclose(m_all.f1, 1.0)
    assert math.isclose(m_all.ari, 1.0)
