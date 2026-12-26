"""RFC 4122 UUIDv5 helper matching the cross-language namespace contract."""

from __future__ import annotations

import uuid


class Uuid5:
    @staticmethod
    def create(name: str) -> uuid.UUID:
        return uuid.uuid5(uuid.NAMESPACE_URL, name)

    @staticmethod
    def create_str(name: str) -> str:
        return str(Uuid5.create(name))
