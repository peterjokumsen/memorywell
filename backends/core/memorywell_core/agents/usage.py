"""AI pricing, pseudonymous usage tracking, quotas and result caches."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import threading
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from enum import Enum
from typing import Any

from ..config import Settings
from ..errors import AiQuotaExceededError
from ..time_util import utc_now
from .context import AiCallContext


class AiUsageKind(Enum):
    CHAT = "chat"
    EMBEDDING = "embedding"
    AUDIO = "audio"


@dataclass(frozen=True)
class AgentQuota:
    daily_cost_limit: Decimal
    daily_request_limit: int


@dataclass(frozen=True)
class AiQuotaOptions:
    daily_cost_limit_per_household: Decimal = Decimal("1.00")
    daily_request_limit_per_household: int = 500
    default_agent_daily_cost_limit: Decimal = Decimal("1.00")
    default_agent_daily_request_limit: int = 500
    estimated_call_cost: Decimal = Decimal("0.01")
    agent_limits: Mapping[str, AgentQuota] = field(default_factory=dict)

    @classmethod
    def from_configuration(
        cls, settings: Settings | Mapping[str, str | None] | None
    ) -> AiQuotaOptions:
        config = settings if isinstance(settings, Settings) else Settings(settings)
        limits: dict[str, AgentQuota] = {}
        for agent in (
            "curator",
            "guardian",
            "prompter",
            "rag",
            "embedding",
            "transcription",
        ):
            cost = _read_decimal(config, f"AI_DAILY_COST_LIMIT_{agent.upper()}")
            requests = _read_int(config, f"AI_DAILY_REQUEST_LIMIT_{agent.upper()}")
            if cost is not None or requests is not None:
                limits[agent] = AgentQuota(
                    cost if cost is not None else _default_agent_cost(config),
                    requests if requests is not None else _default_agent_requests(config),
                )
        return cls(
            daily_cost_limit_per_household=_read_decimal(
                config, "AI_DAILY_COST_LIMIT_PER_HOUSEHOLD"
            )
            or Decimal("1.00"),
            daily_request_limit_per_household=_read_int(
                config, "AI_DAILY_REQUEST_LIMIT_PER_HOUSEHOLD"
            )
            or 500,
            default_agent_daily_cost_limit=_default_agent_cost(config),
            default_agent_daily_request_limit=_default_agent_requests(config),
            estimated_call_cost=_read_decimal(config, "AI_ESTIMATED_CALL_COST") or Decimal("0.01"),
            agent_limits=limits,
        )


def _read_decimal(config: Settings, key: str) -> Decimal | None:
    raw = config.get(key)
    if raw is None:
        return None
    try:
        return Decimal(raw.strip().replace(",", ""))
    except InvalidOperation:
        return None


def _read_int(config: Settings, key: str) -> int | None:
    raw = config.get(key)
    if raw is None:
        return None
    try:
        return int(raw.strip())
    except ValueError:
        return None


def _default_agent_cost(config: Settings) -> Decimal:
    return _read_decimal(config, "AI_DAILY_COST_LIMIT_PER_AGENT") or Decimal("1.00")


def _default_agent_requests(config: Settings) -> int:
    return _read_int(config, "AI_DAILY_REQUEST_LIMIT_PER_AGENT") or 500


class AiPricing:
    VERSION = "2026-12"

    _CHAT_PRICES = {
        "gpt-4o-mini": (Decimal("0.15"), Decimal("0.60")),
        "gpt-4o": (Decimal("2.50"), Decimal("10.00")),
        "gpt-4.1-mini": (Decimal("0.40"), Decimal("1.60")),
    }
    _EMBEDDING_PRICES = {
        "text-embedding-3-small": Decimal("0.02"),
        "text-embedding-3-large": Decimal("0.13"),
    }
    _AUDIO_PRICES = {
        "whisper-1": Decimal("0.006"),
        "gpt-4o-transcribe": Decimal("0.006"),
    }

    @staticmethod
    def _round(value: Decimal) -> Decimal:
        return value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)

    @staticmethod
    def _resolve(prices: Mapping[str, Any], model: str, fallback: Any) -> Any:
        if not model or not model.strip():
            return fallback
        lowered = model.lower()
        for key, value in prices.items():
            if key.lower() == lowered:
                return value
        for key, value in prices.items():
            if key.lower() in lowered:
                return value
        return fallback

    @classmethod
    def estimate_chat(cls, model: str, prompt_tokens: int, completion_tokens: int) -> Decimal:
        price_in, price_out = cls._resolve(
            cls._CHAT_PRICES, model, (Decimal("0.15"), Decimal("0.60"))
        )
        cost = (
            Decimal(prompt_tokens) / Decimal(1_000_000) * price_in
            + Decimal(completion_tokens) / Decimal(1_000_000) * price_out
        )
        return cls._round(cost)

    @classmethod
    def estimate_embedding(cls, model: str, prompt_tokens: int) -> Decimal:
        price = cls._resolve(cls._EMBEDDING_PRICES, model, Decimal("0.02"))
        return cls._round(Decimal(prompt_tokens) / Decimal(1_000_000) * price)

    @classmethod
    def estimate_audio(cls, model: str, audio_seconds: float) -> Decimal:
        if audio_seconds <= 0:
            return Decimal(0)
        price = cls._resolve(cls._AUDIO_PRICES, model, Decimal("0.006"))
        cost = Decimal(str(audio_seconds)) / Decimal(60) * price
        return cls._round(cost)

    @classmethod
    def estimate(
        cls,
        kind: AiUsageKind,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        audio_seconds: float,
    ) -> Decimal:
        if kind is AiUsageKind.CHAT:
            return cls.estimate_chat(model, prompt_tokens, completion_tokens)
        if kind is AiUsageKind.EMBEDDING:
            return cls.estimate_embedding(model, prompt_tokens)
        if kind is AiUsageKind.AUDIO:
            return cls.estimate_audio(model, audio_seconds)
        return Decimal(0)


class AiPseudonym:
    @staticmethod
    def for_household(household_id: str | None) -> str:
        if household_id is None or not household_id.strip():
            return "unknown"
        digest = hashlib.sha256(
            ("memorywell-ai|" + household_id.strip()).encode("utf-8")
        ).hexdigest()
        return "hh-" + digest[:16].lower()


@dataclass(frozen=True)
class AiUsageRecord:
    pricing_version: str
    household_hash: str
    agent: str
    model: str
    kind: AiUsageKind
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    requests: int
    audio_seconds: float
    estimated_cost: Decimal
    timestamp: datetime


@dataclass
class _Totals:
    cost: Decimal = Decimal(0)
    requests: int = 0


@dataclass
class _CallState:
    household_key: str
    agent_key: str
    household_hash: str
    agent: str
    kind: AiUsageKind
    reserved_cost: Decimal
    timestamp: datetime


class AiUsageTracker:
    def __init__(
        self,
        options: AiQuotaOptions | None = None,
        logger: logging.Logger | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._options = options or AiQuotaOptions()
        self._logger = logger
        self._now = now or utc_now
        self._gate = threading.Lock()
        self._household: dict[str, _Totals] = {}
        self._agent: dict[str, _Totals] = {}
        self._records: list[AiUsageRecord] = []

    @property
    def options(self) -> AiQuotaOptions:
        return self._options

    def begin_call(
        self,
        household_id: str | None,
        agent: str,
        kind: AiUsageKind,
        estimated_cost: Decimal | None = None,
    ) -> AiCallLease:
        timestamp = self._now()
        day = timestamp.astimezone(UTC).strftime("%Y-%m-%d")
        household_hash = AiPseudonym.for_household(household_id)
        household_key = f"{day}|{household_hash}"
        agent_key = f"{household_key}|{agent}"
        reserve = (
            estimated_cost if estimated_cost is not None else self._options.estimated_call_cost
        )
        with self._gate:
            household_totals = self._household.setdefault(household_key, _Totals())
            if self._exceeds(
                household_totals,
                reserve,
                self._options.daily_cost_limit_per_household,
                self._options.daily_request_limit_per_household,
            ):
                limit_kind = (
                    "household-requests"
                    if household_totals.requests >= self._options.daily_request_limit_per_household
                    else "household-cost"
                )
                raise AiQuotaExceededError(household_hash, agent, limit_kind)
            quota = self._resolve_agent_quota(agent)
            agent_totals = self._agent.setdefault(agent_key, _Totals())
            if self._exceeds(
                agent_totals, reserve, quota.daily_cost_limit, quota.daily_request_limit
            ):
                limit_kind = (
                    "agent-requests"
                    if agent_totals.requests >= quota.daily_request_limit
                    else "agent-cost"
                )
                raise AiQuotaExceededError(household_hash, agent, limit_kind)
            household_totals.cost += reserve
            household_totals.requests += 1
            agent_totals.cost += reserve
            agent_totals.requests += 1
            state = _CallState(
                household_key,
                agent_key,
                household_hash,
                agent,
                kind,
                reserve,
                timestamp,
            )
            return AiCallLease(self, state)

    def record_usage(
        self,
        household_id: str | None,
        agent: str,
        kind: AiUsageKind,
        model: str,
        prompt_tokens: int,
        completion_tokens: int = 0,
        audio_seconds: float = 0.0,
    ) -> None:
        lease = self.begin_call(household_id, agent, kind)
        lease.complete(model, prompt_tokens, completion_tokens, audio_seconds)

    def complete(
        self,
        lease: AiCallLease,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        audio_seconds: float,
    ) -> None:
        cost = AiPricing.estimate(
            lease.kind, model, prompt_tokens, completion_tokens, audio_seconds
        )
        with self._gate:
            if lease.completed:
                return
            lease.completed = True
            self._adjust(lease.household_key, lease.agent_key, cost - lease.reserved_cost)
            record = AiUsageRecord(
                AiPricing.VERSION,
                lease.household_hash,
                lease.agent,
                model,
                lease.kind,
                prompt_tokens,
                completion_tokens,
                prompt_tokens + completion_tokens,
                1,
                audio_seconds,
                cost,
                lease.timestamp,
            )
            self._records.append(record)
            if self._logger is not None:
                self._logger.info(
                    "AI usage pricing=%s household=%s agent=%s model=%s kind=%s "
                    "promptTokens=%s completionTokens=%s audioSeconds=%s cost=%s",
                    record.pricing_version,
                    record.household_hash,
                    record.agent,
                    record.model,
                    record.kind.value,
                    record.prompt_tokens,
                    record.completion_tokens,
                    record.audio_seconds,
                    record.estimated_cost,
                )

    def release(self, lease: AiCallLease) -> None:
        with self._gate:
            if lease.completed:
                return
            lease.completed = True
            self._adjust(lease.household_key, lease.agent_key, -lease.reserved_cost)

    def get_records(self) -> list[AiUsageRecord]:
        with self._gate:
            return list(self._records)

    def _adjust(self, household_key: str, agent_key: str, delta: Decimal) -> None:
        household = self._household.get(household_key)
        if household is not None:
            household.cost += delta
        agent = self._agent.get(agent_key)
        if agent is not None:
            agent.cost += delta

    def _resolve_agent_quota(self, agent: str) -> AgentQuota:
        return self._options.agent_limits.get(
            agent,
            AgentQuota(
                self._options.default_agent_daily_cost_limit,
                self._options.default_agent_daily_request_limit,
            ),
        )

    @staticmethod
    def _exceeds(
        totals: _Totals, reserve: Decimal, cost_limit: Decimal, request_limit: int
    ) -> bool:
        cost_exceeded = cost_limit > 0 and totals.cost + reserve > cost_limit
        requests_exceeded = request_limit > 0 and totals.requests >= request_limit
        return cost_exceeded or requests_exceeded


class AiCallLease:
    def __init__(self, tracker: AiUsageTracker, state: _CallState) -> None:
        self._tracker = tracker
        self._state = state
        self.completed = False

    @property
    def household_key(self) -> str:
        return self._state.household_key

    @property
    def agent_key(self) -> str:
        return self._state.agent_key

    @property
    def household_hash(self) -> str:
        return self._state.household_hash

    @property
    def agent(self) -> str:
        return self._state.agent

    @property
    def kind(self) -> AiUsageKind:
        return self._state.kind

    @property
    def reserved_cost(self) -> Decimal:
        return self._state.reserved_cost

    @property
    def timestamp(self) -> datetime:
        return self._state.timestamp

    def complete(
        self,
        model: str,
        prompt_tokens: int,
        completion_tokens: int = 0,
        audio_seconds: float = 0.0,
    ) -> None:
        self._tracker.complete(self, model, prompt_tokens, completion_tokens, audio_seconds)

    def __enter__(self) -> AiCallLease:
        return self

    def __exit__(self, *_args: object) -> None:
        self.dispose()

    def dispose(self) -> None:
        self._tracker.release(self)


class CachingEmbeddingClient:
    def __init__(self, inner: Any, model_version: str, max_entries: int = 1024) -> None:
        self._inner = inner
        self._model_version = model_version
        self._max_entries = max_entries
        self._cache: dict[str, asyncio.Task[list[float]]] = {}
        self._gate = threading.Lock()

    @property
    def count(self) -> int:
        with self._gate:
            return len(self._cache)

    @staticmethod
    def cache_key(model_version: str, household_id: str | None, content: str) -> str:
        content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest().lower()
        return f"{model_version}|{AiPseudonym.for_household(household_id)}|{content_hash}"

    async def generate_embedding_async(self, text: str) -> list[float]:
        context = AiCallContext.current()
        key = self.cache_key(
            self._model_version,
            context.household_id if context else None,
            text,
        )
        with self._gate:
            if len(self._cache) >= self._max_entries and key not in self._cache:
                self._cache.clear()
            task = self._cache.get(key)
            if task is None:
                task = asyncio.create_task(self._generate_task(key, text))
                self._cache[key] = task
        return list(await asyncio.shield(task))

    async def _generate_task(self, key: str, text: str) -> list[float]:
        try:
            embedding = await self._inner.generate_embedding_async(text)
            return [float(value) for value in embedding]
        except BaseException:
            with self._gate:
                if self._cache.get(key) is asyncio.current_task():
                    del self._cache[key]
            raise


class TranscriptionResultCache:
    def __init__(self, max_entries: int = 1024) -> None:
        self._max_entries = max_entries
        self._cache: dict[str, asyncio.Task[str]] = {}
        self._gate = threading.Lock()

    @property
    def count(self) -> int:
        with self._gate:
            return len(self._cache)

    async def get_or_add_async(
        self,
        content_hash: str,
        model_version: str,
        factory: Callable[[], Awaitable[str]],
    ) -> str:
        context = AiCallContext.current()
        household_id = context.household_id if context else None
        pseudonym = AiPseudonym.for_household(household_id)
        key = f"{model_version}|{pseudonym}|{content_hash}"
        with self._gate:
            if len(self._cache) >= self._max_entries and key not in self._cache:
                self._cache.clear()
            task = self._cache.get(key)
            if task is None:
                task = asyncio.create_task(self._run_task(key, factory))
                self._cache[key] = task
        return await asyncio.shield(task)

    async def _run_task(self, key: str, factory: Callable[[], Awaitable[str]]) -> str:
        try:
            return await factory()
        except BaseException:
            with self._gate:
                if self._cache.get(key) is asyncio.current_task():
                    del self._cache[key]
            raise
