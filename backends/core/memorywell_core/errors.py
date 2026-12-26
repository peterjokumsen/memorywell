"""Domain exceptions shared by MemoryWell backend modules."""

from __future__ import annotations


class InvalidOperationError(RuntimeError):
    """Operation cannot proceed in the current configuration or state."""


class AiQuotaExceededError(Exception):
    """Raised when a household or agent AI quota would be exceeded."""

    def __init__(self, household_hash: str, agent: str, limit_kind: str) -> None:
        super().__init__(
            f"AI usage quota exceeded for household {household_hash} agent {agent} "
            f"({limit_kind}). Please try again later."
        )
        self.household_hash = household_hash
        self.agent = agent
        self.limit_kind = limit_kind
