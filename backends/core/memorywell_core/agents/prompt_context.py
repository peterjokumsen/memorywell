"""Prompt context data and memory enrichment."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..errors import AiQuotaExceededError, InvalidOperationError
from .context import AiCallContext


@dataclass(frozen=True)
class PromptContext:
    chronicle_id: str
    contributor_id: str
    alias: str
    persona: str = "warm-family"
    memories: tuple[str, ...] | None = None
    mode: str = "checkin"
    new_memory: str | None = None
    household_id: str | None = None


class PromptContextService:
    def __init__(self, retriever: object) -> None:
        self._retriever: Any = retriever

    async def enrich_async(self, context: PromptContext) -> PromptContext:
        if context.memories:
            return context
        query = (
            context.new_memory
            if context.new_memory and context.new_memory.strip()
            else "Ask a warm check-in question about a family memory"
        )
        try:
            with AiCallContext.begin(context.chronicle_id, "rag"):
                memories = await self._retriever.retrieve_async(
                    context.chronicle_id,
                    context.contributor_id,
                    query,
                    5,
                    context.household_id,
                )
        except (AiQuotaExceededError, InvalidOperationError):
            memories = []
        return PromptContext(
            chronicle_id=context.chronicle_id,
            contributor_id=context.contributor_id,
            alias=context.alias,
            persona=context.persona,
            memories=tuple(memories),
            mode=context.mode,
            new_memory=context.new_memory,
            household_id=context.household_id,
        )
