"""Unit tests for normalizer, fingerprint, and matcher."""

from __future__ import annotations

import math

from crashcat.fingerprint import compute_fingerprint, format_issue_title, short_frame_name
from crashcat.matcher import SIMILARITY_THRESHOLD, IssueMatcher, frame_similarity
from crashcat.normalizer import (
    clean_message,
    collapse_repeats,
    infer_app_prefix,
    is_framework_frame,
    normalize_anonymous_numbers,
    normalize_trace,
    parse_exception_chain,
)


def test_clean_message_replaces_volatile_values() -> None:
    raw = (
        "Failed GET https://api.other.app/v2/items?id=42 for "
        "00965271-d26a-ce0a-77d3-5440fcbfb8ce at /data/user/0/org.foo/file.jpg "
        "res 0x7f090003 #7f0a01b3 ViewHolder{b1ecd7c pos=3} adapter@9f82c9b 'bad' \"key\" 1234 bytes"
    )
    cleaned = clean_message(raw)
    assert "<URL>" in cleaned
    assert "<UUID>" in cleaned
    assert "<PATH>" in cleaned
    assert "<HEX>" in cleaned
    assert "#<HEX>" in cleaned
    assert "{<HEX>" in cleaned
    assert "@<HEX>" in cleaned
    assert "'<STR>'" in cleaned
    assert '"<STR>"' in cleaned
    assert "<NUM>" in cleaned
    assert "00965271" not in cleaned
    assert "1234" not in cleaned


def test_collapse_repeats_single_and_cycle() -> None:
    single = ["a", "a", "a", "a", "b"]
    assert collapse_repeats(single) == ["a", "b"]

    cycle = ["a", "b"] * 500 + ["c"]
    assert collapse_repeats(cycle) == ["a", "b", "c"]


def test_parse_exception_chain_picks_root_cause_and_ignores_suppressed() -> None:
    trace = (
        "java.lang.RuntimeException: Unable to start activity\n"
        "\tat android.app.ActivityThread.main(ActivityThread.java:100)\n"
        "\tSuppressed: java.io.IOException: disk full\n"
        "\t\tat libcore.io.IoBridge.write(IoBridge.java:1)\n"
        "Caused by: java.lang.IllegalArgumentException: bad value 42\n"
        "\tat org.acme.app.Parser.parse(Parser.kt:12)\n"
        "\t... 4 more\n"
    )
    chain = parse_exception_chain(trace)
    assert len(chain) == 2
    assert chain[-1].exc_type == "java.lang.IllegalArgumentException"
    assert chain[-1].frames == ("org.acme.app.Parser.parse",)


def test_infer_app_prefix_is_generic() -> None:
    traces = [
        "java.lang.NullPointerException\n"
        "\tat java.lang.String.length(String.java:1)\n"
        "\tat org.widget.notes.Editor.save(Editor.kt:10)\n"
        "\tat org.widget.notes.Main.run(Main.kt:20)",
        "java.lang.IllegalStateException\n"
        "\tat org.widget.notes.Editor.open(Editor.kt:5)\n"
        "\tat android.os.Handler.dispatchMessage(Handler.java:99)",
    ]
    assert infer_app_prefix(traces) == "org.widget.notes"
    assert is_framework_frame("java.lang.String.length") is True
    assert is_framework_frame("org.widget.notes.Editor.save") is False


def test_line_numbers_ignored_by_default() -> None:
    trace_v1 = (
        "java.lang.NullPointerException: missing\n"
        "\tat org.acme.app.Repo.load(Repo.kt:10)\n"
        "\tat org.acme.app.Ui.bind(Ui.kt:20)"
    )
    trace_v2 = (
        "java.lang.NullPointerException: missing\n"
        "\tat org.acme.app.Repo.load(Repo.kt:99)\n"
        "\tat org.acme.app.Ui.bind(Ui.kt:105)"
    )
    n1 = normalize_trace(trace_v1, app_prefix="org.acme.app")
    n2 = normalize_trace(trace_v2, app_prefix="org.acme.app")
    assert compute_fingerprint(n1) == compute_fingerprint(n2)

    n1_lines = normalize_trace(trace_v1, app_prefix="org.acme.app", include_line_numbers=True)
    n2_lines = normalize_trace(trace_v2, app_prefix="org.acme.app", include_line_numbers=True)
    assert compute_fingerprint(n1_lines) != compute_fingerprint(n2_lines)


