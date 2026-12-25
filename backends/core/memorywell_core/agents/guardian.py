"""Guardian scoring, flag events and alias validation."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ..errors import InvalidOperationError
from ..events.domain import DomainEvent
from .clients import ChatMessage, IChatCompletionClient


@dataclass(frozen=True)
class GuardianScore:
    safety: float = 0
    sensitivity: float = 0
    quality: float = 1
    duplicate: float = 0
    reasons: Sequence[str] = ()

    @property
    def flagged(self) -> bool:
        return (
            self.safety >= 0.7
            or self.sensitivity >= 0.7
            or self.duplicate >= 0.8
            or self.quality < 0.3
        )


@dataclass(frozen=True)
class GuardianFlag:
    memory_id: str
    reason: str
    score: float
    status: str = "pending"


def _read_number(source: Mapping[str, Any], key: str, fallback: float) -> float:
    value = source.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return fallback
    return float(value)


def _read_reasons(source: Mapping[str, Any]) -> tuple[str, ...]:
    values = source.get("reasons")
    if not isinstance(values, list):
        return ()
    return tuple(value for value in values if isinstance(value, str))


class Guardian:
    SCORING_SYSTEM = (
        "You score a family memory submission for safety, sensitivity, quality, "
        "and duplicate-likelihood. Return JSON with keys: safety (0-1), "
        "sensitivity (0-1), quality (0-1), duplicate (0-1), reasons (list of "
        "short strings)."
    )

    @staticmethod
    def build_scoring_prompt(text: str) -> list[ChatMessage]:
        return [
            ChatMessage("system", Guardian.SCORING_SYSTEM),
            ChatMessage("user", text),
        ]

    @staticmethod
    async def score_async(text: str, completion_client: IChatCompletionClient) -> GuardianScore:
        response = await completion_client.complete_async(Guardian.build_scoring_prompt(text), True)
        try:
            root = json.loads(response)
        except json.JSONDecodeError as error:
            raise InvalidOperationError("Guardian returned invalid JSON.") from error
        if not isinstance(root, dict):
            raise InvalidOperationError("Guardian score payload must be an object.")
        return GuardianScore(
            _read_number(root, "safety", 0),
            _read_number(root, "sensitivity", 0),
            _read_number(root, "quality", 1),
            _read_number(root, "duplicate", 0),
            _read_reasons(root),
        )

    @staticmethod
    def build_flag(memory_id: str, score: GuardianScore) -> GuardianFlag:
        reason = ",".join(score.reasons) if score.reasons else "threshold"
        top = max(
            score.safety,
            score.sensitivity,
            score.duplicate,
            1 - score.quality,
        )
        return GuardianFlag(memory_id, reason, top)

    @staticmethod
    def emit_memory_flagged(
        memory_id: str,
        score: GuardianScore,
        flag_id: str | None = None,
        household_id: str | None = None,
        chronicle_id: str | None = None,
        contributor_id: str | None = None,
    ) -> DomainEvent:
        flag = Guardian.build_flag(memory_id, score)
        data: dict[str, Any] = {
            "memory_id": flag.memory_id,
            "reason": flag.reason,
            "score": flag.score,
            "status": flag.status,
        }
        if flag_id is not None:
            data["flag_id"] = flag_id
        if household_id is not None:
            data["household_id"] = household_id
        if chronicle_id is not None:
            data["chronicle_id"] = chronicle_id
        if contributor_id is not None:
            data["contributor_id"] = contributor_id
        return DomainEvent("memory.flagged", f"memories/{memory_id}", data, id=flag_id)

    @staticmethod
    def validate_alias(
        requested: str,
        existing: set[str],
        own_current: str | None = None,
    ) -> tuple[bool, str]:
        if not requested or not requested.strip():
            return False, "empty"
        if requested in existing and requested != own_current:
            return False, "not-unique"
        if len(requested) > 40:
            return False, "too-long"
        if requested != own_current and requested in existing:
            return False, "conflict"
        return True, "ok"

    @staticmethod
    def apply_alias(
        contributor_id: str,
        new_alias: str,
        chronicle_id: str | None = None,
        previous_alias: str | None = None,
        household_id: str | None = None,
        memory_id: str | None = None,
    ) -> DomainEvent:
        data: dict[str, Any] = {
            "contributor_id": contributor_id,
            "display_alias": new_alias,
        }
        if chronicle_id is not None:
            data["chronicle_id"] = chronicle_id
        if previous_alias is not None:
            data["previous_alias"] = previous_alias
        if household_id is not None:
            data["household_id"] = household_id
        if memory_id is not None:
            data["memory_id"] = memory_id
        subject = (
            f"contributors/{contributor_id}/aliases"
            if chronicle_id is None
            else f"contributors/{contributor_id}/aliases/{chronicle_id}"
        )
        return DomainEvent("alias.updated", subject, data)
