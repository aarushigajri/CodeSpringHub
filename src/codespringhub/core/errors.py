"""Fixed error codes, each with a plain-language fix (decision D4).

Tools raise these; the tool wrapper turns them into an error envelope. Anything else that escapes a
tool becomes BACKEND_ERROR, with the details kept in the app log only.
"""

from __future__ import annotations

from typing import ClassVar


class HubError(Exception):
    """Base class. `message` says what went wrong; `fix` says what the person or Claude can do."""

    code: ClassVar[str] = "BACKEND_ERROR"
    default_fix: ClassVar[str] = "Try again. If it keeps happening, contact BSR."

    def __init__(self, message: str, fix: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.fix = fix or self.default_fix

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message, "fix": self.fix}


class NotFound(HubError):
    code = "NOT_FOUND"
    default_fix = "Check the ID; list what exists first."


class Forbidden(HubError):
    code = "FORBIDDEN"
    default_fix = "This belongs to someone else or is not shared. Ask its owner or BSR."


class InvalidInput(HubError):
    code = "INVALID_INPUT"
    default_fix = "Correct the input as described and try again."


class ConfirmRequired(HubError):
    code = "CONFIRM_REQUIRED"
    default_fix = "Show the plan to the person and ask for a yes before calling again."


class PlanExpired(HubError):
    code = "PLAN_EXPIRED"
    default_fix = "Make a new plan and show it again."


class Quota(HubError):
    code = "QUOTA"
    default_fix = "Free up space or choose another location, then plan again."


class BackendError(HubError):
    code = "BACKEND_ERROR"


class Timeout(HubError):
    code = "TIMEOUT"
    default_fix = "Wait a moment and try again."


ERROR_CODES: tuple[str, ...] = (
    "NOT_FOUND",
    "FORBIDDEN",
    "INVALID_INPUT",
    "CONFIRM_REQUIRED",
    "PLAN_EXPIRED",
    "QUOTA",
    "BACKEND_ERROR",
    "TIMEOUT",
)
