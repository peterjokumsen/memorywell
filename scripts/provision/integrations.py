"""Optional publish/validate integration resolution.

Lives below ``steps`` so step modules (and orchestration) can resolve the
helpers without importing upward into ``orchestrate``.
"""

from __future__ import annotations

# Optional publish module (reused for inline publication during provisioning).
try:
    import publish as _publish_module
except Exception:  # pragma: no cover - import guard
    _publish_module = None

publish = _publish_module

_ORIGINAL_PUBLISH_FNS = {}
if _publish_module is not None:
    for _name in ("publish_containers", "publish_functions", "publish_bff", "publish_web"):
        _ORIGINAL_PUBLISH_FNS[_name] = getattr(_publish_module, _name, None)

# Module-level aliases so callers/tests can patch either integrations.<fn> or
# integrations.publish.<fn>.
publish_containers = getattr(_publish_module, "publish_containers", None)
publish_functions = getattr(_publish_module, "publish_functions", None)
publish_bff = getattr(_publish_module, "publish_bff", None)
publish_web = getattr(_publish_module, "publish_web", None)

# Optional validate module (reused for post-deploy smoke validation).
try:
    import validate as _validate_module
except Exception:  # pragma: no cover - import guard
    _validate_module = None

validate_resources = getattr(_validate_module, "validate_resources", None)


def _validate_fn():
    local = globals().get("validate_resources")
    mod = globals().get("_validate_module")
    mod_fn = getattr(mod, "validate_resources", None) if mod is not None else None
    if local is not None and (mod_fn is None or local is not mod_fn):
        return local
    return local if local is not None else mod_fn


def _publish_fn(name: str):
    """Resolve a publish helper, honouring monkeypatches on either module."""
    local = globals().get(name)
    mod = globals().get("publish")
    mod_fn = getattr(mod, name, None) if mod is not None else None
    orig = _ORIGINAL_PUBLISH_FNS.get(name)
    if local is not None and local is not orig:
        return local
    if mod_fn is not None and mod_fn is not orig:
        return mod_fn
    return local if local is not None else mod_fn