def test_format_issue_title() -> None:
    trace = normalize_trace(
        "java.lang.IllegalArgumentException: width must be > 0\n"
        "\tat org.acme.app.Widget.render(Widget.kt:12)\n",
        app_prefix="org.acme.app",
    )
    assert short_frame_name("org.acme.app.Widget.render") == "Widget.render"
    assert (
        format_issue_title(trace)
        == "IllegalArgumentException: width must be > <NUM> in Widget.render"
    )


def test_matcher_permanent_ids_and_similarity_variants() -> None:
    matcher = IssueMatcher(similarity_threshold=SIMILARITY_THRESHOLD)

    t1 = normalize_trace(
        "java.lang.OutOfMemoryError: failed 100 bytes\n"
        "\tat org.acme.app.Img.read(Img.kt:1)\n"
        "\tat org.acme.app.Img.decode(Img.kt:2)\n"
        "\tat org.acme.app.Cache.load(Cache.kt:3)\n"
        "\tat org.acme.app.Feed.bind(Feed.kt:4)\n",
        app_prefix="org.acme.app",
    )
    # One app frame changed/moved -> Jaccard = 3/5 = 0.6 >= SIMILARITY_THRESHOLD
    t2 = normalize_trace(
        "java.lang.OutOfMemoryError: failed 999 bytes\n"
        "\tat org.acme.app.Img.readStream(Img.kt:1)\n"
        "\tat org.acme.app.Img.decode(Img.kt:2)\n"
        "\tat org.acme.app.Cache.load(Cache.kt:3)\n"
        "\tat org.acme.app.Feed.bind(Feed.kt:4)\n",
        app_prefix="org.acme.app",
    )
    # Different root exception -> must NOT merge even with identical app frames
    t3 = normalize_trace(
        "java.lang.IllegalStateException: failed 999 bytes\n"
        "\tat org.acme.app.Img.readStream(Img.kt:1)\n"
        "\tat org.acme.app.Img.decode(Img.kt:2)\n"
        "\tat org.acme.app.Cache.load(Cache.kt:3)\n"
        "\tat org.acme.app.Feed.bind(Feed.kt:4)\n",
        app_prefix="org.acme.app",
    )

    assert math.isclose(frame_similarity(t1.app_frames, t2.app_frames), 0.6)

    i1 = matcher.match(t1)
    i2 = matcher.match(t2)
    i3 = matcher.match(t3)

    assert i1.issue_id == "ISS-0001"
    assert i2.issue_id == "ISS-0001"
    assert len(i1.fingerprints) == 2
    assert i1.report_count == 2

    assert i3.issue_id == "ISS-0002"
    assert i3.report_count == 1


def test_normalize_anonymous_numbers() -> None:
    assert (
        normalize_anonymous_numbers("org.acme.EditorViewModel$onTextChanged$1.invokeSuspend")
        == "org.acme.EditorViewModel$onTextChanged$N.invokeSuspend"
    )
    assert (
        normalize_anonymous_numbers("org.acme.SyncApi$push$2.call")
        == "org.acme.SyncApi$push$N.call"
    )
    # Named inner classes must remain untouched.
    assert (
        normalize_anonymous_numbers("org.acme.ApiException$Companion.from")
        == "org.acme.ApiException$Companion.from"
    )


