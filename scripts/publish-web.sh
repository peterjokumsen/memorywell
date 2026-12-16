#!/usr/bin/env bash
set -euo pipefail

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/common.sh"

step "Preparing..."
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT"

OUTPUTS="${1:-$ROOT/.provision-outputs.json}"
REMOTES=(
  "web-dashboard"
  "web-timeline"
  "web-capture"
  "web-chat"
  "web-review"
  "web-admin"
  "web-admin-invite-claim"
)

STORAGE_ACCOUNT="${MFE_STORAGE_ACCOUNT:-$(jq -r '.storage.storageAccountName // empty' "$OUTPUTS" 2>/dev/null || true)}"
REMOTES_BASE_URL="${REMOTES_BASE_URL:-}"

if [[ -n "$STORAGE_ACCOUNT" && -z "$REMOTES_BASE_URL" ]]; then
  az storage blob service-properties update \
    --account-name "$STORAGE_ACCOUNT" \
    --auth-mode login \
    --static-website \
    --index-document index.html >/dev/null
  WEB_ENDPOINT="$(az storage account show --name "$STORAGE_ACCOUNT" --resource-group "$RG_NAME" --query "primaryEndpoints.web" -o tsv)"
  REMOTES_BASE_URL="${WEB_ENDPOINT%/}/remotes"
fi

APPS_TO_DEPLOY="${PUBLISH_APPS:-all}"

deploy_remote() {
  local app="$1"
  if [[ -z "$STORAGE_ACCOUNT" ]]; then
    echo "Skipping remote $app upload: MFE_STORAGE_ACCOUNT / storageAccountName not set"
    return 0
  fi
  step "Building remote $app..."
  CI=true pnpm exec nx build "$app"
  step "Uploading remote $app to \$web/remotes/$app..."
  az storage blob upload-batch \
    --account-name "$STORAGE_ACCOUNT" \
    --auth-mode login \
    --destination '$web' \
    --destination-path "remotes/$app" \
    --source "$ROOT/dist/apps/$app/browser" \
    --overwrite
}

if [[ "$APPS_TO_DEPLOY" == "all" || "$APPS_TO_DEPLOY" == *"web-shell"* ]]; then
  step "Acquiring SWA token..."
  TOKEN="$(az staticwebapp secrets list --name "web-$BASE_NAME" --resource-group "$RG_NAME" --query properties.apiKey -o tsv)"

  step "Building web-shell..."
  CI=true pnpm exec nx build web-shell

  SHELL_DIST="$ROOT/dist/apps/web-shell/browser"
  if [[ -n "$REMOTES_BASE_URL" && -f "$SHELL_DIST/federation.manifest.prod.json" ]]; then
    sed "s|__REMOTES_BASE_URL__|$REMOTES_BASE_URL|g" \
      "$SHELL_DIST/federation.manifest.prod.json" >"$SHELL_DIST/federation.manifest.json"
  fi

  step "Deploying web-shell to Azure Static Web Apps..."
  npx -y @azure/static-web-apps-cli deploy "$SHELL_DIST" --deployment-token "$TOKEN" --env production

  BFF_APP_NAME="$(jq -r '.bff.functionAppName // empty' "$OUTPUTS" 2>/dev/null || true)"
  if [[ -n "$BFF_APP_NAME" ]]; then
    step "Linking BFF as bring-your-own API..."
    BFF_RESOURCE_ID="/subscriptions/$(az account show --query id -o tsv)/resourceGroups/$RG_NAME/providers/Microsoft.Web/sites/$BFF_APP_NAME"
    az staticwebapp backends link \
      --name "web-$BASE_NAME" \
      --resource-group "$RG_NAME" \
      --backend-resource-id "$BFF_RESOURCE_ID" \
      --backend-region "$(az staticwebapp show --name "web-$BASE_NAME" --resource-group "$RG_NAME" --query location -o tsv)"
  fi
fi

for remote in "${REMOTES[@]}"; do
  if [[ "$APPS_TO_DEPLOY" == "all" || "$APPS_TO_DEPLOY" == *"$remote"* ]]; then
    deploy_remote "$remote"
  fi
done

echo "Published web micro-frontends"
