"""Document freshness — the human review cycle of a document (M12-G1, docs/DOCUMENT_FRESHNESS.md).

ONE evaluation answers «when was this document last checked by a person, when is the next check due, and why does it
need attention». It reads only what the document states in GitLab — `status`, the MANUAL `importance` (PR #19),
`reviewed_at` (the documented human review date, never the commit time `updated_at`), `owner` — plus whether the
index could refresh it. Nothing here changes a document: a review is confirmed by an ordinary change proposal that
updates `reviewed_at` through the MR (app/services/freshness_confirm.py).

The policy `freshness_policy/1` maps the level to a review interval (T1 90, T2 180, T3 365, T4 730 days — the M12
proposal, configurable). A document WITHOUT a level gets no level deadline («Нужно назначить уровень»); the pre-M12
general rule (`REVIEW_STALE_DAYS`, 180) still says whether its stated review is older than the general limit. The
legacy `review_state` field of the API (`ok` / `stale` / `never_reviewed` / `not_required`) is a projection of this
same evaluation (`review_state_of`), so there is one «overdue» rule, not two.

Dates are calendar days in UTC (`utc_today`): the same document is never «overdue» in one time zone and «current» in
another.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from pydantic import BaseModel

from app.domain.importance import IMPORTANCE_VALUES, DocumentImportance, is_importance

FRESHNESS_POLICY_VERSION = "freshness_policy/1"
DEFAULT_DAYS: dict[DocumentImportance, int] = {"t1": 90, "t2": 180, "t3": 365, "t4": 730}
MAX_POLICY_DAYS = 3650

FreshnessState = Literal[
    "current",
    "overdue_for_review",
    "never_reviewed",
    "needs_classification",
    "review_date_invalid",
    "deprecated_document",
    "not_applicable",
    "source_stale",
]
FreshnessReason = Literal[
    "source_stale",
    "status_deprecated",
    "review_date_missing",
    "review_date_future",
    "importance_missing",
    "review_deadline_passed",
    "review_older_than_general_limit",
    "owner_missing",
]
# The reasons that put a document into «Требует проверки»: its HUMAN REVIEW DATE is due, missing or not a real date —
# what a person has to re-read. A missing level, a missing owner and a stale index are reasons of their own (shown and
# filterable through `freshness_reason`) but never flag a document by themselves: an unclassified corpus would
# otherwise be «Требует проверки» as a whole. A deprecated status is the lifecycle, not a review need. Inside the review
# cycle this is exactly the legacy flag `review_state ∈ {stale, never_reviewed}` (tests/test_freshness.py).
NEEDS_REVIEW_REASONS: frozenset[str] = frozenset(
    {
        "review_date_missing",
        "review_date_future",
        "review_deadline_passed",
        "review_older_than_general_limit",
    }
)
REASON_ORDER: tuple[FreshnessReason, ...] = (
    "source_stale",
    "status_deprecated",
    "review_date_missing",
    "review_date_future",
    "importance_missing",
    "review_deadline_passed",
    "review_older_than_general_limit",
    "owner_missing",
)
REVIEW_CYCLE_STATUSES = frozenset({"approved", "in_review"})
LegacyReviewState = Literal["ok", "stale", "never_reviewed", "not_required"]
DeadlineBasis = Literal["importance"]


@dataclass(frozen=True)
class FreshnessPolicy:
    """`days`: the review interval per level (empty: the pre-M12 rule — the general limit for every document)."""

    version: str
    days: Mapping[DocumentImportance, int] = field(default_factory=dict)
    general_limit_days: int = 180


DEFAULT_GENERAL_LIMIT_DAYS = 180


def policy_for(days: Mapping[DocumentImportance, int], general_limit_days: int) -> FreshnessPolicy:
    """`freshness_policy/1` with these intervals. The version names the intervals it was evaluated with: the proposed
    ones keep the published name `freshness_policy/1`, any other set gets a stable suffix (a digest of the intervals
    and the general limit), so a dialog opened under one set of intervals is a `409 freshness_policy_changed` under
    another — and an evaluation always says which intervals produced it."""
    ordered = {level: days[level] for level in IMPORTANCE_VALUES}
    if ordered == DEFAULT_DAYS and general_limit_days == DEFAULT_GENERAL_LIMIT_DAYS:
        return FreshnessPolicy(FRESHNESS_POLICY_VERSION, ordered, general_limit_days)
    canonical = (
        ",".join(f"{level}={value}" for level, value in ordered.items()) + f",general={general_limit_days}"
    )
    digest = hashlib.sha256(canonical.encode()).hexdigest()[:12]
    return FreshnessPolicy(f"{FRESHNESS_POLICY_VERSION}+{digest}", ordered, general_limit_days)


DEFAULT_POLICY = policy_for(DEFAULT_DAYS, DEFAULT_GENERAL_LIMIT_DAYS)


def legacy_policy(general_limit_days: int) -> FreshnessPolicy:
    """The rule before M12 (and with freshness switched off): one threshold for every document."""
    return FreshnessPolicy("review_stale_days", {}, general_limit_days)


def parse_policy_days(raw: str) -> dict[DocumentImportance, int]:
    """`t1=90,t2=180,t3=365,t4=730` → the interval of EVERY level (1…3650 days). Anything else is refused: a
    partial policy would silently give some levels no deadline."""
    days: dict[DocumentImportance, int] = {}
    for part in (p.strip() for p in raw.split(",") if p.strip()):
        key, sep, value = part.partition("=")
        key = key.strip()
        if not sep or not is_importance(key) or key in days:
            raise ValueError(f"FRESHNESS_POLICY_DAYS: unexpected entry {part!r}")
        try:
            number = int(value.strip())
        except ValueError as exc:
            raise ValueError(f"FRESHNESS_POLICY_DAYS: {key} must be a whole number of days") from exc
        if not 1 <= number <= MAX_POLICY_DAYS:
            raise ValueError(f"FRESHNESS_POLICY_DAYS: {key} must be 1…{MAX_POLICY_DAYS} days")
        days[key] = number
    if set(days) != set(IMPORTANCE_VALUES):
        raise ValueError("FRESHNESS_POLICY_DAYS must give t1, t2, t3 and t4")
    return {level: days[level] for level in IMPORTANCE_VALUES}


def utc_today(now: datetime | None = None) -> date:
    """The calendar day of the policy: today in UTC."""
    return (now or datetime.now(UTC)).astimezone(UTC).date()


class DocumentFreshness(BaseModel):
    """`freshness` of a document in the API (DocumentSummary, DocumentTreeEntry, GET /api/documents/{id}/freshness)."""

    state: FreshnessState
    reasons: list[FreshnessReason]
    needs_review: bool
    reviewed_at: date | None  # the documented human review date (front matter), never the commit time
    next_review_at: date | None  # reviewed_at + the level's interval; null without a level, a date or a cycle
    interval_days: int | None
    deadline_basis: DeadlineBasis | None
    policy_version: str
    source_revision: str  # the revision the evaluation read
    evaluated_on: date  # the UTC day of the evaluation


@dataclass(frozen=True)
class _Due:
    kind: Literal["missing", "future", "within", "passed"]
    next_review_at: date | None
    interval_days: int | None
    by_level: bool


def _due(
    importance: DocumentImportance | None, reviewed_at: date | None, today: date, policy: FreshnessPolicy
) -> _Due:
    """The one «is the stated review overdue» rule: the level's interval, or the general limit without one."""
    if reviewed_at is None:
        return _Due("missing", None, None, False)
    if reviewed_at > today:
        return _Due("future", None, None, False)
    level_days = policy.days.get(importance) if importance is not None else None
    if level_days is not None:
        next_at = reviewed_at + timedelta(days=level_days)
        return _Due("passed" if today > next_at else "within", next_at, level_days, True)
    limit = reviewed_at + timedelta(days=policy.general_limit_days)
    return _Due("passed" if today > limit else "within", None, None, False)


