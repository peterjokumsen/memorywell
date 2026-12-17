"""Shared configuration and naming for the MemoryWell scripts.

Port of scripts/common.sh: loads `.env`, derives Azure resource names, and
exposes the helpers (registry_name, login_server, deployment_name, image_tag)
the bash scripts relied on. Importing this module never performs Azure
round-trips, matching the bash contract.

Configuration is exposed both as module-level constants (for backward
compatibility with existing callers/tests) and as an injectable
:class:`ScriptConfig` value object, so the derived names and the export of
derived environment variables can be tested in isolation.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:

    def load_dotenv(*a, **k):
        return False


# Resolve paths the same way common.sh did.
SCRIPTS_DIR = Path(__file__).resolve().parent
ROOT = SCRIPTS_DIR.parent

# Load .env if present (mirrors `set -o allexport; source .env`).
_env_path = ROOT / ".env"
if _env_path.is_file():
    load_dotenv(_env_path, override=False)


def _require(env: Mapping[str, str], name: str) -> str:
    value = env.get(name)
    if not value:
        return ""
    return value


@dataclass(frozen=True)
class ScriptConfig:
    """Immutable, validated view of the script environment.

    Derived Azure resource names are computed in ``__post_init__`` so they
    can never drift from ``base_name`` / ``environment``.
    """

    base_name: str = ""
    environment: str = "dev"
    location: str = ""
    subscription_id: str = ""

    rg_name: str = field(init=False)
    shared_rg_name: str = field(init=False)
    shared_acr_name: str = field(init=False)
    vault_name: str = field(init=False)
    cosmos_account_name: str = field(init=False)
    function_app_name: str = field(init=False)
    cosmos_endpoint: str = field(init=False)
    cosmos_database: str = field(init=False, default="memorywell")
    postgres_connection_string_key: str = field(init=False, default="postgres-connection-string")

    def __post_init__(self) -> None:
        object.__setattr__(self, "rg_name", f"rg-{self.base_name}-{self.environment}")
        object.__setattr__(self, "shared_rg_name", f"rg-{self.base_name}-shared")
        object.__setattr__(self, "shared_acr_name", f"acr{self.base_name}".lower().replace("-", ""))
        object.__setattr__(self, "vault_name", f"kv-{self.base_name}-{self.environment}")
        object.__setattr__(
            self, "cosmos_account_name", f"cosmos-{self.base_name}-{self.environment}"
        )
        object.__setattr__(self, "function_app_name", f"func-{self.base_name}-{self.environment}")
        object.__setattr__(
            self,
            "cosmos_endpoint",
            f"https://cosmos-{self.base_name}-{self.environment}.documents.azure.com:443/",
        )


def load_config(env: Mapping[str, str] | None = None) -> ScriptConfig:
    """Build a :class:`ScriptConfig` from an environment mapping."""
    if env is None:
        env = os.environ
    return ScriptConfig(
        base_name=_require(env, "BASE_NAME"),
        environment=env.get("ENVIRONMENT", "dev"),
        location=_require(env, "LOCATION"),
        subscription_id=_require(env, "SUBSCRIPTION_ID"),
    )


def export_derived(config: ScriptConfig) -> None:
    """Export derived names into os.environ (setdefault), mirroring common.sh."""
    pairs = {
        "BASE_NAME": config.base_name,
        "ENVIRONMENT": config.environment,
        "LOCATION": config.location,
        "SUBSCRIPTION_ID": config.subscription_id,
        "RG_NAME": config.rg_name,
        "SHARED_RG_NAME": config.shared_rg_name,
        "SHARED_ACR_NAME": config.shared_acr_name,
        "VAULT_NAME": config.vault_name,
        "COSMOS_ACCOUNT_NAME": config.cosmos_account_name,
        "COSMOS_DATABASE": config.cosmos_database,
        "COSMOS_ENDPOINT": config.cosmos_endpoint,
        "FUNCTION_APP_NAME": config.function_app_name,
        "POSTGRES_CONNECTION_STRING_KEY": config.postgres_connection_string_key,
    }
    for name, value in pairs.items():
        os.environ.setdefault(name, value)


# Default config derived from the current environment.
_DEFAULT_CONFIG = load_config()

BASE_NAME = _DEFAULT_CONFIG.base_name
ENVIRONMENT = _DEFAULT_CONFIG.environment
LOCATION = _DEFAULT_CONFIG.location
SUBSCRIPTION_ID = _DEFAULT_CONFIG.subscription_id

RG_NAME = _DEFAULT_CONFIG.rg_name
SHARED_RG_NAME = _DEFAULT_CONFIG.shared_rg_name
SHARED_ACR_NAME = _DEFAULT_CONFIG.shared_acr_name
VAULT_NAME = _DEFAULT_CONFIG.vault_name
COSMOS_ACCOUNT_NAME = _DEFAULT_CONFIG.cosmos_account_name
FUNCTION_APP_NAME = _DEFAULT_CONFIG.function_app_name
COSMOS_ENDPOINT = _DEFAULT_CONFIG.cosmos_endpoint
COSMOS_DATABASE = _DEFAULT_CONFIG.cosmos_database
POSTGRES_CONNECTION_STRING_KEY = "postgres-connection-string"

# Export derived names so Bicep parameter files (readEnvironmentVariable) and
# child processes see them, mirroring common.sh's `export`.
export_derived(_DEFAULT_CONFIG)

CACHE_DIR = Path.home() / ".cache" / "memorywell"
try:
    CACHE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
except OSError:
    pass
try:
    os.chmod(CACHE_DIR, 0o700)
except OSError:
    pass

LAST_DEPLOYMENT_FILE = CACHE_DIR / f"memorywell-{BASE_NAME}-{ENVIRONMENT}.deployment"


class DeploymentNameProvider:
    """Mint or reuse a subscription-deployment name (lazy, cached)."""

    def __init__(
        self,
        config: ScriptConfig | None = None,
        cache_file: Path | None = None,
        runner=subprocess.run,
    ) -> None:
        self._config = config if config is not None else _DEFAULT_CONFIG
        self._cache_file = cache_file if cache_file is not None else LAST_DEPLOYMENT_FILE
        self._runner = runner
        self._name = None

    def name(self, reuse: str | None = None) -> str:
        if self._name is not None:
            return self._name

        if reuse is None:
            reuse = os.environ.get("REUSE_DEPLOYMENT")
        if reuse and self._cache_file.is_file():
            name = self._cache_file.read_text().strip()
        else:
            result = self._runner(
                ["openssl", "rand", "-hex", "3"], capture_output=True, text=True, check=True
            )
            rand = (result.stdout or "").strip()
            name = f"mw-d-{rand}"
            self._cache_file.write_text(name)

        os.environ["DEPLOYMENT_NAME"] = name
        self._name = name
        return name

    def reset(self) -> None:
        self._name = None


# Module-level provider instance (backward compat for deployment_name()).
_deployment_provider = DeploymentNameProvider()


def registry_name() -> str:
    return SHARED_ACR_NAME


def login_server() -> str:
    return f"{SHARED_ACR_NAME}.azurecr.io"


def deployment_name() -> str:
    """Mint or reuse a subscription-deployment name (lazy, cached)."""
    return _deployment_provider.name()


def image_tag() -> str:
    dep = deployment_name()
    # Strip the "<base>-<env>-" prefix the bash version derived.
    prefix = f"{BASE_NAME}-{ENVIRONMENT}-"
    suffix = dep[len(prefix) :] if dep.startswith(prefix) else dep
    return f"{ENVIRONMENT}-{suffix}"


def az_account_set() -> list[str]:
    return ["az", "account", "set", "--subscription", SUBSCRIPTION_ID]
