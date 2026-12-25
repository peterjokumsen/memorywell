"""RAG retrieval over stored memory embeddings."""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from operator import mul
from typing import Any

from ..persistence.memory import MemoryDocument
from .clients import EmbeddingDimensions, IEmbeddingClient
from .curator import Curator


@dataclass(frozen=True)
class RagScope:
    chronicle_id: str
    contributor_id: str
    household_id: str | None = None


def _memory_content(memory: MemoryDocument) -> str:
    return memory.body if not memory.text or not memory.text.strip() else memory.text


def _scope_candidates(
    memories: Iterable[MemoryDocument],
    chronicle_id: str,
    contributor_id: str,
    household_id: str | None,
) -> list[MemoryDocument]:
    candidates = []
    for memory in memories:
        if memory.chronicle_id != chronicle_id or memory.is_deleted:
            continue
        if household_id and household_id.strip() and memory.household_id != household_id:
            continue
        if contributor_id and contributor_id.strip() and memory.contributor_id != contributor_id:
            continue
        if not memory.embedding or len(memory.embedding) != EmbeddingDimensions.SIZE:
            continue
        candidates.append(memory)
    return candidates


class Rag:
    @staticmethod
    def build_filter(chronicle_id: str, contributor_id: str) -> dict[str, str]:
        return {"chronicle_id": chronicle_id, "contributor_id": contributor_id}

    @staticmethod
    def to_pg_vector(embedding: Iterable[float]) -> str:
        values = ",".join(repr(float(value)) for value in embedding)
        return f"[{values}]"

    @staticmethod
    def scope_candidates(
        memories: Iterable[MemoryDocument],
        chronicle_id: str,
        contributor_id: str,
        household_id: str | None,
    ) -> list[MemoryDocument]:
        return _scope_candidates(memories, chronicle_id, contributor_id, household_id)

    @staticmethod
    async def retrieve_async(
        connection: Any,
        chronicle_id: str,
        contributor_id: str,
        embedding: Sequence[float],
        top_k: int = 5,
    ) -> list[str]:
        query = (
            "SELECT COALESCE(metadata->>'content', metadata->>'text', '') AS content "
            "FROM documents WHERE metadata->>'chronicle_id' = %s "
            "AND metadata->>'contributor_id' = %s "
            "AND embedding IS NOT NULL "
            "ORDER BY embedding <=> %s::vector LIMIT %s"
        )
        with connection.cursor() as cursor:
            cursor.execute(
                query,
                (
                    chronicle_id,
                    contributor_id,
                    Rag.to_pg_vector(embedding),
                    top_k,
                ),
            )
            return [str(row[0]) for row in cursor.fetchall()]

    @staticmethod
    async def retrieve_by_text_async(
        connection: Any,
        embedding_client: IEmbeddingClient,
        chronicle_id: str,
        contributor_id: str,
        text: str,
        top_k: int = 5,
    ) -> list[str]:
        embedding = await Curator.generate_embedding_async(text, embedding_client)
        return await Rag.retrieve_async(connection, chronicle_id, contributor_id, embedding, top_k)

    @staticmethod
    async def retrieve_scoped_by_text_async(
        repository: Any,
        embedding_client: IEmbeddingClient,
        scope: RagScope,
        text: str,
        top_k: int = 5,
    ) -> list[str]:
        memories = await repository.list_async(scope.chronicle_id)
        candidates = _scope_candidates(
            memories,
            scope.chronicle_id,
            scope.contributor_id,
            scope.household_id,
        )
        if not candidates:
            return []
        query_embedding = await Curator.generate_embedding_async(text, embedding_client)
        scored = [
            (
                _memory_content(memory),
                Rag.cosine_similarity(query_embedding, memory.embedding or []),
            )
            for memory in candidates
        ]
        scored.sort(key=lambda item: item[1], reverse=True)
        return [content for content, _score in scored[:top_k]]

    @staticmethod
    def cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float:
        if len(left) == 0 or len(left) != len(right):
            return 0.0
        dot = sum(map(mul, left, right))
        left_norm = sum(map(mul, left, left))
        right_norm = sum(map(mul, right, right))
        if left_norm == 0 or right_norm == 0:
            return 0.0
        return dot / (math.sqrt(left_norm) * math.sqrt(right_norm))


class RagMemoryRetriever:
    def __init__(self, repository: Any, embedding_client: IEmbeddingClient) -> None:
        self._repository = repository
        self._embedding_client = embedding_client

    async def retrieve_async(
        self,
        chronicle_id: str,
        contributor_id: str,
        query: str,
        top_k: int = 5,
        household_id: str | None = None,
    ) -> list[str]:
        return await Rag.retrieve_scoped_by_text_async(
            self._repository,
            self._embedding_client,
            RagScope(chronicle_id, contributor_id, household_id),
            query,
            top_k,
        )
