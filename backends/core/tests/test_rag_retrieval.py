import time

import pytest

from memorywell_core.agents import EmbeddingDimensions
from memorywell_core.agents.rag import Rag, RagScope
from memorywell_core.persistence import (
    CosmosVectorQuery,
    InMemoryMemoryMirror,
    InMemoryMemoryStore,
    MemoryDocument,
    MemoryRepository,
)


class QueryEmbedding:
    async def generate_embedding_async(self, text: str) -> list[float]:
        vector = [0.0] * EmbeddingDimensions.SIZE
        if "planted" in text.lower():
            vector[0] = 1.0
        elif "second" in text.lower():
            vector[1] = 1.0
        else:
            vector[2] = 1.0
        return vector


def memory(
    memory_id: str,
    chronicle_id: str,
    contributor_id: str,
    household_id: str | None,
    text: str,
    axis: int = 0,
    deleted: bool = False,
    with_embedding: bool = True,
) -> MemoryDocument:
    embedding = None
    if with_embedding:
        embedding = [0.0] * EmbeddingDimensions.SIZE
        embedding[axis] = 1.0
    return MemoryDocument(
        id=memory_id,
        household_id=household_id,
        chronicle_id=chronicle_id,
        contributor_id=contributor_id,
        text=text,
        body=text,
        embedding=embedding,
        is_deleted=deleted,
    )


async def repository_for(memories: list[MemoryDocument]) -> MemoryRepository:
    store = InMemoryMemoryStore()
    for item in memories:
        await store.upsert_async(item)
    return MemoryRepository(store, InMemoryMemoryMirror(), attempts=1, retry_delay=0)


async def test_scoped_retrieval_filters_tenant_before_ranking() -> None:
    repository = await repository_for(
        [
            memory("target", "c1", "u1", "h1", "planted memory", axis=0),
            memory(
                "other-household", "c1", "u1", "h2", "planted memory from another household", axis=0
            ),
            memory(
                "other-contributor",
                "c1",
                "u2",
                "h1",
                "planted memory from another contributor",
                axis=0,
            ),
            memory(
                "other-chronicle", "c2", "u1", "h1", "planted memory from another chronicle", axis=0
            ),
            memory("deleted", "c1", "u1", "h1", "planted deleted memory", axis=0, deleted=True),
            memory(
                "no-embedding",
                "c1",
                "u1",
                "h1",
                "planted memory without vector",
                with_embedding=False,
            ),
        ]
    )
    embedding = QueryEmbedding()
    results = await Rag.retrieve_scoped_by_text_async(
        repository, embedding, RagScope("c1", "u1", "h1"), "planted", top_k=10
    )
    assert results == ["planted memory"]
    scoped = Rag.scope_candidates(await repository.list_async("c1"), "c1", "u1", "h1")
    assert [item.id for item in scoped] == ["target"]


@pytest.mark.parametrize("count", [400, 1400])
async def test_synthetic_datasets_keep_recall_and_latency_bounded(
    count: int,
) -> None:
    memories = []
    for index in range(count):
        axis = 0 if index == count - 1 else 1 + (index % 8)
        text = "planted needle" if index == count - 1 else f"synthetic memory {index}"
        memories.append(memory(f"m{index}", "c1", "u1", "h1", text, axis=axis))
    store = InMemoryMemoryStore()
    for item in memories:
        await store.upsert_async(item)
    repository = MemoryRepository(store, InMemoryMemoryMirror(), attempts=1, retry_delay=0)
    embedding = QueryEmbedding()
    elapsed = []
    retrieved = []
    for _ in range(5):
        start = time.perf_counter()
        retrieved = await Rag.retrieve_scoped_by_text_async(
            repository, embedding, RagScope("c1", "u1", "h1"), "planted", top_k=5
        )
        elapsed.append((time.perf_counter() - start) * 1000)
    assert retrieved[0] == "planted needle"
    assert len(retrieved) == 5
    assert max(elapsed) < 2000


def test_cosmos_vector_query_filters_tenant_and_visibility_before_ranking() -> None:
    query = CosmosVectorQuery.build_query_text("c1", "u1", "h1")
    for expected in (
        "c.chronicleId = @chronicleId",
        "c.contributorId = @contributorId",
        "c.householdId = @householdId",
        "c.isDeleted = false",
        "IS_DEFINED(c.embedding)",
        "ARRAY_LENGTH(c.embedding) = 1536",
    ):
        assert expected in query
    assert query.index("WHERE") < query.index("ORDER BY VectorDistance")
    assert "c.contributorId = @contributorId" not in CosmosVectorQuery.build_query_text(
        "c1", "", None
    )
    assert "c.householdId = @householdId" not in CosmosVectorQuery.build_query_text(
        "c1", "u1", None
    )
