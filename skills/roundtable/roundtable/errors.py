"""Error types shared by the roundtable tool."""

from __future__ import annotations


class RoundtableError(RuntimeError):
    """Base class for all expected roundtable failures."""


class ApiError(RoundtableError):
    """A call to the OpenCode HTTP API failed."""


class CallTimeout(ApiError):
    """A single API call exceeded its timeout."""


class TurnError(RoundtableError):
    """An agent turn failed or produced no usable reply."""


class TurnTimeout(TurnError):
    """An agent turn exceeded the configured per-turn timeout."""
