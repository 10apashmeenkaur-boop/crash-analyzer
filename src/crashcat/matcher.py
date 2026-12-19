"""Issue matching with permanent IDs and app-frame similarity fallback."""

from __future__ import annotations

from dataclasses import dataclass, field

from crashcat.fingerprint import (
    DEFAULT_TOP_FRAMES,
    compute_fingerprint,
    format_issue_title,
)
from crashcat.normalizer import NormalizedTrace

SIMILARITY_THRESHOLD = 0.5
METHOD_SIMILARITY_THRESHOLD = 0.8


@dataclass
class Issue:
    """A permanent crash issue group that never merges after creation."""

    issue_id: str
    title: str
    root_exception: str
    cleaned_message: str
    app_frames: tuple[str, ...]
    fingerprints: set[str] = field(default_factory=set)
    report_count: int = 0


def _strip_line_number(frame: str) -> str:
    return frame.split(":", 1)[0]


def _method_name(frame: str) -> str:
    symbol = _strip_line_number(frame)
    return symbol.rsplit(".", 1)[-1] if "." in symbol else symbol


def frame_similarity(frames_a: tuple[str, ...], frames_b: tuple[str, ...]) -> float:
    """Jaccard similarity over unique ``class.method`` app frames."""
    set_a = {_strip_line_number(f) for f in frames_a}
    set_b = {_strip_line_number(f) for f in frames_b}
    if not set_a and not set_b:
        return 1.0
    if not set_a or not set_b:
        return 0.0
    intersection = len(set_a & set_b)
    union = len(set_a | set_b)
    return intersection / union


def method_similarity(frames_a: tuple[str, ...], frames_b: tuple[str, ...]) -> float:
    """Jaccard similarity over unique app method names (ignoring class and package)."""
    set_a = {_method_name(f) for f in frames_a}
    set_b = {_method_name(f) for f in frames_b}
    if not set_a and not set_b:
        return 1.0
    if not set_a or not set_b:
        return 0.0
    return len(set_a & set_b) / len(set_a | set_b)


