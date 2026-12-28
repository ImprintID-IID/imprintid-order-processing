"""The processing states and the moves allowed between them.

The same table is enforced by a database trigger (see the first migration), so a mistake in the
code can't put an order into an impossible state.
"""

from enum import StrEnum


class S(StrEnum):
    SUBMITTED = "submitted"
    QUEUED = "queued"
    PROCESSING = "processing"
    EXTRACTING = "extracting"
    VALIDATING = "validating"
    NEEDS_REVIEW = "needs_review"
    CREATING_SO = "creating_so"
    COMPLETED = "completed"
    FAILED = "failed"
    DUPLICATE = "duplicate"
    CANCELLED = "cancelled"


ALLOWED: dict[S, frozenset[S]] = {
    S.SUBMITTED: frozenset({S.QUEUED, S.CANCELLED}),
    S.QUEUED: frozenset({S.PROCESSING, S.CANCELLED}),
    S.PROCESSING: frozenset({S.EXTRACTING, S.FAILED, S.CANCELLED}),
    S.EXTRACTING: frozenset({S.VALIDATING, S.NEEDS_REVIEW, S.QUEUED, S.FAILED, S.CANCELLED}),
    S.VALIDATING: frozenset({S.CREATING_SO, S.NEEDS_REVIEW, S.DUPLICATE, S.QUEUED, S.FAILED, S.CANCELLED}),
    S.NEEDS_REVIEW: frozenset({S.VALIDATING, S.DUPLICATE, S.CANCELLED}),
    S.CREATING_SO: frozenset({S.COMPLETED, S.NEEDS_REVIEW, S.FAILED}),
    S.FAILED: frozenset({S.QUEUED, S.COMPLETED, S.CANCELLED}),
    S.DUPLICATE: frozenset({S.NEEDS_REVIEW}),
    S.COMPLETED: frozenset(),
    S.CANCELLED: frozenset(),
}

WAITING = frozenset({S.SUBMITTED, S.QUEUED})
RUNNING = frozenset({S.PROCESSING, S.EXTRACTING, S.VALIDATING, S.CREATING_SO})
ACTIVE = WAITING | RUNNING
CANCELLABLE = frozenset(s for s, to in ALLOWED.items() if S.CANCELLED in to)
