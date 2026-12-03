"""Typed errors of the tracker port (M11). The engine reacts to the TYPE, never to a message text; nothing here is
ever shown as success. `safe_detail` must not carry remote payloads, tokens or internal URLs."""

from __future__ import annotations

from typing import ClassVar


class TrackerError(Exception):
    code: ClassVar[str] = "tracker_error"
    retryable: ClassVar[bool] = False

    def __init__(
        self, safe_detail: str = "", *, retry_after: float | None = None, applied: bool | None = None
    ) -> None:
        super().__init__(safe_detail or self.code)
        self.safe_detail = safe_detail
        self.retry_after = retry_after
        # Whether the remote side applied the request: False = certainly not, True = certainly yes, None = unknown.
        self.applied = applied


class AuthDenied(TrackerError):  # 401: the connection's credentials are refused → pause the connection
    code = "auth_denied"


class PermissionDenied(TrackerError):  # 403 on a space/task/action
    code = "permission_denied"


class SchemaChanged(TrackerError):
    code = "schema_changed"


class WorkflowBlocked(TrackerError):  # the remote refused a transition from the current state
    code = "workflow_blocked"


class RemoteValidationError(TrackerError):
    code = "validation_error"


class VersionConflict(TrackerError):  # CAS precondition failed: re-read and re-plan
    code = "version_conflict"
    retryable = True


class RateLimited(TrackerError):  # 429
    code = "rate_limited"
    retryable = True


class TemporarilyUnavailable(TrackerError):  # 5xx, connection refused, timeout of a non-create call
    code = "temporary_unavailable"
    retryable = True


class RemoteNotFound(TrackerError):
    code = "not_found"


class RemoteCreateUncertain(TrackerError):
    """The outcome of a CREATE is unknown (timeout / lost acknowledgement). MUST NOT trigger an automatic second
    CREATE: only reconciliation by a confirmed capability or an operator decision."""

    code = "remote_create_uncertain"


class Unsupported(TrackerError):
    code = "unsupported"


class ScopeViolation(TrackerError):
    code = "scope_violation"
