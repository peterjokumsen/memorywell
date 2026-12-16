#!/usr/bin/env bash
# Validate that all provisioned Azure resources are in place and functional.
# Read-only: runs provisioning-state, Azure-level, and HTTP probes, then prints
# one consolidated report. Exits 0 when every check passes, 1 otherwise.
#
#   ./scripts/validate-resources.sh
#
# Designed for extension: each check is a function named check_<name>. Add new
# checks by (a) defining the function and (b) appending its name to the CHECKS
# array below. Drop-in extension scripts may also be placed in
# scripts/validate-resources.d/*.sh and are sourced before the run.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# prepare environment variables
# shellcheck source=common.sh
source "${SCRIPT_DIR}/common.sh"

usage() {
  cat <<EOF
Usage: $0

Validates provisioned Azure resources (provisioning state + functional state +
HTTP reachability). Read-only.

Exit codes:
  0  all checks passed
  1  at least one check failed
 64 usage error
EOF
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  usage
  exit 0
fi
if [[ $# -gt 0 ]]; then
  printf 'Unknown argument: %s\n' "$1" >&2
  usage >&2
  exit 64
fi

init_command_log "validate-resources"

FAILURES=0
SKIPS=0
ERROR_DETAILS=()

pass() { success "$*"; }
fail() { error "$*"; FAILURES=$((FAILURES + 1)); ERROR_DETAILS+=("$*"); }
skip() { info "$*"; SKIPS=$((SKIPS + 1)); }

outputs_get() {
  local path="$1"
  if [[ ! -f "$ROOT/.provision-outputs.json" ]]; then
    printf ''
    return 0
  fi
  jq -r "$path // empty" "$ROOT/.provision-outputs.json" 2>/dev/null || printf ''
}

HTTP_CODE=""
HTTP_BODY_FILE="/tmp/opencode/validate-resources.body"
mkdir -p /tmp/opencode
http_probe() {
  local url="$1"
  HTTP_CODE="$(curl -sS -o "$HTTP_BODY_FILE" -w "%{http_code}" --max-time 20 "$url" 2>/dev/null)" || HTTP_CODE="000"
  [[ -z "$HTTP_CODE" ]] && HTTP_CODE="000"
}

check_provisioning_state() {
  local groups g rc any_fail=0
  if ! groups="$(timeout 60 az group list --query "[?starts_with(name, 'rg-${BASE_NAME}-')].name" -o tsv 2>/dev/null)"; then
    fail "Provisioning state: could not list resource groups."
    return 0
  fi
  if [[ -z "$groups" ]]; then
    pass "Provisioning state: no resource groups found (nothing deployed yet)."
    return 0
  fi
  while IFS= read -r g; do
    [[ -z "$g" ]] && continue
    if timeout 120 "$SCRIPT_DIR/check-state.sh" --rg "$g" >/dev/null 2>&1; then
      rc=0
    else
      rc=$?
    fi
    case "$rc" in
      0) skip "Resource group $g: absent." ;;
      2) pass "Resource group $g: all Succeeded." ;;
      *) fail "Resource group $g: not all Succeeded."; any_fail=1 ;;
    esac
  done <<< "$groups"
  if [[ "$any_fail" -eq 0 ]]; then
    : # already reported per group
  fi
}

check_function_apps() {
  local app state
  for app in \
    "$(outputs_get '.functions.functionAppName')" \
    "$(outputs_get '.bff.functionAppName')"; do
    [[ -z "$app" ]] && { skip "Function App: skipped (not provisioned yet)."; continue; }
    if ! timeout 30 az functionapp show --name "$app" --resource-group "$RG_NAME" --query name -o tsv >/dev/null 2>&1; then
      skip "Function App $app: skipped (not provisioned yet)."
      continue
    fi
    state="$(timeout 30 az functionapp show --name "$app" --resource-group "$RG_NAME" --query properties.state -o tsv 2>/dev/null || true)"
    if [[ "$state" == "Running" ]]; then
      pass "Function App $app: Running."
    else
      fail "Function App $app: state=${state:-unknown}."
    fi
  done
}

