"""Agent OS errors.

The API layer maps these to HTTP status codes; the engine uses them to decide
whether a run is retryable.  They never carry secrets.
"""

from __future__ import annotations

from typing import Any


class AgentOSError(Exception):
    """Base class for every Agent OS failure."""

    status_code = 500
    code = "agent_os_error"

    def __init__(self, message: str, *, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.message = str(message)
        self.details = dict(details or {})

    def as_dict(self) -> dict[str, Any]:
        return {"error": self.message, "code": self.code, "details": self.details}


class ValidationError(AgentOSError):
    status_code = 400
    code = "validation_error"


class NotFoundError(AgentOSError):
    status_code = 404
    code = "not_found"


class ConflictError(AgentOSError):
    status_code = 409
    code = "conflict"


class PolicyError(AgentOSError):
    status_code = 403
    code = "policy_denied"


class ProviderUnavailableError(AgentOSError):
    status_code = 503
    code = "provider_unavailable"


class BudgetExceededError(AgentOSError):
    status_code = 429
    code = "budget_exceeded"


class RunCancelled(AgentOSError):
    status_code = 409
    code = "run_cancelled"
