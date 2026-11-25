"""Error types. Each maps to one CLI exit code (see docs/mvp-spec.md, "The sre CLI")."""

from __future__ import annotations


class SreError(Exception):
    """Base error: a readable message, optional details and a hint for the user."""

    code = "internal"
    exit_code = 1

    def __init__(self, message: str, *, details: list[str] | None = None, hint: str | None = None):
        super().__init__(message)
        self.message = message
        self.details = list(details or [])
        self.hint = hint

    def to_dict(self) -> dict:
        return {"code": self.code, "message": self.message, "details": self.details, "hint": self.hint}


class ValidationError(SreError):
    code = "validation"
    exit_code = 2


class AuthError(SreError):
    code = "auth"
    exit_code = 3


class ApiError(SreError):
    code = "api"
    exit_code = 4


class PlanError(SreError):
    code = "plan"
    exit_code = 5


class CancelledError(SreError):
    code = "cancelled"
    exit_code = 6
