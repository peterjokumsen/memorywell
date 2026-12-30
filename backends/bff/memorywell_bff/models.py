"""Shared BFF result, entity metadata and document helpers."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from memorywell_core.errors import InvalidOperationError
from memorywell_core.security import MemoryWellRole
from memorywell_core.time_util import utc_now


@dataclass(frozen=True)
class BffResult:
    status_code: int
    body: str = ""
    content_type: str = "text/plain"
    retry_after_seconds: int | None = None
    raw_body: bytes | None = None
    headers: Mapping[str, str] = field(default_factory=dict)

    @staticmethod
    def json_result(status: int, body: str) -> BffResult:
        return BffResult(status, body, "application/json")

    @staticmethod
    def text(status: int, body: str = "") -> BffResult:
        return BffResult(status, body, "text/plain")

    @staticmethod
    def binary(
        status: int,
        body: bytes,
        content_type: str,
        headers: Mapping[str, str] | None = None,
    ) -> BffResult:
        return BffResult(status, "", content_type, headers=dict(headers or {}), raw_body=body)


@dataclass(frozen=True)
class EntityDefinition:
    name: str
    partition_key_field: str
    required_fields: tuple[str, ...]
    defaults: Mapping[str, Any] = field(default_factory=dict)


class BffEntities:
    _ALL = (
        EntityDefinition("households", "id", ("name",)),
        EntityDefinition("chronicles", "householdId", ("name", "householdId")),
        EntityDefinition("contributors", "householdId", ("name", "householdId")),
        EntityDefinition("invites", "householdId", ("householdId",)),
        EntityDefinition("memories", "chronicleId", ("chronicleId",)),
        EntityDefinition("transcripts", "chronicleId", ("chronicleId",)),
        EntityDefinition("flags", "chronicleId", ("chronicleId",)),
        EntityDefinition("aliasHistory", "chronicleId", ("chronicleId",)),
    )
    ALL = _ALL

    @staticmethod
    def get(name: str) -> EntityDefinition:
        for entity in BffEntities._ALL:
            if entity.name == name:
                return entity
        raise InvalidOperationError(f"Unknown entity: {name}")


@dataclass(frozen=True)
class BffVersionedDocument:
    document: dict[str, Any]
    version: str


@dataclass(frozen=True)
class BffMembership:
    household_id: str
    contributor_id: str
    user_id: str
    role: MemoryWellRole


@dataclass(frozen=True)
class BffAccessDecision:
    allowed: bool
    status_code: int = 200
    message: str = ""
    role: MemoryWellRole | None = None

    @staticmethod
    def allow(role: MemoryWellRole | None) -> BffAccessDecision:
        return BffAccessDecision(True, role=role)

    @staticmethod
    def unauthorized() -> BffAccessDecision:
        return BffAccessDecision(False, 401, "Unauthorized")

    @staticmethod
    def forbidden() -> BffAccessDecision:
        return BffAccessDecision(False, 403, "Forbidden")


def read_string(document: Mapping[str, Any] | None, key: str) -> str | None:
    if not isinstance(document, Mapping):
        return None
    value = document.get(key)
    return value if isinstance(value, str) else None


def read_bool(document: Mapping[str, Any] | None, key: str) -> bool | None:
    if not isinstance(document, Mapping):
        return None
    value = document.get(key)
    return value if isinstance(value, bool) else None


def read_non_empty(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    return value


def is_truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value != 0
    if isinstance(value, float):
        return bool(value)
    if isinstance(value, str):
        return len(value) > 0
    if isinstance(value, list | dict):
        return len(value) > 0
    return False


def is_deleted(document: Mapping[str, Any] | None) -> bool:
    if not isinstance(document, Mapping):
        return False
    return is_truthy(document.get("isDeleted")) or is_truthy(document.get("deletedAt"))


def utc_now_string() -> str:
    return utc_now().strftime("%Y-%m-%dT%H:%M:%S.%fZ")


@dataclass(frozen=True)
class MemoryQueryVisibility:
    role: MemoryWellRole
    contributor_id: str | None = None
    user_id: str | None = None


@dataclass(frozen=True)
class MemoryCollectionQuery:
    household_id: str
    chronicle_id: str | None
    chronicle_ids: tuple[str, ...]
    contributor_filter: str | None
    visibility: MemoryQueryVisibility
    include_deleted: bool
    since: datetime | None
    offset: int
    limit: int | None
    search_text: str | None = None
    tag_filter: str | None = None
    date_from: datetime | None = None
    date_to: datetime | None = None


_YEAR_NONZERO = r"(?:[0-9]{3}[1-9]|[0-9]{2}[1-9][0-9]|[0-9][1-9][0-9]{2}|[1-9][0-9]{3})"
_LEAP_SUFFIX = r"(?:0[48]|[2468][048]|[13579][26])"
_LEAP_YEAR = rf"(?:[0-9]{{2}}{_LEAP_SUFFIX}|{_LEAP_SUFFIX}00)"
_CALENDAR_DATE_BODY = (
    rf"(?:{_LEAP_YEAR}-02-29|"
    rf"{_YEAR_NONZERO}-(?:"
    rf"(?:0[13578]|1[02])-(?:0[1-9]|[12][0-9]|3[01])|"
    rf"(?:0[469]|11)-(?:0[1-9]|[12][0-9]|30)|"
    rf"02-(?:0[1-9]|1[0-9]|2[0-8]))"
    r")"
)
CALENDAR_DATE_PATTERN = rf"^{_CALENDAR_DATE_BODY}$"
_HOUR_24 = r"(?:[01][0-9]|2[0-3])"
CALENDAR_TIMESTAMP_PATTERN = (
    rf"^{_CALENDAR_DATE_BODY}(?:[T ]{_HOUR_24}:[0-5][0-9]:[0-5][0-9]"
    rf"(?:\.[0-9]+)?(?:Z|[+-]{_HOUR_24}:[0-5][0-9])?)?$"
)
_CALENDAR_DATE_RE = re.compile(CALENDAR_DATE_PATTERN)
_CALENDAR_TIMESTAMP_RE = re.compile(CALENDAR_TIMESTAMP_PATTERN)


def parse_calendar_date(value: str | None) -> datetime | None:
    if value is None:
        return None
    trimmed = value.strip()
    if not _CALENDAR_DATE_RE.match(trimmed):
        return None
    try:
        return datetime.strptime(trimmed, "%Y-%m-%d").replace(tzinfo=UTC)
    except ValueError:
        return None


def parse_calendar_timestamp(value: str | None) -> datetime | None:
    if value is None:
        return None
    trimmed = value.strip()
    if not _CALENDAR_TIMESTAMP_RE.match(trimmed):
        return None
    return parse_memory_filter_time(trimmed)


def parse_memory_filter_time(value: str) -> datetime | None:
    trimmed = value.strip()
    try:
        parsed = datetime.fromisoformat(trimmed.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except ValueError:
        pass
    try:
        date_value = datetime.strptime(trimmed, "%Y-%m-%d")
        return date_value.replace(tzinfo=UTC)
    except ValueError:
        return None


IDEMPOTENCY_EVIDENCE_FIELD = "idempotencyEvidence"


def idempotency_evidence_map(document: Mapping[str, Any] | None) -> dict[str, str]:
    if not isinstance(document, Mapping):
        return {}
    raw = document.get(IDEMPOTENCY_EVIDENCE_FIELD)
    if not isinstance(raw, Mapping):
        return {}
    return {
        str(request_id): str(digest)
        for request_id, digest in raw.items()
        if isinstance(request_id, str)
        and request_id.strip()
        and isinstance(digest, str)
        and digest.strip()
    }


def merge_idempotency_evidence(
    document: dict[str, Any], evidence: Mapping[str, str] | None
) -> dict[str, Any]:
    if not evidence:
        return document
    merged = idempotency_evidence_map(document)
    for request_id, digest in evidence.items():
        if request_id.strip() and digest.strip():
            merged[request_id] = digest
    document[IDEMPOTENCY_EVIDENCE_FIELD] = merged
    return document


def has_idempotency_evidence(
    document: Mapping[str, Any] | None, request_id: str | None, digest: str | None
) -> bool:
    if not request_id or not digest or not isinstance(document, Mapping):
        return False
    if idempotency_evidence_map(document).get(request_id) == digest:
        return True
    legacy = read_string(document, "idempotencyDigest")
    return legacy == f"{request_id}:{digest}"


def memory_timestamp(document: Mapping[str, Any]) -> datetime:
    for key in ("createdAt", "date"):
        raw = read_string(document, key)
        if raw and raw.strip():
            parsed = parse_memory_filter_time(raw)
            if parsed is not None:
                return parsed
    return datetime.min.replace(tzinfo=UTC)


def memory_effective_date(document: Mapping[str, Any]) -> datetime | None:
    parsed_date = parse_calendar_date(read_string(document, "date"))
    if parsed_date is not None:
        return parsed_date
    return parse_calendar_timestamp(read_string(document, "createdAt"))


def memory_is_private(document: Mapping[str, Any]) -> bool:
    value = document.get("isPrivate")
    return value if isinstance(value, bool) else False


def memory_matches_contributor(
    document: Mapping[str, Any],
    contributor_id: str | None,
    user_id: str | None,
) -> bool:
    author = read_string(document, "contributorId")
    if author is None or not author.strip():
        return False
    if contributor_id is not None and author.lower() == contributor_id.lower():
        return True
    return user_id is not None and author == user_id


def memory_visible_to_role(
    document: Mapping[str, Any],
    visibility: MemoryQueryVisibility,
) -> bool:
    if visibility.role is MemoryWellRole.OBSERVER:
        return not memory_is_private(document)
    if visibility.role is MemoryWellRole.FULL_CONTRIBUTOR:
        return memory_matches_contributor(document, visibility.contributor_id, visibility.user_id)
    return True
