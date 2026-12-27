"""Explicit exceptions for strict replay and serialization failures."""
from __future__ import annotations


class ReplayMissError(RuntimeError):
    """Raised in strict replay when a recorded span does not match the current call."""


class UnreplayableValueError(TypeError):
    """Raised when attempting to replay a value whose Python type could not be preserved."""


class RecordedException(RuntimeError):
    """Fallback exception preserving the original recorded exception type name and message."""

    def __init__(self, exc_type: str, message: str) -> None:
        self.exc_type = exc_type
        self.exc_message = message
        super().__init__(f"{exc_type}: {message}" if message else exc_type)
