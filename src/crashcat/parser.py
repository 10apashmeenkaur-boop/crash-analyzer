"""Tolerant streaming parser for crash report files."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, TextIO

Status = Literal["valid", "duplicate", "invalid"]

# Matches a report start line:
#   === report <ID> ===   -> group(1) is <ID>
#   === report  ===       -> group(1) is None (malformed, missing ID)
#   === report ===        -> group(1) is None (malformed, missing ID)
_REPORT_HEADER_RE = re.compile(r"^=== report(?:[ \t]+([^\s=]+))?[ \t]*===[ \t]*$")

# Header key: value line (allows empty value so we can detect truncated fields).
_HEADER_FIELD_RE = re.compile(r"^([a-zA-Z0-9_-]+):[ \t]*(.*)$")

# Full ISO-8601 datetime (with optional fractional seconds and timezone).
_ISO_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?$"
)

# Simple check for HTML/XML error pages sent instead of a stack trace.
_HTML_TAG_RE = re.compile(
    r"^\s*<(?:!doctype|html|head|body|title|h[1-6]|div|p|span|pre|script|style|xml)\b",
    re.IGNORECASE,
)

# Valid values for the `crashed` header.
_CRASHED_VALUES = {"yes", "no"}


@dataclass(frozen=True)
class ParseResult:
    """Result of parsing a single report block."""

    status: Status
    report_id: str | None = None
    time: str | None = None
    release: str | None = None
    user: str | None = None
    device: str | None = None
    crashed: bool | None = None
    issue_id: str | None = None
    stack_trace: str = ""
    raw_lines: tuple[str, ...] = field(default_factory=tuple, repr=False)
    reason: str | None = None
    source_file: str | None = None
    line_number: int = 0


@dataclass
class ParseCounts:
    """Aggregate counts returned when parsing a file or stream."""

    valid: int = 0
    duplicate: int = 0
    invalid: int = 0

    @property
    def total(self) -> int:
        return self.valid + self.duplicate + self.invalid


def parse_timestamp(value: str | None) -> str | None:
    """Parse an ISO-8601 datetime and return a normalised UTC string, else None."""
    if not value:
        return None
    cleaned = value.strip()
    if not _ISO_DATETIME_RE.match(cleaned):
        return None
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    if dt.microsecond:
        return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _looks_like_html(text: str) -> bool:
    return bool(_HTML_TAG_RE.match(text))


def _is_valid_stack_trace(body_lines: list[str]) -> tuple[bool, str, str | None]:
    """Check whether the body lines form a usable non-empty, non-HTML stack trace.

    Returns (is_valid, normalized_body, error_reason).
    """
    # Trim leading and trailing blank lines while preserving internal formatting.
    start = 0
    end = len(body_lines)
    while start < end and not body_lines[start].strip():
        start += 1
    while end > start and not body_lines[end - 1].strip():
        end -= 1

    if start == end:
        return False, "", "empty stack trace"

    trimmed = body_lines[start:end]
    body_text = "\n".join(trimmed)

    if _looks_like_html(trimmed[0]):
        return False, body_text, "html body instead of stack trace"

    return True, body_text, None


def _evaluate_block(
    report_id: str | None,
    lines: list[str],
    seen_ids: set[str] | None,
    *,
    source_file: str | None,
    line_number: int,
) -> ParseResult:
    """Parse and validate a single raw report block."""
    raw = tuple(lines)

    # Split headers and body at the first blank line.
    blank_idx: int | None = None
    for idx, line in enumerate(lines):
        if line.strip() == "":
            blank_idx = idx
            break

    if blank_idx is None:
        header_lines = lines
        body_lines: list[str] = []
    else:
        header_lines = lines[:blank_idx]
        body_lines = lines[blank_idx + 1 :]

    headers: dict[str, str] = {}
    bad_header_line: str | None = None
    for hline in header_lines:
        match = _HEADER_FIELD_RE.match(hline)
        if not match:
            bad_header_line = hline
            continue
        key = match.group(1).lower()
        val = match.group(2).strip()
        headers[key] = val

    raw_time = headers.get("time")
    parsed_time = parse_timestamp(raw_time)
    release = headers.get("release") or None
    user = headers.get("user") or None  # optional
    device = headers.get("device") or None
    raw_crashed = headers.get("crashed", "").lower()
    crashed: bool | None = (
        True if raw_crashed == "yes" else False if raw_crashed == "no" else None
    )
    issue_id = headers.get("issue_id") or None

    body_ok, stack_trace, body_reason = _is_valid_stack_trace(body_lines)

    # Validate header ID and all required fields.
    reason: str | None = None
    if not report_id:
        reason = "missing report id"
    elif bad_header_line is not None:
        reason = f"malformed header line: {bad_header_line!r}"
    elif parsed_time is None:
        reason = "missing or invalid time"
    elif not release:
        reason = "missing release"
    elif not device:
        reason = "missing device"
    elif crashed is None:
        reason = "missing or invalid crashed flag"
    elif not body_ok:
        reason = body_reason

    if reason is not None:
        return ParseResult(
            status="invalid",
            report_id=report_id,
            time=parsed_time,
            release=release,
            user=user,
            device=device,
            crashed=crashed,
            issue_id=issue_id,
            stack_trace=stack_trace,
            raw_lines=raw,
            reason=reason,
            source_file=source_file,
            line_number=line_number,
        )

    assert report_id is not None  # guaranteed by checks above
    if seen_ids is not None:
        if report_id in seen_ids:
            return ParseResult(
                status="duplicate",
                report_id=report_id,
                time=parsed_time,
                release=release,
                user=user,
                device=device,
                crashed=crashed,
                issue_id=issue_id,
                stack_trace=stack_trace,
                raw_lines=raw,
                reason="duplicate report id",
                source_file=source_file,
                line_number=line_number,
            )
        seen_ids.add(report_id)
    return ParseResult(
        status="valid",
        report_id=report_id,
        time=parsed_time,
        release=release,
        user=user,
        device=device,
        crashed=crashed,
        issue_id=issue_id,
        stack_trace=stack_trace,
        raw_lines=raw,
        reason=None,
        source_file=source_file,
        line_number=line_number,
    )


def iter_reports(
    stream: TextIO,
    seen_ids: set[str] | None = None,
    *,
    source_file: str | None = None,
    track_seen: bool = True,
) -> Iterator[ParseResult]:
    """Stream-parse crash reports from a text stream.

    Never raises on malformed report content. Invalid reports do not add their
    ID to ``seen_ids``. Pass ``track_seen=False`` to skip in-memory duplicate
    tracking when the caller deduplicates against persistent storage.
    """
    active_seen: set[str] | None
    if not track_seen:
        active_seen = None
    elif seen_ids is None:
        active_seen = set()
    else:
        active_seen = seen_ids

    current_id: str | None = None
    current_lines: list[str] = []
    current_start_line = 0
    in_report = False

    for line_no, raw_line in enumerate(stream, start=1):
        line = raw_line.rstrip("\r\n")
        header_match = _REPORT_HEADER_RE.match(line)
        if header_match:
            if in_report:
                yield _evaluate_block(
                    current_id,
                    current_lines,
                    active_seen,
                    source_file=source_file,
                    line_number=current_start_line,
                )
            current_id = header_match.group(1)
            current_lines = []
            current_start_line = line_no
            in_report = True
        elif in_report:
            current_lines.append(line)

    if in_report:
        yield _evaluate_block(
            current_id,
            current_lines,
            active_seen,
            source_file=source_file,
            line_number=current_start_line,
        )


def parse_file(
    path: str | Path,
    seen_ids: set[str] | None = None,
    *,
    track_seen: bool = True,
) -> Iterator[ParseResult]:
    """Stream-parse a crash report file safely (handles UTF-8 BOM and bad bytes)."""
    file_path = Path(path)
    with file_path.open("r", encoding="utf-8-sig", errors="replace") as handle:
        yield from iter_reports(
            handle,
            seen_ids=seen_ids,
            source_file=str(file_path),
            track_seen=track_seen,
        )


def parse_text(
    text: str,
    seen_ids: set[str] | None = None,
    *,
    source_file: str | None = None,
) -> list[ParseResult]:
    """Convenience helper to parse an in-memory string."""
    import io

    return list(iter_reports(io.StringIO(text), seen_ids=seen_ids, source_file=source_file))