def _method_sequence(frames: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(_method_name(f) for f in frames)


class IssueMatcher:
    """Assigns normalized crash traces to permanent ``ISS-XXXX`` issues.

    Matching order:
    1. Exact fingerprint hit -> return existing issue.
    2. Similarity match (when enabled) over app frames with the same root
       exception type and score >= ``similarity_threshold`` -> assign and
       record the new fingerprint variant.
    3. Gated method-name fallback (when enabled) against issues with the SAME
       root exception type AND the SAME cleaned message, matching if the
       ordered app method-name sequence is identical or method-name Jaccard
       overlap >= ``method_similarity_threshold``.
    4. Gated specific-message fallback (when enabled) when the non-empty
       ``(root_exception, cleaned_message)`` pair belongs to ONLY ONE existing
       issue, contains ``<UUID>``, the top app frame changed, AND at least one
       normalised caller frame is shared.
    5. Otherwise create a new permanent issue.
    """

    def __init__(
        self,
        *,
        similarity_threshold: float = SIMILARITY_THRESHOLD,
        method_similarity_threshold: float = METHOD_SIMILARITY_THRESHOLD,
        use_similarity: bool = True,
        use_method_fallback: bool = True,
        use_specific_fallback: bool = True,
        use_message: bool = True,
        top_n_frames: int = DEFAULT_TOP_FRAMES,
    ) -> None:
        self.similarity_threshold = similarity_threshold
        self.method_similarity_threshold = method_similarity_threshold
        self.use_similarity = use_similarity
        self.use_method_fallback = use_method_fallback
        self.use_specific_fallback = use_specific_fallback
        self.use_message = use_message
        self.top_n_frames = top_n_frames

        self._next_number = 1
        self._issues: dict[str, Issue] = {}
        self._fp_to_issue: dict[str, str] = {}
        self._exc_to_issues: dict[str, list[str]] = {}

    @property
    def issues(self) -> list[Issue]:
        return list(self._issues.values())

    def load_issue(self, issue: Issue) -> None:
        """Restore a persisted issue and its fingerprints into matcher state."""
        self._issues[issue.issue_id] = issue
        self._exc_to_issues.setdefault(issue.root_exception, []).append(issue.issue_id)
        for fp in issue.fingerprints:
            self._fp_to_issue[fp] = issue.issue_id
        # Ensure next generated ID is strictly greater than any restored ISS-XXXX.
        if issue.issue_id.startswith("ISS-"):
            suffix = issue.issue_id[4:]
            if suffix.isdigit():
                self._next_number = max(self._next_number, int(suffix) + 1)

    def get_issue(self, issue_id: str) -> Issue:
        return self._issues[issue_id]

    def match(self, trace: NormalizedTrace) -> Issue:
        """Match a trace to an existing issue or create a new permanent one."""
        fp = compute_fingerprint(
            trace,
            top_n_frames=self.top_n_frames,
            use_message=self.use_message,
        )

        # 1. Exact fingerprint match
        existing_id = self._fp_to_issue.get(fp)
        if existing_id is not None:
            issue = self._issues[existing_id]
            issue.report_count += 1
            return issue

        # 2. Similarity match within the same root exception type
        if self.use_similarity and trace.app_frames:
            best_issue: Issue | None = None
            best_score = 0.0
            for candidate_id in self._exc_to_issues.get(trace.root_exception, ()):
                candidate = self._issues[candidate_id]
                if not candidate.app_frames:
                    continue
                score = frame_similarity(trace.app_frames, candidate.app_frames)
                if score > best_score:
                    best_score = score
                    best_issue = candidate

            if best_issue is not None and best_score >= self.similarity_threshold:
                best_issue.fingerprints.add(fp)
                self._fp_to_issue[fp] = best_issue.issue_id
                best_issue.report_count += 1
                return best_issue

        # 3. Gated method-name fallback (same root exception AND same non-empty cleaned message)
        if self.use_method_fallback and trace.app_frames and trace.cleaned_message:
            trace_methods = _method_sequence(trace.app_frames)
            best_fallback: Issue | None = None
            best_fallback_score = 0.0
            for candidate_id in self._exc_to_issues.get(trace.root_exception, ()):
                candidate = self._issues[candidate_id]
                if not candidate.app_frames:
                    continue
                if candidate.cleaned_message != trace.cleaned_message:
                    continue
                cand_methods = _method_sequence(candidate.app_frames)
                if cand_methods == trace_methods:
                    best_fallback = candidate
                    best_fallback_score = 1.0
                    break
                m_score = method_similarity(trace.app_frames, candidate.app_frames)
                if m_score >= self.method_similarity_threshold and m_score > best_fallback_score:
                    best_fallback = candidate
                    best_fallback_score = m_score

            if best_fallback is not None:
                best_fallback.fingerprints.add(fp)
                self._fp_to_issue[fp] = best_fallback.issue_id
                best_fallback.report_count += 1
                return best_fallback

        # 4. Gated specific-message fallback (catches renamed crash-site frame
        #    inside a refactored caller):
        #    - (root_exception, cleaned_message) belongs to ONLY ONE existing issue
        #    - cleaned message contains a high-specificity placeholder (<UUID>)
        #    - top app frame changed, AND at least one normalised caller frame is shared
        #      (prevents merging distinct bugs that merely share a generic helper frame)
        if (
            self.use_specific_fallback
            and len(trace.app_frames) >= 2
            and "<UUID>" in trace.cleaned_message
        ):
            same_exc_msg = [
                self._issues[cid]
                for cid in self._exc_to_issues.get(trace.root_exception, ())
                if self._issues[cid].cleaned_message == trace.cleaned_message
            ]
            if len(same_exc_msg) == 1:
                candidate = same_exc_msg[0]
                if len(candidate.app_frames) >= 2:
                    trace_top = _strip_line_number(trace.app_frames[0])
                    cand_top = _strip_line_number(candidate.app_frames[0])
                    trace_callers = {_strip_line_number(f) for f in trace.app_frames[1:]}
                    cand_callers = {_strip_line_number(f) for f in candidate.app_frames[1:]}
                    if trace_top != cand_top and (trace_callers & cand_callers):
                        candidate.fingerprints.add(fp)
                        self._fp_to_issue[fp] = candidate.issue_id
                        candidate.report_count += 1
                        return candidate

        # 5. Create new permanent issue
        issue_id = f"ISS-{self._next_number:04d}"
        self._next_number += 1
        issue = Issue(
            issue_id=issue_id,
            title=format_issue_title(trace),
            root_exception=trace.root_exception,
            cleaned_message=trace.cleaned_message,
            app_frames=trace.app_frames,
            fingerprints={fp},
            report_count=1,
        )
        self._issues[issue_id] = issue
        self._fp_to_issue[fp] = issue_id
        self._exc_to_issues.setdefault(trace.root_exception, []).append(issue_id)
        return issue
