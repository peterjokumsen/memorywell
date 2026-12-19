"""MemoryWell provisioning package.

``import provision`` resolves here and exposes the documented public API. The
implementation lives in focused submodules:

- :mod:`provision.state` - outputs/cache state and shared paths
- :mod:`provision.azure_helpers` - Azure CLI helpers and destructive guards
- :mod:`provision.runner` - the shared Bicep deployment flow
- :mod:`provision.steps` - one module per resource group / env sub-step
- :mod:`provision.orchestrate` - environment and full provisioning flows
- :mod:`provision.cli` - argparse wiring and the interactive menu

Private helpers stay in their owning submodule; this facade is public-only.
"""

from .azure_helpers import (
    analyze_what_if_output,
    check_prerequisites,
    confirm_destructive,
    confirm_destructive_changes,
    has_destructive_changes,
    preflight,
    preflight_checks,
    prompt_destructive_confirmation,
    require_confirmation,
    run_preflight,
    summarize_what_if_drift,
)
from .cli import build_parser, main
from .integrations import (
    publish,
    publish_bff,
    publish_containers,
    publish_functions,
    publish_web,
    validate_resources,
)
from .orchestrate import provision_all, provision_env
from .steps.containerapp import provision_containerapp
from .steps.databases import provision_databases
from .steps.eventgrid import provision_eventgrid
from .steps.foundation import provision_foundation
from .steps.functions import provision_functions
from .steps.shared import provision_shared

__all__ = [
    "analyze_what_if_output",
    "build_parser",
    "check_prerequisites",
    "confirm_destructive",
    "confirm_destructive_changes",
    "has_destructive_changes",
    "main",
    "preflight",
    "preflight_checks",
    "prompt_destructive_confirmation",
    "provision_all",
    "provision_containerapp",
    "provision_databases",
    "provision_env",
    "provision_eventgrid",
    "provision_functions",
    "provision_foundation",
    "provision_shared",
    "publish",
    "publish_bff",
    "publish_containers",
    "publish_functions",
    "publish_web",
    "require_confirmation",
    "run_preflight",
    "summarize_what_if_drift",
    "validate_resources",
]
