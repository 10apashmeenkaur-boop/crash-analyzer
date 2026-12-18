"""Fingerprinting and human-readable title generation for crash traces."""

from __future__ import annotations

import hashlib

from crashcat.normalizer import NormalizedTrace

DEFAULT_TOP_FRAMES = 5
MAX_TITLE_MESSAGE_LEN = 80


def short_frame_name(frame: str) -> str:
    """Convert ``com.example.pkg.Outer$Inner.method`` to ``Outer$Inner.method``."""
    symbol = frame.split(":", 1)[0]
    parts = symbol.split(".")
    if len(parts) >= 2:
        return f"{parts[-2]}.{parts[-1]}"
    return symbol


def compute_fingerprint(
    trace: NormalizedTrace,
    *,
    top_n_frames: int = DEFAULT_TOP_FRAMES,
    use_message: bool = True,
) -> str:
    """Compute a deterministic SHA-256 hex fingerprint (16 chars) for a normalized trace."""
    frames = trace.app_frames if trace.app_frames else trace.framework_frames
    selected_frames = frames[:top_n_frames]

    parts: list[str] = [trace.root_exception]
    if use_message:
        parts.append(trace.cleaned_message)
    parts.extend(selected_frames)

    payload = "\n".join(parts).encode("utf-8", errors="replace")
    return hashlib.sha256(payload).hexdigest()[:16]


def format_issue_title(trace: NormalizedTrace) -> str:
    """Build a concise title: ``ExceptionType: cleaned message in Class.method``."""
    title = trace.root_exception_short
    if trace.cleaned_message:
        msg = trace.cleaned_message
        if len(msg) > MAX_TITLE_MESSAGE_LEN:
            msg = msg[: MAX_TITLE_MESSAGE_LEN - 3].rstrip() + "..."
        title = f"{title}: {msg}"

    frames = trace.app_frames if trace.app_frames else trace.framework_frames
    if frames:
        title = f"{title} in {short_frame_name(frames[0])}"

    return title
