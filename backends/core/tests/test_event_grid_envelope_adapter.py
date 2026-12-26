import base64
import json

import pytest

from memorywell_core.errors import InvalidOperationError
from memorywell_core.events import EventGridEnvelopeAdapter


def _event(event_id: str, event_type: str, subject: str, data: object) -> dict:
    return {"id": event_id, "eventType": event_type, "subject": subject, "data": data}


def test_adapts_single_event_and_flattens_domain_data() -> None:
    message = json.dumps(
        _event(
            "evt-1",
            "memory.recorded",
            "memories/m1",
            {
                "memory_id": "m1",
                "count": 42,
                "ratio": 0.5,
                "active": True,
                "disabled": False,
                "empty": None,
                "tags": ["a", "b"],
                "nested": {"kind": "value"},
            },
        )
    )
    envelopes = EventGridEnvelopeAdapter.adapt_message(message, "memory.recorded")
    assert len(envelopes) == 1
    envelope = envelopes[0]
    assert envelope.id == "evt-1"
    assert envelope.event_type == "memory.recorded"
    assert envelope.subject == "memories/m1"
    flattened = json.loads(envelope.flattened_payload_json)
    assert flattened["event_id"] == "evt-1"
    assert flattened["event_type"] == "memory.recorded"
    assert flattened["subject"] == "memories/m1"
    assert flattened["memory_id"] == "m1"
    assert flattened["count"] == 42
    assert flattened["ratio"] == 0.5
    assert flattened["active"] is True
    assert flattened["disabled"] is False
    assert flattened["empty"] is None
    assert flattened["tags"] == ["a", "b"]
    assert flattened["nested"] == {"kind": "value"}


def test_adapts_arrays_and_base64_encoded_queue_messages() -> None:
    batch = json.dumps(
        [
            _event("evt-1", "memory.recorded", "memories/1", {"memory_id": "m1"}),
            _event("evt-2", "memory.recorded", "memories/2", {"memory_id": "m2"}),
        ]
    )
    encoded = base64.b64encode(batch.encode()).decode()
    envelopes = EventGridEnvelopeAdapter.adapt_message(encoded, "memory.recorded")
    assert [item.id for item in envelopes] == ["evt-1", "evt-2"]
    assert [item.data["memory_id"] for item in envelopes] == ["m1", "m2"]


@pytest.mark.parametrize(
    "message",
    [
        "",
        "   ",
        "not-json",
        "[]",
        "{}",
        '{"id":"evt-1","eventType":"memory.recorded","subject":"s"}',
        '{"id":"evt-1","eventType":"memory.recorded","subject":"s","data":"not-object"}',
        '{"eventType":"memory.recorded","subject":"s","data":{}}',
        '{"id":"evt-1","subject":"s","data":{}}',
        '{"id":"evt-1","eventType":"unknown.type","subject":"s","data":{}}',
        '{"id":"evt-1","eventType":"memory.flagged","subject":"s","data":{}}',
    ],
)
def test_rejects_empty_malformed_unknown_or_mismatched_messages(message: str) -> None:
    with pytest.raises(InvalidOperationError):
        EventGridEnvelopeAdapter.adapt_message(message, "memory.recorded")


def test_rejects_oversized_messages_without_truncation() -> None:
    message = json.dumps(
        _event(
            "evt-1",
            "memory.recorded",
            "memories/m1",
            {"memory_id": "m1", "body": "x" * EventGridEnvelopeAdapter.MAX_MESSAGE_BYTES},
        )
    )
    with pytest.raises(InvalidOperationError, match="Storage Queue limit"):
        EventGridEnvelopeAdapter.adapt_message(message, "memory.recorded")


@pytest.mark.parametrize(
    ("consumer", "data", "expected"),
    [
        ("cadence", {"chronicle_id": "c1", "contributor_id": "u1"}, "prompt:c1:u1"),
        ("transcription", {"memory_id": "m1"}, "transcription:m1"),
        ("memory-writer", {"memory_id": "m1"}, "memory:m1"),
        ("memory-digest", {"chronicle_id": "c1"}, "digest:c1"),
        ("guardian-review", {"memory_id": "m1"}, "guardian:m1"),
        ("owner-review", {"flag_id": "f1", "memory_id": "m1"}, "flag:f1"),
        (
            "alias-requested",
            {"memory_id": "m1", "requested_alias": "Nana"},
            "alias-request:m1:Nana",
        ),
        (
            "alias-updated",
            {"contributor_id": "u1", "chronicle_id": "c1", "display_alias": "Nana"},
            "alias-update:u1:c1:Nana",
        ),
    ],
)
def test_resolves_stable_business_keys_per_consumer(
    consumer: str, data: dict, expected: str
) -> None:
    message = json.dumps(_event("evt-1", "memory.recorded", "memories/m1", data))
    envelope = EventGridEnvelopeAdapter.adapt_message(message, "memory.recorded")[0]
    assert EventGridEnvelopeAdapter.business_key(consumer, envelope) == expected


def test_business_key_falls_back_to_event_id_for_unknown_or_sparse_consumer_data() -> None:
    message = json.dumps(_event("evt-sparse", "memory.recorded", "", {}))
    envelope = EventGridEnvelopeAdapter.adapt_message(message, "memory.recorded")[0]
    assert EventGridEnvelopeAdapter.business_key("unknown", envelope) == "evt-sparse"
    assert EventGridEnvelopeAdapter.business_key("memory-writer", envelope) == "memory:"
