#!/usr/bin/env bash
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/common.sh"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
ACTION="create"
ONLY=""
DEPLOYMENT_MODE="all"
BICEP_ONLY=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --action) ACTION="${2:-}"; shift 2 ;;
    --only) ONLY="${2:-}"; shift 2 ;;
    --deployment-mode) DEPLOYMENT_MODE="${2:-}"; shift 2 ;;
    --bicep-only) BICEP_ONLY=1; shift ;;
    -h|--help)
      echo "Usage: $0 [--action create|what-if] [--bicep-only] [--deployment-mode all|container-apps|databases] [--only foundation|databases|functions|containerapp|eventgrid]"
      exit 0
      ;;
    *) error "Unknown arg $1"; exit 1 ;;
  esac
done
if [[ "$ACTION" != "create" && "$ACTION" != "what-if" ]]; then
  error "Invalid --action: $ACTION (expected create or what-if)"
  exit 1
fi
case "$DEPLOYMENT_MODE" in
  all|container-apps|databases) ;;
  *) error "Invalid --deployment-mode: $DEPLOYMENT_MODE"; exit 1 ;;
esac
if [[ "$BICEP_ONLY" == "1" && "$ACTION" == "what-if" ]]; then
  error "--bicep-only is not compatible with --action what-if"
  exit 1
fi
init_command_log "provision-env"

COMPLETED_STEPS=()
CURRENT_STEP=""
on_error() {
  local rc=$?
  error "Provisioning failed (exit $rc)."
  if [[ -n "$CURRENT_STEP" ]]; then
    error "Failed step: $CURRENT_STEP"
  fi
  if (( ${#COMPLETED_STEPS[@]} > 0 )); then
    success "Steps completed successfully before failure:"
    for s in "${COMPLETED_STEPS[@]}"; do
      success "  - $s"
    done
  else
    warn "No steps completed successfully before failure."
  fi
  exit "$rc"
}
trap on_error ERR

run az account set --subscription "$SUBSCRIPTION_ID"

CURRENT_STEP="provision-foundation"
step "provision-foundation"
run "$SCRIPT_DIR/provision-foundation.sh" "$ACTION"
COMPLETED_STEPS+=("provision-foundation")

if [[ ("$DEPLOYMENT_MODE" == "all" || "$DEPLOYMENT_MODE" == "databases") &&
  ( -z "$ONLY" || "$ONLY" == "databases" ) ]]; then
  CURRENT_STEP="provision-databases"
  step "provision-databases"
  run "$SCRIPT_DIR/provision-databases.sh" "$ACTION"
  COMPLETED_STEPS+=("provision-databases")
fi
if [[ ("$DEPLOYMENT_MODE" == "all" || "$DEPLOYMENT_MODE" == "container-apps") &&
  ( -z "$ONLY" || "$ONLY" == "functions" ) ]]; then
  CURRENT_STEP="provision-functions"
  step "provision-functions"
  run "$SCRIPT_DIR/provision-functions.sh" "$ACTION"
  if [[ "$ACTION" == "create" && "$BICEP_ONLY" == "0" ]]; then
    CURRENT_STEP="publish-functions"
    step "publish-functions"
    run "$SCRIPT_DIR/publish-functions.sh"
    step "publish-bff"
    run "$SCRIPT_DIR/publish-bff.sh"
  else
    info "Skipping Functions and BFF publication for Bicep-only/what-if run."
  fi
  COMPLETED_STEPS+=("provision-functions + publish-functions")
fi
if [[ ("$DEPLOYMENT_MODE" == "all" || "$DEPLOYMENT_MODE" == "container-apps") &&
  ( -z "$ONLY" || "$ONLY" == "eventgrid" ) ]]; then
  CURRENT_STEP="provision-eventgrid"
  step "provision-eventgrid"
  run "$SCRIPT_DIR/provision-eventgrid.sh" "$ACTION"
  COMPLETED_STEPS+=("provision-eventgrid")
fi
if [[ ("$DEPLOYMENT_MODE" == "all" || "$DEPLOYMENT_MODE" == "container-apps") &&
  ( -z "$ONLY" || "$ONLY" == "containerapp" ) ]]; then
  CURRENT_STEP="provision-containerapp"
  step "provision-containerapp"
  run "$SCRIPT_DIR/provision-containerapp.sh" "$ACTION"
  if [[ "$ACTION" == "create" && "$BICEP_ONLY" == "0" ]]; then
    CURRENT_STEP="publish-web"
    step "publish-web"
    run "$SCRIPT_DIR/publish-web.sh"
  else
    info "Skipping web publication for Bicep-only/what-if run."
  fi
  COMPLETED_STEPS+=("provision-containerapp + publish-web")
fi
CURRENT_STEP=""
success "Provisioning complete. Outputs: $ROOT/.provision-outputs.json"