def test_specific_message_fallback_is_strictly_gated() -> None:
    matcher = IssueMatcher()

    # Refactored top frame with same specific <UUID> message and shared normalized caller ($1 vs $2).
    t1 = normalize_trace(
        "java.lang.IllegalStateException: Record 09a9025e-6c10-2eb0-8758-9da865c6beb5 already committed\n"
        "\tat org.acme.app.Store.save(Store.kt:10)\n"
        "\tat org.acme.app.Editor$onChange$1.invoke(Editor.kt:20)",
        app_prefix="org.acme.app",
    )
    t2 = normalize_trace(
        "java.lang.IllegalStateException: Record 11b2025e-6c10-2eb0-8758-9da865c6beb5 already committed\n"
        "\tat org.acme.app.Repo.persist(Repo.kt:10)\n"
        "\tat org.acme.app.Editor$onChange$2.invoke(Editor.kt:20)",
        app_prefix="org.acme.app",
    )
    i1 = matcher.match(t1)
    i2 = matcher.match(t2)
    assert i1.issue_id == i2.issue_id
    assert len(i1.fingerprints) == 2

    # Same specific message, NO shared caller frame -> must NOT merge.
    t3 = normalize_trace(
        "java.lang.IllegalStateException: Record 22c3025e-6c10-2eb0-8758-9da865c6beb5 already committed\n"
        "\tat org.acme.app.Other.run(Other.kt:1)\n"
        "\tat org.acme.app.Screen.open(Screen.kt:2)",
        app_prefix="org.acme.app",
    )
    i3 = matcher.match(t3)
    assert i3.issue_id != i1.issue_id

    # Now two existing issues share the same (exception, message) -> fallback disabled for it.
    t4 = normalize_trace(
        "java.lang.IllegalStateException: Record 33d4025e-6c10-2eb0-8758-9da865c6beb5 already committed\n"
        "\tat org.acme.app.Another.exec(Another.kt:1)\n"
        "\tat org.acme.app.Editor$onChange$3.invoke(Editor.kt:20)",
        app_prefix="org.acme.app",
    )
    i4 = matcher.match(t4)
    assert i4.issue_id not in (i1.issue_id, i3.issue_id)

    # Distinct callers sharing only the top helper frame (not renamed) -> must NOT merge.
    t5 = normalize_trace(
        "java.lang.IllegalStateException: Item 44e5025e-6c10-2eb0-8758-9da865c6beb5 invalid\n"
        "\tat org.acme.app.Helper.check(Helper.kt:5)\n"
        "\tat org.acme.app.ScreenA.load(ScreenA.kt:10)",
        app_prefix="org.acme.app",
    )
    t6 = normalize_trace(
        "java.lang.IllegalStateException: Item 55f6025e-6c10-2eb0-8758-9da865c6beb5 invalid\n"
        "\tat org.acme.app.Helper.check(Helper.kt:5)\n"
        "\tat org.acme.app.ScreenB.save(ScreenB.kt:20)",
        app_prefix="org.acme.app",
    )
    assert matcher.match(t5).issue_id != matcher.match(t6).issue_id


def test_infer_app_prefix_two_packages_and_framework_override() -> None:
    traces = [
        "java.lang.IllegalStateException: declined\n"
        "\tat io.acme.payments.Stripe.charge(Stripe.java:10)\n"
        "\tat java.lang.Thread.run(Thread.java:1)",
        "java.lang.SecurityException: bad token\n"
        "\tat io.acme.auth.TokenVerifier.check(TokenVerifier.java:20)\n"
        "\tat java.lang.Thread.run(Thread.java:1)",
    ]
    assert infer_app_prefix(traces) == "io.acme"

    # Explicit app_prefix must win even if it falls under a framework prefix.
    n = normalize_trace(
        "java.lang.RuntimeException: boom\n"
        "\tat com.google.myapp.Main.run(Main.java:5)\n"
        "\tat java.lang.Object.wait(Object.java:1)",
        app_prefix="com.google.myapp",
    )
    assert n.app_frames == ("com.google.myapp.Main.run",)
