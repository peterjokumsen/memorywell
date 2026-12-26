"""Prompter prompt building, alias helpers and cadence rules."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from ..time_util import add_months, utc_now
from .clients import ChatMessage, IChatCompletionClient
from .persona import Persona
from .prompt_context import PromptContext


class Prompter:
    @staticmethod
    async def generate_question_async(
        context: PromptContext, completion_client: IChatCompletionClient
    ) -> str:
        return await completion_client.complete_async(Prompter.build_prompt(context), False)

    @staticmethod
    def build_prompt(context: PromptContext) -> list[ChatMessage]:
        memories = context.memories or ()
        memories_text = "\n".join(f"- {memory}" for memory in memories) if memories else "(none)"
        if context.mode == "followup" and context.new_memory is not None:
            user = (
                f"Contributor alias: {context.alias}\n"
                f"Chronicle: {context.chronicle_id}\n"
                f"New memory just shared: {context.new_memory}\n"
                "Ask one short question that digs into a detail or feeling from "
                "that memory."
            )
        else:
            user = (
                f"Contributor alias: {context.alias}\n"
                f"Chronicle: {context.chronicle_id}\n"
                "Relevant memories:\n"
                f"{memories_text}\n"
                "Ask one short question that invites a new memory."
            )
        return [
            ChatMessage("system", Persona.get(context.persona)),
            ChatMessage("user", user),
        ]

    @staticmethod
    def snapshot_alias(alias: str) -> str:
        return alias

    @staticmethod
    def get_alias(contributor: object, chronicle_id: str) -> str:
        if not isinstance(contributor, dict) or "displayAlias" not in contributor:
            if isinstance(contributor, dict):
                return "Contributor"
            return "" if contributor is None else str(contributor)
        aliases = contributor.get("displayAlias")
        if isinstance(aliases, dict):
            exact = aliases.get(chronicle_id)
            if isinstance(exact, str):
                return exact
            for value in aliases.values():
                if isinstance(value, str):
                    return value
        return "Contributor"

    @staticmethod
    def is_due(cadence: str, last_at: datetime | None, now: datetime | None = None) -> bool:
        current = now or utc_now()
        if cadence in {"none", "special-occasions"}:
            return False
        if last_at is None:
            return True
        previous = last_at.astimezone(UTC)
        current_utc = current.astimezone(UTC)
        if cadence == "weekly":
            return current_utc >= previous + timedelta(days=7)
        if cadence == "monthly":
            return current_utc >= add_months(previous, 1)
        return False
