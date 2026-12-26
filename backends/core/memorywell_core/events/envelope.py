"""Normalizes Event Grid Storage Queue deliveries into flattened payloads."""

from __future__ import annotations

import base64
import copy
import json
from dataclasses import dataclass
from typing import Any

from ..errors import InvalidOperationError
from ..json_util import compact_json


@dataclass(frozen=True)
class EventGridEnvelope:
    id: str
    event_type: str
    subject: str
    data: dict[str, Any]
    flattened_payload_json: str


def _read_optional_string(element: Any, key: str) -> str | None:
    if not isinstance(element, dict):
        return None
    value = element.get(key)
    return value if isinstance(value, str) else None


def _read_required_string(element: dict[str, Any], key: str) -> str:
    value = _read_optional_string(element, key)
    if value is None or not value.strip():
        raise InvalidOperationError(f"Event Grid queue message is missing '{key}'.")
    return value


def _parse_json(text: str) -> Any:
    return json.loads(text)


def _parse_root(message_body: str) -> Any:
    text = message_body.strip()
    try:
        return _parse_json(text)
    except json.JSONDecodeError:
        try:
            decoded = base64.b64decode(text, validate=True)
        except ValueError as decode_error:
            raise InvalidOperationError(
                "Malformed Event Grid queue message: expected JSON or base64-encoded JSON."
            ) from decode_error
        try:
            return _parse_json(decoded.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as decoded_error:
            raise InvalidOperationError(
                "Malformed Event Grid queue message payload."
            ) from decoded_error


class EventGridEnvelopeAdapter:
    MAX_MESSAGE_BYTES = 64 * 1024

    @staticmethod
    def adapt_message(
        message_body: str | None, expected_event_type: str
    ) -> list[EventGridEnvelope]:
        if message_body is None or not message_body.strip():
            raise InvalidOperationError("Event Grid queue message is empty.")
        if not expected_event_type or not expected_event_type.strip():
            raise InvalidOperationError("Expected event type is required.")
        if len(message_body.encode("utf-8")) > EventGridEnvelopeAdapter.MAX_MESSAGE_BYTES:
            raise InvalidOperationError(
                "Event Grid queue message exceeds the 65536-byte Storage Queue limit."
            )
        root = _parse_root(message_body)
        elements = root if isinstance(root, list) else [root]
        if not elements:
            raise InvalidOperationError("Event Grid queue message contained no events.")
        return [
            EventGridEnvelopeAdapter._adapt_event(element, expected_event_type)
            for element in elements
        ]

    @staticmethod
    def _adapt_event(element: Any, expected_event_type: str) -> EventGridEnvelope:
        if not isinstance(element, dict):
            raise InvalidOperationError("Event Grid queue message event must be a JSON object.")
        event_id = _read_required_string(element, "id")
        event_type = _read_required_string(element, "eventType")
        subject = _read_optional_string(element, "subject") or ""
        if event_type != expected_event_type:
            raise InvalidOperationError(
                f"Unexpected Event Grid event type '{event_type}' "
                f"(expected '{expected_event_type}')."
            )
        data = element.get("data")
        if not isinstance(data, dict):
            raise InvalidOperationError(
                "Event Grid queue message event is missing an object data payload."
            )
        flattened = copy.deepcopy(data)
        flattened["event_id"] = event_id
        flattened["event_type"] = event_type
        flattened["subject"] = subject
        return EventGridEnvelope(
            event_id,
            event_type,
            subject,
            copy.deepcopy(data),
            compact_json(flattened),
        )

    @staticmethod
    def _field(data: dict[str, Any], snake: str, camel: str) -> str | None:
        return _read_optional_string(data, snake) or _read_optional_string(data, camel)

    @staticmethod
    def _text(value: str | None) -> str:
        return value if value is not None else ""

    @staticmethod
    def _consumer_key(consumer: str, data: dict[str, Any]) -> str | None:
        text = EventGridEnvelopeAdapter._text
        memory_id = _read_optional_string(data, "memory_id") or _read_optional_string(
            data, "memoryId"
        )
        chronicle_id = EventGridEnvelopeAdapter._field(data, "chronicle_id", "chronicleId")
        contributor_id = EventGridEnvelopeAdapter._field(data, "contributor_id", "contributorId")
        if consumer == "cadence":
            return f"prompt:{text(chronicle_id)}:{text(contributor_id)}"
        if consumer == "transcription":
            return f"transcription:{text(memory_id)}"
        if consumer == "memory-writer":
            return f"memory:{text(memory_id)}"
        if consumer == "memory-digest":
            return f"digest:{text(chronicle_id)}"
        if consumer == "guardian-review":
            return f"guardian:{text(memory_id)}"
        if consumer == "owner-review":
            flag_id = EventGridEnvelopeAdapter._field(data, "flag_id", "flagId")
            return f"flag:{text(flag_id if flag_id is not None else memory_id)}"
        if consumer == "alias-requested":
            requested = EventGridEnvelopeAdapter._field(data, "requested_alias", "requestedAlias")
            return f"alias-request:{text(memory_id)}:{text(requested)}"
        if consumer == "alias-updated":
            display = EventGridEnvelopeAdapter._field(data, "display_alias", "displayAlias")
            return f"alias-update:{text(contributor_id)}:{text(chronicle_id)}:{text(display)}"
        return None

    @staticmethod
    def business_key(consumer: str, envelope: EventGridEnvelope) -> str:
        key = EventGridEnvelopeAdapter._consumer_key(consumer, envelope.data)
        if key is None:
            return envelope.id
        if not key.replace(":", "").strip():
            return f"{consumer}:{envelope.id}"
        return key
