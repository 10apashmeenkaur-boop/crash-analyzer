"""Adversarial tests for crash grouping rules (false merges & false splits)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
EVAL_DIR = ROOT / "eval"
if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))

from eval_grouping import evaluate_matcher, load_labelled_reports

from crashcat.matcher import SIMILARITY_THRESHOLD, IssueMatcher
from crashcat.normalizer import infer_app_prefix, normalize_trace


def _norm(trace: str, prefix: str = "org.acme.app"):
    return normalize_trace(trace, app_prefix=prefix)


def test_unrelated_crashes_with_similar_helper_frames_do_not_merge() -> None:
    matcher = IssueMatcher(similarity_threshold=SIMILARITY_THRESHOLD)

    # Same exception, same top helper frame, different callers & different messages.
    t1 = _norm(
        "java.lang.IllegalArgumentException: Invalid date format\n"
        "\tat org.acme.app.util.Validator.check(Validator.kt:12)\n"
        "\tat org.acme.app.profile.ProfileEditor.save(ProfileEditor.kt:44)\n"
        "\tat org.acme.app.profile.ProfileScreen.onSubmit(ProfileScreen.kt:90)"
    )
    t2 = _norm(
        "java.lang.IllegalArgumentException: Invalid email address\n"
        "\tat org.acme.app.util.Validator.check(Validator.kt:12)\n"
        "\tat org.acme.app.auth.SignupForm.validate(SignupForm.kt:33)\n"
        "\tat org.acme.app.auth.SignupScreen.onNext(SignupScreen.kt:71)"
    )
    # Jaccard = 1/5 = 0.20 < 0.50 -> must stay separate.
    assert matcher.match(t1).issue_id != matcher.match(t2).issue_id


def test_multiple_equally_similar_candidates_is_deterministic() -> None:
    def run_once() -> str:
        matcher = IssueMatcher(similarity_threshold=SIMILARITY_THRESHOLD)
        # cand1 and cand2 have Jaccard = 2/6 = 0.33 < 0.50 -> distinct issues.
        cand1 = _norm(
            "java.lang.IllegalStateException: state error A\n"
            "\tat org.acme.app.A.step1(A.kt:1)\n"
            "\tat org.acme.app.A.step2(A.kt:2)\n"
            "\tat org.acme.app.Shared.mid(Shared.kt:3)\n"
            "\tat org.acme.app.Shared.root(Shared.kt:4)"
        )
        cand2 = _norm(
            "java.lang.IllegalStateException: state error B\n"
            "\tat org.acme.app.B.step1(B.kt:1)\n"
            "\tat org.acme.app.B.step2(B.kt:2)\n"
            "\tat org.acme.app.Shared.mid(Shared.kt:3)\n"
            "\tat org.acme.app.Shared.root(Shared.kt:4)"
        )
        # probe shares step1(A/B)? No — shares A.step2 + Shared.mid + Shared.root? Better:
        # Jaccard(probe, cand1) = 3/6 = 0.50 and Jaccard(probe, cand2) = 3/6 = 0.50?
        # Use 2 unique frames each + 2 shared + 1 shared with each -> exact tie at 0.50.
        probe = _norm(
            "java.lang.IllegalStateException: state error C\n"
            "\tat org.acme.app.A.step2(A.kt:2)\n"
            "\tat org.acme.app.B.step2(B.kt:2)\n"
            "\tat org.acme.app.Shared.mid(Shared.kt:3)\n"
            "\tat org.acme.app.Shared.root(Shared.kt:4)"
        )
        i1 = matcher.match(cand1)
        i2 = matcher.match(cand2)
        assert i1.issue_id != i2.issue_id
        # Both cand1 and cand2 have exact Jaccard 3/5 = 0.60 with probe (tie).
        return matcher.match(probe).issue_id

    first = run_once()
    second = run_once()
    assert first == second == "ISS-0001"


def test_missing_app_frames_group_by_framework_frames_safely() -> None:
    matcher = IssueMatcher(similarity_threshold=SIMILARITY_THRESHOLD)

    fw1 = _norm(
        "java.lang.OutOfMemoryError: Java heap space\n"
        "\tat java.util.Arrays.copyOf(Arrays.java:3512)\n"
        "\tat java.io.ByteArrayOutputStream.grow(ByteArrayOutputStream.java:114)"
    )
    fw2 = _norm(
        "java.lang.OutOfMemoryError: Java heap space\n"
        "\tat java.util.Arrays.copyOf(Arrays.java:3599)\n"
        "\tat java.io.ByteArrayOutputStream.grow(ByteArrayOutputStream.java:130)"
    )
    fw_other = _norm(
        "java.lang.IllegalStateException: Closed\n"
        "\tat java.nio.channels.SocketChannel.read(SocketChannel.java:100)"
    )
    assert fw1.app_frames == ()
    assert matcher.match(fw1).issue_id == matcher.match(fw2).issue_id
    assert matcher.match(fw_other).issue_id != matcher.match(fw1).issue_id


def test_renamed_method_on_same_long_stack_still_matches() -> None:
    matcher = IssueMatcher(similarity_threshold=SIMILARITY_THRESHOLD)

    v1 = _norm(
        "java.lang.NullPointerException: missing item\n"
        "\tat org.acme.app.Feed.renderItem(Feed.kt:10)\n"
        "\tat org.acme.app.Feed.bind(Feed.kt:20)\n"
        "\tat org.acme.app.Screen.draw(Screen.kt:30)\n"
        "\tat org.acme.app.App.start(App.kt:40)"
    )
    v2 = _norm(
        "java.lang.NullPointerException: missing item\n"
        "\tat org.acme.app.Feed.renderRow(Feed.kt:10)\n"
        "\tat org.acme.app.Feed.bind(Feed.kt:20)\n"
        "\tat org.acme.app.Screen.draw(Screen.kt:30)\n"
        "\tat org.acme.app.App.start(App.kt:40)"
    )
    # Jaccard = 3/5 = 0.60 >= 0.50 -> matches cleanly.
    assert matcher.match(v1).issue_id == matcher.match(v2).issue_id


def test_non_unique_generic_message_does_not_merge_distinct_call_paths() -> None:
    matcher = IssueMatcher(similarity_threshold=SIMILARITY_THRESHOLD)

    g1 = _norm(
        "java.lang.IllegalArgumentException: Required value was null.\n"
        "\tat org.acme.app.reminders.Scheduler.schedule(Scheduler.kt:20)\n"
        "\tat org.acme.app.reminders.BootReceiver.onReceive(BootReceiver.kt:10)"
    )
    g2 = _norm(
        "java.lang.IllegalArgumentException: Required value was null.\n"
        "\tat org.acme.app.sync.SyncWorker.mergeRemote(SyncWorker.kt:55)\n"
        "\tat org.acme.app.sync.SyncWorker.doWork(SyncWorker.kt:30)"
    )
    assert matcher.match(g1).issue_id != matcher.match(g2).issue_id


def test_empty_message_same_method_name_different_classes_false_merge_guard() -> None:
    """Adversarial check: two unrelated NPEs with empty message and generic method name."""
    matcher = IssueMatcher(similarity_threshold=SIMILARITY_THRESHOLD)

    e1 = _norm(
        "java.lang.NullPointerException\n"
        "\tat org.acme.app.billing.InvoiceRepo.load(InvoiceRepo.kt:10)\n"
        "\tat org.acme.app.billing.BillingScreen.open(BillingScreen.kt:20)"
    )
    e2 = _norm(
        "java.lang.NullPointerException\n"
        "\tat org.acme.app.profile.AvatarCache.load(AvatarCache.kt:10)\n"
        "\tat org.acme.app.profile.ProfileScreen.open(ProfileScreen.kt:20)"
    )
    # Unrelated packages/classes that happen to use common method names (load, open)
    # with NO exception message must NOT merge!
    assert matcher.match(e1).issue_id != matcher.match(e2).issue_id


def test_different_report_order_keeps_zero_merges_and_high_f1() -> None:
    sample_path = ROOT / "data" / "labelled-sample.txt"
    if not sample_path.exists():
        pytest.skip("data missing")

    reports = load_labelled_reports(sample_path)
    fwd, _ = evaluate_matcher(reports)
    rev, _ = evaluate_matcher(list(reversed(reports)))

    assert len(fwd.merges) == 0
    assert len(rev.merges) == 0
    assert fwd.f1 >= 0.99
    assert rev.f1 >= 0.98


def test_different_app_packages_stay_separate() -> None:
    traces_a = [
        "java.lang.IllegalStateException: timeout\n"
        "\tat io.alpha.net.Client.send(Client.java:10)",
        "java.lang.IllegalStateException: timeout\n"
        "\tat io.alpha.sync.Worker.run(Worker.java:20)",
    ]
    traces_b = [
        "java.lang.IllegalStateException: timeout\n"
        "\tat com.beta.http.Client.send(Client.java:10)",
        "java.lang.IllegalStateException: timeout\n"
        "\tat com.beta.jobs.Worker.run(Worker.java:20)",
    ]
    assert infer_app_prefix(traces_a) == "io.alpha"
    assert infer_app_prefix(traces_b) == "com.beta"
    m_a = IssueMatcher()
    m_b = IssueMatcher()
    assert m_a.match(normalize_trace(traces_a[0], app_prefix="io.alpha")).issue_id == "ISS-0001"
    assert m_b.match(normalize_trace(traces_b[0], app_prefix="com.beta")).issue_id == "ISS-0001"
