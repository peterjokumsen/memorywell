#!/usr/bin/env bash
set -euo pipefail

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

node_major="$(node -p 'process.versions.node.split(".")[0]')"
[[ "$node_major" == "24" ]] || { echo "Expected Node 24, got $(node --version)" >&2; exit 1; }
command -v pnpm >/dev/null && pnpm --version >/dev/null
python3 -c 'import subprocess; subprocess.run(["pnpm", "--version"], check=True, stdout=subprocess.DEVNULL)'
command -v corepack >/dev/null
node -e 'process.exit(typeof fetch === "function" ? 0 : 1)'

dotnet_version="$(dotnet --version)"
[[ "$dotnet_version" == 10.* ]] || { echo "Expected .NET 10 SDK, got $dotnet_version" >&2; exit 1; }
dotnet --list-sdks | grep -q '^10\.'

go_version="$(go version)"
[[ "$go_version" == *"go1.27"* ]] || { echo "Expected Go 1.27, got $go_version" >&2; exit 1; }
mkdir -p "$tmp/go-smoke"
printf 'package main\nfunc main() {}\n' > "$tmp/go-smoke/main.go"
(cd "$tmp/go-smoke" && go mod init smoke >/dev/null && go build -o "$tmp/go-smoke/smoke" .)
"$tmp/go-smoke/smoke"

python3.11 --version
command -v python3.11 >/dev/null
python3.11 -m venv --without-pip "$tmp/venv"
"$tmp/venv/bin/python" -c 'import sys; print(sys.version.split()[0])'

bicep --version | grep -q '0.48.1'
func --version | grep -q '4.16.1'
az version >/dev/null
gh --version >/dev/null
shellcheck --version >/dev/null
shellcheck /workspace-src/smoke-test.sh
git --version >/dev/null
curl --version >/dev/null
jq --version >/dev/null

# Representative repository script shims require bash and executable bits.
bash -n /workspace-src/smoke-test.sh
[[ "$(id -u)" -ne 0 ]] || { echo "Expected non-root runner user" >&2; exit 1; }
touch /workspace/.workspace-smoke-test
rm /workspace/.workspace-smoke-test

echo "Workspace image smoke test passed: Node $(node --version), pnpm $(pnpm --version), .NET $dotnet_version, $go_version, Python $(python3.11 --version), Bicep $(bicep --version), Functions $(func --version)."
