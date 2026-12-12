#!/usr/bin/env bash
# Publish every deployable artifact: containers, Functions, BFF, and web.
# Fail-fast: stops at the first failing step. Run after a successful
# provision (provision-all.sh / provision-env.sh).
#
#   ./scripts/publish-all.sh [--tag TAG]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# prepare environment variables
# shellcheck source=common.sh
source "${SCRIPT_DIR}/common.sh"

usage() {
  cat <<EOF
Usage: $0 [--tag TAG]

Publishes containers, the Functions app, the BFF, and the web app.

Options:
  --tag TAG   Container image tag to build/push (default: latest)
  -h, --help  Show this help
EOF
}

TAG="latest"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --tag)
      [[ $# -ge 2 ]] || { echo "--tag needs a value" >&2; usage >&2; exit 64; }
      TAG="$2"
      shift 2
      ;;
    -h | --help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      usage >&2
      exit 64
      ;;
  esac
done

init_command_log "publish-all"

run az account set --subscription "$SUBSCRIPTION_ID"

step "Publishing containers..."
run "$SCRIPT_DIR/publish-containers.sh" --tag "$TAG" --update-apps

step "Publishing Functions..."
run "$SCRIPT_DIR/publish-functions.sh"

step "Publishing BFF..."
run "$SCRIPT_DIR/publish-bff.sh"

step "Publishing web..."
run "$SCRIPT_DIR/publish-web.sh"

success "All publishes completed successfully."
