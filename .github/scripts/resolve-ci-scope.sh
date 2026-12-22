#!/usr/bin/env bash
# Resolve git ranges for CI affected/target checks.
#
# Emits key=value lines suitable for $GITHUB_OUTPUT. For pull requests it
# resolves both the immediate PR base merge-base (child incremental scope) and
# the cumulative origin/main merge-base (parent + child scope). If either range
# is unavailable or ambiguous, emits mode=full so callers run the complete
# platform suite instead of risking a false green.
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: resolve-ci-scope.sh --event-name <name> [--base-sha <sha>] [--head-sha <sha>] [--main-ref <ref>]

Emits:
  mode=affected|full
  reason=<reason>
  base=<cumulative merge-base for affected mode>
  head=<resolved head commit>
  incremental_base=<immediate PR base merge-base or direct base>
  cumulative_base=<main merge-base or direct base>
EOF
}

event_name=""
base_sha=""
head_sha=""
main_ref="origin/main"
resolved_head=""

while (($# > 0)); do
  case "$1" in
    --event-name)
      event_name="${2:-}"
      shift 2
      ;;
    --base-sha)
      base_sha="${2:-}"
      shift 2
      ;;
    --head-sha)
      head_sha="${2:-}"
      shift 2
      ;;
    --main-ref)
      main_ref="${2:-}"
      shift 2
      ;;
    -h | --help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ -z "$event_name" ]]; then
  echo "--event-name is required" >&2
  usage >&2
  exit 2
fi

emit() {
  local key="$1"
  local value="$2"
  printf '%s=%s\n' "$key" "$value"
}

finish_full() {
  local reason="$1"
  emit mode full
  emit reason "$reason"
  emit base ""
  emit head "${resolved_head:-$head_sha}"
  emit incremental_base ""
  emit cumulative_base ""
  exit 0
}

if [[ "$base_sha" == "0000000000000000000000000000000000000000" ]]; then
  base_sha=""
fi

if [[ -z "$head_sha" ]]; then
  head_sha="$(git rev-parse HEAD 2>/dev/null || true)"
fi
if [[ -z "$head_sha" ]] || ! resolved_head="$(git rev-parse --verify "${head_sha}^{commit}" 2>/dev/null)"; then
  finish_full "head-unavailable"
fi

if [[ "$(git rev-parse --is-shallow-repository 2>/dev/null || echo true)" == "true" ]]; then
  finish_full "shallow-history"
fi

if [[ -z "$base_sha" ]]; then
  finish_full "base-missing"
fi
if ! resolved_base="$(git rev-parse --verify "${base_sha}^{commit}" 2>/dev/null)"; then
  finish_full "base-unavailable"
fi
mapfile -t base_merges < <(git merge-base --all "$resolved_base" "$resolved_head" 2>/dev/null || true)
if [[ ${#base_merges[@]} -eq 0 ]]; then
  finish_full "base-merge-base-failed"
fi
if [[ ${#base_merges[@]} -gt 1 ]]; then
  finish_full "ambiguous-base-merge-base"
fi
merge_base="${base_merges[0]}"
if [[ "$merge_base" == "$resolved_head" ]]; then
  finish_full "head-not-ahead-of-base"
fi

if [[ "$event_name" != "pull_request" ]]; then
  if [[ "$merge_base" != "$resolved_base" ]]; then
    finish_full "base-not-ancestor"
  fi
  emit mode affected
  emit reason "direct-base"
  emit base "$merge_base"
  emit head "$resolved_head"
  emit incremental_base "$merge_base"
  emit cumulative_base "$merge_base"
  exit 0
fi

if ! resolved_main="$(git rev-parse --verify "${main_ref}^{commit}" 2>/dev/null)"; then
  finish_full "main-unavailable"
fi
mapfile -t main_merges < <(git merge-base --all "$resolved_main" "$resolved_head" 2>/dev/null || true)
if [[ ${#main_merges[@]} -eq 0 ]]; then
  finish_full "main-merge-base-failed"
fi
if [[ ${#main_merges[@]} -gt 1 ]]; then
  finish_full "ambiguous-main-merge-base"
fi
cumulative_base="${main_merges[0]}"
if [[ "$cumulative_base" == "$resolved_head" ]]; then
  finish_full "head-already-in-main"
fi
if ! git merge-base --is-ancestor "$cumulative_base" "$merge_base" 2>/dev/null; then
  finish_full "base-not-descended-from-main"
fi
if ! git merge-base --is-ancestor "$merge_base" "$resolved_head" 2>/dev/null; then
  finish_full "base-not-ancestor"
fi

emit mode affected
emit reason "pr-cumulative"
emit base "$cumulative_base"
emit head "$resolved_head"
emit incremental_base "$merge_base"
emit cumulative_base "$cumulative_base"
