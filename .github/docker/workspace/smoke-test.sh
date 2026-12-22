#!/usr/bin/env bash
set -euo pipefail

node_major="$(node -p 'process.versions.node.split(".")[0]')"
[[ "$node_major" == "24" ]] || { echo "Expected Node 24, got $(node --version)" >&2; exit 1; }
command -v pnpm >/dev/null && pnpm --version >/dev/null
python3 -c 'import subprocess; subprocess.run(["pnpm", "--version"], check=True, stdout=subprocess.DEVNULL)'
command -v corepack >/dev/null

dotnet_version="$(dotnet --version)"
[[ "$dotnet_version" == 10.* ]] || { echo "Expected .NET 10 SDK, got $dotnet_version" >&2; exit 1; }

go_version="$(go version)"
[[ "$go_version" == *"go1.27"* ]] || { echo "Expected Go 1.27, got $go_version" >&2; exit 1; }

python3.11 --version
command -v python3.11 >/dev/null

bicep --version | grep -q '0.48.1'
func --version | grep -q '4.16.1'
az version >/dev/null
gh --version >/dev/null
shellcheck --version >/dev/null
git --version >/dev/null
curl --version >/dev/null
jq --version >/dev/null

chrome_bin="$(find /ms-playwright -type f \( -name chrome -o -name chrome-headless-shell -o -name headless_shell \) -perm -111 | sort | head -n 1)"
[[ -n "$chrome_bin" ]] || { echo "Playwright Chromium binary not found under /ms-playwright" >&2; exit 1; }
"$chrome_bin" --version
if [[ "$(basename "$chrome_bin")" == "chrome" ]]; then
  "$chrome_bin" --headless=new --no-sandbox --disable-gpu --dump-dom about:blank | grep -qi '<html'
else
  "$chrome_bin" --no-sandbox --disable-gpu --dump-dom about:blank | grep -qi '<html'
fi

echo "Workspace image smoke test passed: Node $(node --version), pnpm $(pnpm --version), .NET $dotnet_version, $go_version, Python $(python3.11 --version), Bicep $(bicep --version), Functions $(func --version), Chromium $("$chrome_bin" --version)."
