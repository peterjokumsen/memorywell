from datetime import UTC, datetime, timedelta

from memorywell_core.agents import (
    ChatMessage,
    Curator,
    EmbeddingDimensions,
    Guardian,
    GuardianScore,
    PromptContext,
    Prompter,
    Rag,
)
from memorywell_core.events import RecordingEventPublisher
from memorywell_core.persistence import MemoryDocument
from memorywell_core.persistence.memory import InMemoryMemoryStore


class StubChatCompletionClient:
    async def complete_async(self, messages: list[ChatMessage], json_object: bool) -> str:
        if json_object:
            if messages and "score" in messages[0].content.lower():
                return '{"safety":0,"sensitivity":0,"quality":1,"duplicate":0,"reasons":[]}'
            return (
                '{"topic":"family","milestone":null,"date":null,'
                '"aliasChangeRequested":false,"requestedAlias":null}'
            )
        return "How are you?"


def test_prompt_builder_includes_alias_memories_and_fallback() -> None:
    messages = Prompter.build_prompt(PromptContext("c1", "u1", "Nana", memories=("First steps",)))
    assert len(messages) == 2
    assert messages[0].role == "system"
    assert "Nana" in messages[1].content
    assert "First steps" in messages[1].content
    empty = Prompter.build_prompt(PromptContext("c1", "u1", "Nana"))
    assert "(none)" in empty[1].content


def test_follow_up_prompt_uses_new_memory() -> None:
    messages = Prompter.build_prompt(
        PromptContext(
            "c1",
            "u1",
            "Nana",
            persona="curious-learner",
            mode="followup",
            new_memory="We went to the lake.",
        )
    )
    assert "We went to the lake." in messages[1].content
    assert "digs into a detail" in messages[1].content


def test_prompt_alias_falls_back_to_string_when_alias_map_unsupported() -> None:
    assert Prompter.get_alias({"displayAlias": 42}, "c1") == "Contributor"


def test_prompt_helpers_preserve_aliases_and_cadence_rules() -> None:
    contributor = {"displayAlias": {"c1": "Nana"}}
    now = datetime(2026, 3, 15, tzinfo=UTC)
    assert Prompter.get_alias(contributor, "c1") == "Nana"
    assert Prompter.snapshot_alias("Nana") == "Nana"
    assert not Prompter.is_due("none", None, now)
    assert not Prompter.is_due("special-occasions", None, now)
    assert Prompter.is_due("weekly", None, now)
    previous_month = datetime(2026, 2, 15, tzinfo=UTC)
    assert Prompter.is_due("monthly", previous_month, now)
    assert not Prompter.is_due("monthly", now - timedelta(days=10), now)


async def test_in_memory_memory_store_upserts_and_filters_by_chronicle() -> None:
    store = InMemoryMemoryStore()
    memory = MemoryDocument(
        id="m1",
        chronicle_id="c1",
        contributor_id="u1",
        text="text",
        body="text",
    )
    await store.upsert_async(memory)
    await store.upsert_async(
        MemoryDocument(
            id="m1",
            chronicle_id="c1",
            contributor_id="u1",
            text="updated",
            body="updated",
            created_at=memory.created_at,
        )
    )
    listed = await store.list_async("c1")
    assert len(listed) == 1
    assert listed[0].text == "updated"
    assert await store.list_async("other") == []


def test_guardian_thresholds_and_alias_validation_match_parity() -> None:
    flagged = GuardianScore(safety=0.7)
    clean = GuardianScore()
    assert flagged.flagged
    assert not clean.flagged
    assert Guardian.validate_alias("Nana", set()) == (True, "ok")
    assert Guardian.validate_alias(" ", set()) == (False, "empty")
    assert Guardian.validate_alias("Nana", {"Nana"}) == (False, "not-unique")
    assert Guardian.validate_alias("x" * 41, set()) == (False, "too-long")
    assert Guardian.emit_memory_flagged("id", flagged).event_type == "memory.flagged"
    assert Guardian.apply_alias("u1", "Nana").event_type == "alias.updated"


def test_rag_helpers_keep_metadata_filter_and_vector_formatting() -> None:
    assert Rag.build_filter("c1", "u1") == {
        "chronicle_id": "c1",
        "contributor_id": "u1",
    }
    assert Rag.to_pg_vector([0.1, 0.2]) == "[0.1,0.2]"


async def test_curator_and_guardian_use_injected_completion_client() -> None:
    client = StubChatCompletionClient()
    metadata = await Curator.extract_metadata_async("a memory", client)
    score = await Guardian.score_async("a memory", client)
    assert metadata["topic"] == "family"
    assert not score.flagged
    assert EmbeddingDimensions.SIZE == 1536
    publisher = RecordingEventPublisher()
    await publisher.publish_async(Guardian.emit_memory_flagged("m1", score))
    assert len(publisher.events) == 1