def review_state_of(
    *,
    status: str,
    importance: DocumentImportance | None,
    reviewed_at: date | None,
    today: date,
    policy: FreshnessPolicy,
) -> LegacyReviewState:
    """The legacy `review_state` of the API. Inside the review cycle (approved, in review) under `freshness_policy/1`
    it is the same evaluation as `evaluate_freshness`, projected — a date in the future is `stale` there exactly as
    it is «Требует проверки». Outside the cycle (draft, deprecated: `freshness` says «вне цикла») and with freshness
    switched off (the legacy policy) it is the pre-M12 rule unchanged: older than the general limit, nothing else —
    a date in the future stays `ok` as it always was."""
    if reviewed_at is None:
        return "never_reviewed" if status in REVIEW_CYCLE_STATUSES else "not_required"
    if not policy.days or status not in REVIEW_CYCLE_STATUSES:
        return "stale" if today - reviewed_at > timedelta(days=policy.general_limit_days) else "ok"
    due = _due(importance, reviewed_at, today, policy)
    return "stale" if due.kind in ("future", "passed") else "ok"


def _ordered(reasons: set[FreshnessReason]) -> list[FreshnessReason]:
    return [reason for reason in REASON_ORDER if reason in reasons]


def evaluate_freshness(
    *,
    status: str,
    importance: DocumentImportance | None,
    reviewed_at: date | None,
    owner_missing: bool,
    revision: str,
    index_stale: bool,
    today: date,
    policy: FreshnessPolicy,
) -> DocumentFreshness:
    due = _due(importance, reviewed_at, today, policy)
    reasons: set[FreshnessReason] = set()
    state: FreshnessState
    next_review_at = None
    interval_days = None
    if status == "deprecated":
        state = "deprecated_document"
        reasons.add("status_deprecated")
    elif status not in REVIEW_CYCLE_STATUSES:
        state = "not_applicable"  # a draft: edited directly, outside the review cycle
    else:
        if owner_missing:
            reasons.add("owner_missing")
        if importance is None:
            reasons.add("importance_missing")
        if due.kind == "missing":
            state = "never_reviewed"
            reasons.add("review_date_missing")
        elif due.kind == "future":
            state = "review_date_invalid"
            reasons.add("review_date_future")
        elif importance is None:
            state = "needs_classification"
            if due.kind == "passed":
                reasons.add("review_older_than_general_limit")
        else:
            next_review_at, interval_days = due.next_review_at, due.interval_days
            if due.kind == "passed":
                state = "overdue_for_review"
                reasons.add("review_deadline_passed" if due.by_level else "review_older_than_general_limit")
            else:
                state = "current"
    if index_stale:
        state = "source_stale"
        reasons.add("source_stale")
    ordered = _ordered(reasons)
    return DocumentFreshness(
        state=state,
        reasons=ordered,
        needs_review=any(reason in NEEDS_REVIEW_REASONS for reason in ordered),
        reviewed_at=reviewed_at,
        next_review_at=next_review_at,
        interval_days=interval_days,
        deadline_basis="importance" if next_review_at is not None else None,
        policy_version=policy.version,
        source_revision=revision,
        evaluated_on=today,
    )
