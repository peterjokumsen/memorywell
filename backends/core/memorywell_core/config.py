"""Configuration helper matching the repository's environment/key contract."""

from __future__ import annotations

import os
from collections.abc import Mapping


class Settings:
    """Reads explicit configuration values first, then environment variables.

    Supports both literal keys (``ENTRA_EXTERNAL_ID_ISSUER``) and double-underscore
    colon keys (``CosmosDBConnection:accountEndpoint``); environment lookups
    also try the Functions double-underscore form.
    """

    def __init__(self, values: Mapping[str, str | None] | None = None) -> None:
        self._values = {
            str(key): value for key, value in (values or {}).items() if value is not None
        }

    def get(self, key: str) -> str | None:
        value = self._values.get(key)
        if value is not None and value.strip():
            return value
        for env_key in (key, key.replace(":", "__"), key.replace(":", "_")):
            env_value = os.environ.get(env_key)
            if env_value is not None and env_value.strip():
                return env_value
        return None

    def first_non_empty(self, *keys: str) -> str | None:
        for key in keys:
            value = self.get(key)
            if value is not None and value.strip():
                return value
        return None

    def get_timeout(self, key: str, default: float) -> float:
        raw = self.get(key)
        if raw is None:
            return default
        try:
            parsed = float(raw)
        except ValueError:
            return default
        return parsed if parsed > 0 else default
