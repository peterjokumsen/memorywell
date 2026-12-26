"""Multipart upload parsing and voice.received event publication."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any

from memorywell_core.events import DomainEvent, IEventPublisher
from memorywell_core.persistence import Uuid5
from memorywell_core.security import AuthenticatedPrincipal

from .authorization import BffAuthorizationService
from .models import BffResult

MAX_UPLOAD_BYTES = 10 * 1024 * 1024


@dataclass(frozen=True)
class BffUploadFile:
    file_name: str
    content_type: str
    size: int


@dataclass(frozen=True)
class BffUploadForm:
    fields: dict[str, str]
    file: BffUploadFile | None


@dataclass(frozen=True)
class BffUploadParseOutcome:
    form: BffUploadForm | None
    too_large: bool


def _read_boundary(content_type: str) -> str | None:
    for part in content_type.split(";"):
        trimmed = part.strip()
        if not trimmed.lower().startswith("boundary="):
            continue
        value = trimmed[len("boundary=") :].strip()
        if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
            return value[1:-1]
        return value
    return None


def _index_of(source: bytes, pattern: bytes, start: int = 0) -> int:
    if not pattern or len(source) < len(pattern):
        return -1
    return source.find(pattern, max(0, start))


def _header_value(headers: str, name: str) -> str | None:
    for line in headers.split("\r\n"):
        colon = line.find(":")
        if colon <= 0:
            continue
        if line[:colon].strip().lower() == name.lower():
            return line[colon + 1 :].strip()
    return None


def _parameter_value(header: str | None, name: str) -> str | None:
    if header is None or not header.strip():
        return None
    prefix = name.lower() + "="
    for segment in header.split(";"):
        trimmed = segment.strip()
        if not trimmed.lower().startswith(prefix):
            continue
        value = trimmed[len(name) + 1 :].strip()
        if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
            return value[1:-1]
        return value
    return None


class BffMultipartParser:
    MAX_UPLOAD_BYTES = MAX_UPLOAD_BYTES

    @classmethod
    async def parse_async(cls, content_type: str | None, body: bytes) -> BffUploadParseOutcome:
        if not content_type or not content_type.strip():
            return BffUploadParseOutcome(None, False)
        if not content_type.lower().startswith("multipart/form-data"):
            return BffUploadParseOutcome(None, False)
        boundary = _read_boundary(content_type)
        if not boundary:
            return BffUploadParseOutcome(None, False)
        if len(body) > cls.MAX_UPLOAD_BYTES:
            return BffUploadParseOutcome(None, True)
        form = cls._parse_parts(body, ("--" + boundary).encode("utf-8"))
        return BffUploadParseOutcome(form, False)

    @classmethod
    def _parse_parts(cls, data: bytes, delimiter: bytes) -> BffUploadForm | None:
        fields: dict[str, str] = {}
        file: BffUploadFile | None = None
        position = _index_of(data, delimiter, 0)
        while position >= 0:
            part_start = position + len(delimiter)
            if data[part_start : part_start + 2] == b"--":
                break
            if data[part_start : part_start + 2] == b"\r\n":
                part_start += 2
            next_position = _index_of(data, delimiter, part_start)
            if next_position < 0:
                break
            parsed_file = cls._parse_part(data[part_start:next_position], fields)
            if parsed_file is not None:
                file = parsed_file
            position = next_position
        if not fields and file is None:
            return None
        return BffUploadForm(fields, file)

    @classmethod
    def _parse_part(cls, part: bytes, fields: dict[str, str]) -> BffUploadFile | None:
        separator = _index_of(part, b"\r\n\r\n", 0)
        if separator < 0:
            return None
        header_text = part[:separator].decode("utf-8", errors="replace")
        content = part[separator + 4 :]
        if len(content) >= 2 and content[-2:] == b"\r\n":
            content = content[:-2]
        disposition = _header_value(header_text, "Content-Disposition")
        name = _parameter_value(disposition, "name")
        if not name or not name.strip():
            return None
        file_name = _parameter_value(disposition, "filename")
        if file_name is None:
            fields[name] = content.decode("utf-8", errors="replace")
            return None
        content_type = _header_value(header_text, "Content-Type") or "application/octet-stream"
        return BffUploadFile(file_name, content_type, len(content))


class BffUploadService:
    def __init__(
        self, event_publisher: IEventPublisher, authorization: BffAuthorizationService
    ) -> None:
        self._event_publisher = event_publisher
        self._authorization = authorization

    async def upload_async(
        self,
        principal: AuthenticatedPrincipal | None,
        content_type: str | None,
        body: bytes,
    ) -> BffResult:
        if principal is None:
            return _json_error(401, "Unauthorized")
        parsed = await BffMultipartParser.parse_async(content_type, body)
        if parsed.too_large:
            return _json_error(413, "Upload exceeds maximum size")
        form = parsed.form
        if form is None:
            return _json_error(422, "file is required")
        chronicle_id = form.fields.get("chronicle_id")
        household_id = form.fields.get("household_id")
        scope_document: dict[str, Any] = {}
        if household_id and household_id.strip():
            scope_document["householdId"] = household_id
        if chronicle_id and chronicle_id.strip():
            scope_document["chronicleId"] = chronicle_id
        decision = await self._authorization.authorize_async(
            principal, "uploads", "POST", household_id, scope_document
        )
        if not decision.allowed:
            return _json_error(decision.status_code, decision.message)
        if form.file is None:
            return _json_error(422, "file is required")
        file = form.file
        memory_id = form.fields.get("memory_id")
        if not memory_id or not memory_id.strip():
            memory_id = str(uuid.uuid4())
        event_id = str(Uuid5.create(f"voice.received|{memory_id}"))
        await self._event_publisher.publish_async(
            DomainEvent(
                "voice.received",
                f"uploads/{memory_id}",
                {
                    "memory_id": memory_id,
                    "chronicle_id": form.fields.get("chronicle_id"),
                    "contributor_id": form.fields.get("contributor_id"),
                    "filename": file.file_name,
                    "size": file.size,
                    "content_type": file.content_type,
                },
                id=event_id,
            )
        )
        return BffResult.json_result(
            200,
            json.dumps(
                {
                    "filename": file.file_name,
                    "size": file.size,
                    "status": "queued",
                    "event_id": event_id,
                },
                separators=(",", ":"),
            ),
        )


def _json_error(status: int, detail: str) -> BffResult:
    return BffResult.json_result(status, json.dumps({"detail": detail}, separators=(",", ":")))
