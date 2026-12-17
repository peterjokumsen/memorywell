"""Shared configuration and naming for the MemoryWell scripts.

Port of scripts/common.sh: loads `.env`, derives Azure resource names, and
exposes the helpers (registry_name, login_server, deployment_name, image_tag)
the bash scripts relied on. Importing this module never performs Azure
round-trips, matching the bash contract.
"""

from __future__ import annotations

import os
import subprocess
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


def _require(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        return ""
    return value


BASE_NAME = _require("BASE_NAME")
ENVIRONMENT = os.environ.get("ENVIRONMENT", "dev")
LOCATION = _require("LOCATION")
SUBSCRIPTION_ID = _require("SUBSCRIPTION_ID")

RG_NAME = f"rg-{BASE_NAME}-{ENVIRONMENT}"
SHARED_RG_NAME = f"rg-{BASE_NAME}-shared"
SHARED_ACR_NAME = f"acr{BASE_NAME}".lower().replace("-", "")
VAULT_NAME = f"kv-{BASE_NAME}-{ENVIRONMENT}"
COSMOS_ACCOUNT_NAME = f"cosmos-{BASE_NAME}-{ENVIRONMENT}"
FUNCTION_APP_NAME = f"func-{BASE_NAME}-{ENVIRONMENT}"
COSMOS_ENDPOINT = f"https://{COSMOS_ACCOUNT_NAME}.documents.azure.com:443/"
COSMOS_DATABASE = "memorywell"
POSTGRES_CONNECTION_STRING_KEY = "postgres-connection-string"

# Export derived names so Bicep parameter files (readEnvironmentVariable) and
# child processes see them, mirroring common.sh's `export`.
for _name, _value in {
    "BASE_NAME": BASE_NAME,
    "ENVIRONMENT": ENVIRONMENT,
    "LOCATION": LOCATION,
    "SUBSCRIPTION_ID": SUBSCRIPTION_ID,
    "RG_NAME": RG_NAME,
    "SHARED_RG_NAME": SHARED_RG_NAME,
    "SHARED_ACR_NAME": SHARED_ACR_NAME,
    "VAULT_NAME": VAULT_NAME,
    "COSMOS_ACCOUNT_NAME": COSMOS_ACCOUNT_NAME,
    "COSMOS_DATABASE": COSMOS_DATABASE,
    "COSMOS_ENDPOINT": COSMOS_ENDPOINT,
    "FUNCTION_APP_NAME": FUNCTION_APP_NAME,
    "POSTGRES_CONNECTION_STRING_KEY": POSTGRES_CONNECTION_STRING_KEY,
}.items():
    os.environ.setdefault(_name, _value)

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

# In-memory caches for lazy helpers (mirror bash globals).
_deployment_name_cache: str | None = None


def registry_name() -> str:
    return SHARED_ACR_NAME


def login_server() -> str:
    return f"{SHARED_ACR_NAME}.azurecr.io"


def deployment_name() -> str:
    """Mint or reuse a subscription-deployment name (lazy, cached)."""
    global _deployment_name_cache
    if _deployment_name_cache is not None:
        return _deployment_name_cache

    reuse = os.environ.get("REUSE_DEPLOYMENT")
    if reuse and LAST_DEPLOYMENT_FILE.is_file():
        name = LAST_DEPLOYMENT_FILE.read_text().strip()
    else:
        rand = subprocess.run(
            ["openssl", "rand", "-hex", "3"], capture_output=True, text=True, check=True
        ).stdout.strip()
        name = f"mw-d-{rand}"
        LAST_DEPLOYMENT_FILE.write_text(name)

    os.environ["DEPLOYMENT_NAME"] = name
    _deployment_name_cache = name
    return name


def image_tag() -> str:
    dep = deployment_name()
    # Strip the "<base>-<env>-" prefix the bash version derived.
    prefix = f"{BASE_NAME}-{ENVIRONMENT}-"
    suffix = dep[len(prefix) :] if dep.startswith(prefix) else dep
    return f"{ENVIRONMENT}-{suffix}"


def az_account_set() -> list[str]:
    return ["az", "account", "set", "--subscription", SUBSCRIPTION_ID]