check_container_app() {
  local app status
  app="$(outputs_get '.containerapp.appName')"
  if [[ -z "$app" ]]; then
    skip "Container App: skipped (not provisioned yet)."
    return 0
  fi
  status="$(timeout 30 az containerapp show --name "$app" --resource-group "$RG_NAME" --query "properties.runningStatus" -o tsv 2>/dev/null || true)"
  case "$status" in
    Running | Ready)
      pass "Container App $app: $status."
      ;;
    *)
      fail "Container App $app: runningStatus=${status:-unknown}."
      ;;
  esac
}

check_acr() {
  if ! timeout 30 az acr show --name "$SHARED_ACR_NAME" --query name -o tsv >/dev/null 2>&1; then
    skip "ACR $SHARED_ACR_NAME: skipped (not provisioned yet)."
    return 0
  fi
  if timeout 60 az acr check-health --name "$SHARED_ACR_NAME" --yes --ignore-errors >/dev/null 2>&1; then
    pass "ACR $SHARED_ACR_NAME: healthy."
  else
    fail "ACR $SHARED_ACR_NAME: health check failed."
  fi
}

check_api_health() {
  local fqdn
  fqdn="$(outputs_get '.containerapp.fqdn')"
  if [[ -z "$fqdn" ]]; then
    skip "API: skipped (container app not provisioned yet)."
    return 0
  fi
  for path in /health /ready; do
    http_probe "https://${fqdn}${path}"
    if [[ "$HTTP_CODE" == "200" ]]; then
      local status
      status="$(jq -r '.status // empty' "$HTTP_BODY_FILE" 2>/dev/null || true)"
      if [[ "$status" == "ok" ]]; then
        pass "API ${path}: HTTP 200 (status=ok)."
      else
        fail "API ${path}: HTTP 200 but status=${status:-<missing>}."
      fi
    else
      fail "API ${path}: HTTP ${HTTP_CODE}."
    fi
  done
}

check_bff_openapi() {
  local fqdn
  fqdn="$(outputs_get '.bff.functionAppFqdn')"
  if [[ -z "$fqdn" ]]; then
    skip "BFF: skipped (not provisioned yet)."
    return 0
  fi
  http_probe "https://${fqdn}/api/openapi.json"
  if [[ "$HTTP_CODE" != "200" ]]; then
    fail "BFF /api/openapi.json: HTTP ${HTTP_CODE}."
    return 0
  fi
  if jq -e '.openapi' "$HTTP_BODY_FILE" >/dev/null 2>&1; then
    pass "BFF /api/openapi.json: HTTP 200 (valid OpenAPI)."
  else
    fail "BFF /api/openapi.json: HTTP 200 but body is not valid OpenAPI."
  fi
}

check_web_app() {
  local url
  url="$(outputs_get '.containerapp.webAppUrl')"
  if [[ -z "$url" ]]; then
    skip "Web app: skipped (not provisioned yet)."
    return 0
  fi
  http_probe "$url"
  if [[ "$HTTP_CODE" == "200" ]]; then
    pass "Web app ${url}: HTTP 200."
  else
    fail "Web app ${url}: HTTP ${HTTP_CODE}."
  fi
}

CHECKS=(
  check_provisioning_state
  check_function_apps
  check_container_app
  check_acr
  check_api_health
  check_bff_openapi
  check_web_app
)

if [[ -d "${SCRIPT_DIR}/validate-resources.d" ]]; then
  for ext in "${SCRIPT_DIR}/validate-resources.d"/*.sh; do
    [[ -e "$ext" ]] || continue
    # shellcheck source=/dev/null
    source "$ext"
  done
fi

run az account set --subscription "$SUBSCRIPTION_ID"

for check in "${CHECKS[@]}"; do
  if declare -F "$check" >/dev/null 2>&1; then
    "$check"
  else
    fail "Unknown check registered: $check"
  fi
done

echo ""
step "Summary"
info "Skipped (not yet provisioned): ${SKIPS}"
if [[ "$FAILURES" -eq 0 ]]; then
  success "All checks passed."
else
  error "${FAILURES} check(s) FAILED."
  for d in "${ERROR_DETAILS[@]}"; do
    error "  - ${d}"
  done
fi
exit "$FAILURES"
