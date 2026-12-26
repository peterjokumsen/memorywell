"""PostgreSQL mirror adapter and connection string normalisation."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Mapping
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

import psycopg
from psycopg.conninfo import make_conninfo

from ..config import Settings
from .memory import MemoryDocument
from .uuid5 import Uuid5

_UPSERT_SQL = """
INSERT INTO documents (
    id, "chronicleId", "contributorId", topic, "createdAt", embedding, metadata
)
VALUES (%s::uuid, %s, %s, %s, %s, %s::vector, %s::jsonb)
ON CONFLICT (id) DO UPDATE SET
    "chronicleId"   = EXCLUDED."chronicleId",
    "contributorId" = EXCLUDED."contributorId",
    topic           = EXCLUDED.topic,
    "createdAt"     = EXCLUDED."createdAt",
    embedding       = EXCLUDED.embedding,
    metadata        = EXCLUDED.metadata
"""

_SCHEMA_SQL = """
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS documents (
    id              uuid PRIMARY KEY,
    "chronicleId"   text,
    "contributorId" text,
    topic           text,
    "createdAt"     timestamptz,
    embedding       vector(1536),
    metadata        jsonb
)
"""


class PostgresConnectionString:
    """Normalize a PostgreSQL URI into libpq keyword/value form."""

    @staticmethod
    def normalize(connection_string: str) -> str:
        lowered = connection_string.lower()
        if not lowered.startswith(("postgres://", "postgresql://")):
            return connection_string
        parsed = urlsplit(connection_string)
        credentials = parsed.username or ""
        password = unquote(parsed.password) if parsed.password is not None else ""
        username = unquote(credentials)
        options: dict[str, Any] = {
            "host": parsed.hostname or "",
            "port": parsed.port if parsed.port is not None else 5432,
            "dbname": parsed.path.lstrip("/"),
            "user": username,
            "password": password,
            "sslmode": PostgresConnectionString._parse_ssl_mode(parsed.query),
        }
        return make_conninfo(**options)

    @staticmethod
    def _parse_ssl_mode(query: str) -> str:
        values = parse_qs(query, keep_blank_values=True)
        raw = values.get("sslmode", [""])[0].lower()
        allowed = {
            "disable",
            "allow",
            "prefer",
            "require",
            "verify-ca",
            "verify-full",
        }
        return raw if raw in allowed else "require"


class PostgresMemoryMirror:
    """Mirrors saved memories into the optional PostgreSQL/pgvector store."""

    def __init__(self, settings: Settings | Mapping[str, str | None] | None) -> None:
        config = settings if isinstance(settings, Settings) else Settings(settings)
        raw = config.get("POSTGRES_CONNECTION_STRING")
        self._conninfo = (
            PostgresConnectionString.normalize(raw) if raw is not None and raw.strip() else None
        )
        self._schema_gate = threading.Lock()
        self._schema_ready = False

    @property
    def is_configured(self) -> bool:
        return self._conninfo is not None

    async def upsert_async(self, memory: MemoryDocument) -> None:
        if self._conninfo is None:
            return
        await asyncio.to_thread(self._upsert_sync, memory)

    def _upsert_sync(self, memory: MemoryDocument) -> None:
        assert self._conninfo is not None
        with psycopg.connect(self._conninfo) as connection:
            self._ensure_schema(connection)
            metadata = {
                "content": memory.content,
                "text": memory.content,
                "body": memory.body,
                "memory_id": memory.id,
                "chronicle_id": memory.chronicle_id,
                "contributor_id": memory.contributor_id,
                "household_id": memory.household_id,
                "alias_at_write_time": memory.alias_at_write_time,
                "date": memory.date,
                "topic": memory.topic,
                "milestone": memory.milestone,
                "is_private": memory.is_private,
            }
            embedding = (
                "[" + ",".join(repr(float(value)) for value in memory.embedding) + "]"
                if memory.embedding and len(memory.embedding) > 0
                else None
            )
            with connection.cursor() as cursor:
                cursor.execute(
                    _UPSERT_SQL,
                    (
                        str(Uuid5.create(memory.id)),
                        memory.chronicle_id,
                        memory.contributor_id,
                        memory.topic or "",
                        memory.created_at,
                        embedding,
                        json.dumps(metadata),
                    ),
                )
            connection.commit()

    def _ensure_schema(self, connection: psycopg.Connection[Any]) -> None:
        if self._schema_ready:
            return
        with self._schema_gate:
            if self._schema_ready:
                return
            with connection.cursor() as cursor:
                cursor.execute(_SCHEMA_SQL)
            connection.commit()
            self._schema_ready = True

    def close(self) -> None:
        self._conninfo = None
