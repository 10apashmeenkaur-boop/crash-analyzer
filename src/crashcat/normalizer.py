"""Stack trace normalization, root-cause extraction, and app-frame detection."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

# Generic Java / Android / Kotlin / common third-party library prefixes.
# Never include any target app's package name here.
FRAMEWORK_PREFIXES: tuple[str, ...] = (
    "java.",
    "javax.",
    "android.",
    "androidx.",
    "kotlin.",
    "kotlinx.",
    "com.android.",
    "okhttp3.",
    "okio.",
    "com.squareup.",
    "dalvik.",
    "sun.",
    "libcore.",
    "com.google.",
    "org.json.",
    "org.apache.",
    "org.xml.",
    "org.w3c.",
    "org.slf4j.",
    "retrofit2.",
    "io.reactivex.",
    "io.ktor.",
    "com.fasterxml.",
    "junit.",
    "org.junit.",
)

_FRAME_RE = re.compile(r"^\s*at\s+([\w.$<>-]+)\(([^)]*)\)\s*$")
_PY_FRAME_RE = re.compile(r'^\s*File "([^"]+)", line (\d+), in (\S+)\s*$')
_JS_FRAME_RE = re.compile(r"^\s*at\s+([\w.$<>-]+)\s+\(([^:)]+):(\d+)(?::\d+)?\)\s*$")
_OBJC_FRAME_RE = re.compile(r"^\s*\d+\s+(\S+)\s+0x[0-9a-fA-F]+\s+(.+?)(?:\s+\+\s+\d+)?\s*$")
_CAUSED_BY_RE = re.compile(r"^\s*Caused by:\s*(.+)$")
_SUPPRESSED_RE = re.compile(r"^\s*Suppressed:\s*(.+)$")
_MORE_RE = re.compile(r"^\s*\.\.\.\s*\d+\s*more\s*$")
_ANON_CLASS_NUM_RE = re.compile(r"\$\d+(?=\.|\$|$)")

# Message cleaning regexes (order matters: URLs/paths/UUIDs before plain numbers).
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_UNIX_PATH_RE = re.compile(r"(?<!\w)/(?:[\w.-]+/)+[\w.-]+")
_WIN_PATH_RE = re.compile(r"\b[A-Za-z]:\\(?:[\w.-]+\\)+[\w.-]+")
_HEX_RE = re.compile(r"\b0x[0-9a-fA-F]+\b", re.IGNORECASE)
_OBJ_HASH_RE = re.compile(r"@[0-9a-fA-F]{4,}\b")
_RES_HEX_RE = re.compile(r"#[0-9a-fA-F]{6,}\b")
_BRACE_HEX_RE = re.compile(r"\{[0-9a-fA-F]{6,}(?=\s|\})")
_DOUBLE_QUOTED_RE = re.compile(r'"[^"]*"')
_SINGLE_QUOTED_RE = re.compile(r"'[^']*'")
_NUMBER_RE = re.compile(r"\b\d+(?:\.\d+)?(?:[KMG]?B)?\b")
_WHITESPACE_RE = re.compile(r"\s+")

_PKG_PREFIX_RE = re.compile(r"^([a-z_]\w*\.[a-z_]\w*(?:\.[a-z_]\w*)?)\.")


@dataclass(frozen=True)
class ExceptionEntry:
    """A single exception block in a stack trace chain."""

    exc_type: str
    message: str
    frames: tuple[str, ...]  # normalized "pkg.Class.method" (or with ":line" when requested)


@dataclass(frozen=True)
class NormalizedTrace:
    """Normalized representation of a crash stack trace."""

    root_exception: str
    root_exception_short: str
    raw_message: str
    cleaned_message: str
    app_frames: tuple[str, ...]
    framework_frames: tuple[str, ...]
    all_frames: tuple[str, ...]
    chain_length: int


def is_framework_frame(symbol: str) -> bool:
    """Return True if ``symbol`` belongs to standard/framework/library code."""
    return symbol.startswith(FRAMEWORK_PREFIXES)


def normalize_anonymous_numbers(symbol: str) -> str:
    """Replace anonymous/lambda class numbers (e.g. ``$1``, ``$2``) with ``$N``."""
    return _ANON_CLASS_NUM_RE.sub("$N", symbol)


def _format_frame(symbol: str, source: str, *, include_line_numbers: bool) -> str:
    normalized = normalize_anonymous_numbers(symbol)
    if not include_line_numbers:
        return normalized
    if ":" in source:
        _, line = source.rsplit(":", 1)
        if line.isdigit():
            return f"{normalized}:{line}"
    return normalized


def _short_exception_name(exc_type: str) -> str:
    return exc_type.rsplit(".", 1)[-1] if "." in exc_type else exc_type


def clean_message(message: str) -> str:
    """Replace volatile values (URLs, UUIDs, paths, hex, quotes, numbers) with placeholders."""
    if not message:
        return ""
    text = _URL_RE.sub("<URL>", message)
    text = _UUID_RE.sub("<UUID>", text)
    text = _UNIX_PATH_RE.sub("<PATH>", text)
    text = _WIN_PATH_RE.sub("<PATH>", text)
    text = _HEX_RE.sub("<HEX>", text)
    text = _OBJ_HASH_RE.sub("@<HEX>", text)
    text = _RES_HEX_RE.sub("#<HEX>", text)
    text = _BRACE_HEX_RE.sub("{<HEX>", text)
    text = _DOUBLE_QUOTED_RE.sub('"<STR>"', text)
    text = _SINGLE_QUOTED_RE.sub("'<STR>'", text)
    text = _NUMBER_RE.sub("<NUM>", text)
    text = _WHITESPACE_RE.sub(" ", text).strip()
    return text


def collapse_repeats(frames: list[str], *, max_period: int = 6) -> list[str]:
    """Collapse consecutive repeating frame sequences (e.g. StackOverflowError)."""
    if len(frames) < 2:
        return list(frames)

    out: list[str] = []
    i = 0
    n = len(frames)
    while i < n:
        collapsed = False
        # Try shortest cycle first so A,A,A collapses with period 1 and A,B,A,B with period 2.
        for period in range(1, max_period + 1):
            if i + 2 * period <= n and frames[i : i + period] == frames[i + period : i + 2 * period]:
                pattern = frames[i : i + period]
                j = i + 2 * period
                while j + period <= n and frames[j : j + period] == pattern:
                    j += period
                out.extend(pattern)
                i = j
                collapsed = True
                break
        if not collapsed:
            out.append(frames[i])
            i += 1
    return out


def _split_exc_header(header_line: str) -> tuple[str, str]:
    cleaned = header_line.strip()
    if ":" in cleaned:
        exc_type, msg = cleaned.split(":", 1)
        return exc_type.strip() or "UnknownException", msg.strip()
    return cleaned or "UnknownException", ""


def parse_exception_chain(
    stack_trace: str,
    *,
    include_line_numbers: bool = False,
) -> list[ExceptionEntry]:
    """Parse the outer exception and any ``Caused by:`` entries in order.

    ``Suppressed:`` sections are ignored for root-cause selection so that a
    secondary cleanup failure does not mask the primary exception.
    """
    lines = stack_trace.splitlines()
    if not lines:
        return []

    chain: list[ExceptionEntry] = []
    current_type: str | None = None
    current_msg: str = ""
    current_frames: list[str] = []
    in_suppressed = False

    def flush() -> None:
        if current_type is not None:
            collapsed = collapse_repeats(current_frames)
            chain.append(
                ExceptionEntry(
                    exc_type=current_type,
                    message=current_msg,
                    frames=tuple(collapsed),
                )
            )

    for line in lines:
        if not line.strip():
            continue

        cb_match = _CAUSED_BY_RE.match(line)
        if cb_match:
            flush()
            current_type, current_msg = _split_exc_header(cb_match.group(1))
            current_frames = []
            in_suppressed = False
            continue

        if _SUPPRESSED_RE.match(line):
            in_suppressed = True
            continue

        if _MORE_RE.match(line):
            continue

        frame_match = _FRAME_RE.match(line)
        if frame_match:
            if not in_suppressed:
                formatted = _format_frame(
                    frame_match.group(1),
                    frame_match.group(2),
                    include_line_numbers=include_line_numbers,
                )
                current_frames.append(formatted)
            continue

        py_match = _PY_FRAME_RE.match(line)
        if py_match:
            if not in_suppressed:
                fname = py_match.group(1).replace("\\", "/").rsplit("/", 1)[-1]
                line_no = py_match.group(2)
                fn_name = py_match.group(3)
                sym = f"{fname}.{fn_name}"
                current_frames.append(f"{sym}:{line_no}" if include_line_numbers else sym)
            continue

        js_match = _JS_FRAME_RE.match(line)
        if js_match:
            if not in_suppressed:
                fn_name = normalize_anonymous_numbers(js_match.group(1))
                line_no = js_match.group(3)
                current_frames.append(f"{fn_name}:{line_no}" if include_line_numbers else fn_name)
            continue

        objc_match = _OBJC_FRAME_RE.match(line)
        if objc_match:
            if not in_suppressed:
                sym = f"{objc_match.group(1)}.{objc_match.group(2).strip()}"
                current_frames.append(sym)
            continue

        if current_type is None:
            current_type, current_msg = _split_exc_header(line)
            current_frames = []
        # Ignore extra continuation lines (e.g. JSON response bodies) in message parsing.

    flush()
    return chain


def infer_app_prefix(
    stack_traces: Iterable[str],
    *,
    coverage: float = 0.8,
) -> str | None:
    """Infer the longest package prefix covering ~``coverage`` of traces.

    Counts each prefix at most once per trace (not per frame) so a single deep
    recursive stack cannot dominate inference.
    """
    prefix_trace_counts: Counter[str] = Counter()
    traces_with_app_frames = 0

    for trace in stack_traces:
        seen_in_trace: set[str] = set()
        for line in trace.splitlines():
            match = _FRAME_RE.match(line)
            if not match:
                continue
            symbol = match.group(1)
            if is_framework_frame(symbol):
                continue
            # Extract package segments (excluding Class and method).
            parts = symbol.split(".")
            if len(parts) < 3:
                continue
            pkg_parts = parts[:-2]
            for length in range(2, min(len(pkg_parts), 4) + 1):
                seen_in_trace.add(".".join(pkg_parts[:length]))
        if seen_in_trace:
            traces_with_app_frames += 1
            for prefix in seen_in_trace:
                prefix_trace_counts[prefix] += 1

    if not prefix_trace_counts or traces_with_app_frames == 0:
        return None

    threshold = coverage * traces_with_app_frames
    qualifying = [p for p, c in prefix_trace_counts.items() if c >= threshold]
    if qualifying:
        # Longest prefix (most segments, then lexicographic) covering >= threshold.
        return max(qualifying, key=lambda p: (p.count("."), prefix_trace_counts[p], p))
    return prefix_trace_counts.most_common(1)[0][0]


def _is_app_frame(frame: str, app_prefix: str | None) -> bool:
    symbol = frame.split(":", 1)[0]
    # Check inferred app prefix BEFORE framework list so apps under
    # com.google.* or com.squareup.* are not misclassified.
    if app_prefix is not None and (symbol.startswith(app_prefix + ".") or symbol == app_prefix):
        return True
    if is_framework_frame(symbol):
        return False
    return app_prefix is None


def normalize_trace(
    stack_trace: str,
    *,
    app_prefix: str | None = None,
    include_line_numbers: bool = False,
    clean_messages: bool = True,
) -> NormalizedTrace:
    """Extract the root cause, clean its message, and separate app vs framework frames."""
    chain = parse_exception_chain(stack_trace, include_line_numbers=include_line_numbers)
    if not chain:
        return NormalizedTrace(
            root_exception="UnknownException",
            root_exception_short="UnknownException",
            raw_message="",
            cleaned_message="",
            app_frames=(),
            framework_frames=(),
            all_frames=(),
            chain_length=0,
        )

    root = chain[-1]
    cleaned_msg = clean_message(root.message) if clean_messages else root.message.strip()

    # Collect frames starting from the root cause. If the root cause has no app
    # frames (e.g. a pure framework exception), walk backwards up the chain to
    # find the enclosing app frames that triggered it.
    app_frames: list[str] = []
    framework_frames: list[str] = []
    for f in root.frames:
        if _is_app_frame(f, app_prefix):
            app_frames.append(f)
        else:
            framework_frames.append(f)

    if not app_frames and len(chain) > 1:
        for entry in reversed(chain[:-1]):
            for f in entry.frames:
                if _is_app_frame(f, app_prefix):
                    app_frames.append(f)
            if app_frames:
                app_frames = collapse_repeats(app_frames)
                break

    return NormalizedTrace(
        root_exception=root.exc_type,
        root_exception_short=_short_exception_name(root.exc_type),
        raw_message=root.message,
        cleaned_message=cleaned_msg,
        app_frames=tuple(app_frames),
        framework_frames=tuple(framework_frames),
        all_frames=root.frames,
        chain_length=len(chain),
    )
