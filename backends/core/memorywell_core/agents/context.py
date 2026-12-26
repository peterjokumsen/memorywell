"""Ambient household/agent context for AI calls."""

from __future__ import annotations

import contextvars
from typing import Any


class AiCallContext:
    _current: contextvars.ContextVar[AiCallContext | None] = contextvars.ContextVar(
        "memorywell_ai_call_context", default=None
    )

    def __init__(self, household_id: str | None, agent: str, token: Any = None) -> None:
        self.household_id = household_id
        self.agent = agent if agent and agent.strip() else "unknown"
        self._token = token

    @classmethod
    def current(cls) -> AiCallContext | None:
        return cls._current.get()

    @classmethod
    def begin(cls, household_id: str | None, agent: str) -> AiCallContext:
        context = cls(household_id, agent)
        context._token = cls._current.set(context)
        return context

    def __enter__(self) -> AiCallContext:
        return self

    def __exit__(self, *_args: object) -> None:
        self.dispose()

    def dispose(self) -> None:
        if self._token is not None:
            try:
                self._current.reset(self._token)
            except ValueError:
                pass
            self._token = None
