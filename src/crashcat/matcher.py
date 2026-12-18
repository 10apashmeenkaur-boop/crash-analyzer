"""Issue matching with permanent IDs and app-frame similarity fallback."""

from __future__ import annotations

from dataclasses import dataclass, field

from crashcat.fingerprint import (
    DEFAULT_TOP_FRAMES,
    compute_fingerprint,
    format_issue_title,
)
from crashcat.normalizer import NormalizedTrace

SIMILARITY_THRESHOLD = 0.6


@dataclass
class Issue:
    """A permanent crash issue group that never merges after creation."""

    issue_id: str
    title: str
    root_exception: str
    app_frames: tuple[str, ...]
    fingerprints: set[str] = field(default_factory=set)
    report_count: int = 0


def _strip_line_number(frame: str) -> str:
    return frame.split(":", 1)[0]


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


class IssueMatcher:
    """Assigns normalized crash traces to permanent ``ISS-XXXX`` issues.

    Matching order:
    1. Exact fingerprint hit -> return existing issue.
    2. Similarity match (when enabled) over app frames with the same root
       exception type and score >= ``similarity_threshold`` -> assign and
       record the new fingerprint variant.
    3. Otherwise create a new permanent issue.
    """

    def __init__(
        self,
        *,
        similarity_threshold: float = SIMILARITY_THRESHOLD,
        use_similarity: bool = True,
        use_message: bool = True,
        top_n_frames: int = DEFAULT_TOP_FRAMES,
    ) -> None:
        self.similarity_threshold = similarity_threshold
        self.use_similarity = use_similarity
        self.use_message = use_message
        self.top_n_frames = top_n_frames

        self._next_number = 1
        self._issues: dict[str, Issue] = {}
        self._fp_to_issue: dict[str, str] = {}
        self._exc_to_issues: dict[str, list[str]] = {}

    @property
    def issues(self) -> list[Issue]:
        return list(self._issues.values())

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

        # 3. Create new permanent issue
        issue_id = f"ISS-{self._next_number:04d}"
        self._next_number += 1
        issue = Issue(
            issue_id=issue_id,
            title=format_issue_title(trace),
            root_exception=trace.root_exception,
            app_frames=trace.app_frames,
            fingerprints={fp},
            report_count=1,
        )
        self._issues[issue_id] = issue
        self._fp_to_issue[fp] = issue_id
        self._exc_to_issues.setdefault(trace.root_exception, []).append(issue_id)
        return issue
