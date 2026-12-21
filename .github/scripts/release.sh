#!/usr/bin/env bash
set -euo pipefail

DRY_RUN=()
if [[ "${1:-}" == "--dry-run" ]]; then
  DRY_RUN=(--dry-run)
elif [[ $# -gt 0 ]]; then
  echo "Usage: $0 [--dry-run]" >&2
  exit 2
fi

PROJECTS_JSON=$(pnpm exec nx show projects --json)
mapfile -t PROJECTS < <(node -e '
  for (const project of JSON.parse(process.argv[1])) {
    if (!project.includes("Tests")) console.log(project);
  }
' "$PROJECTS_JSON")

FIRST_RELEASE_PROJECTS=()
RELEASED_PROJECTS=()
for project in "${PROJECTS[@]}"; do
  if git tag --list "${project}@*" | grep -q .; then
    RELEASED_PROJECTS+=("$project")
  else
    FIRST_RELEASE_PROJECTS+=("$project")
  fi
done

if ((${#FIRST_RELEASE_PROJECTS[@]})); then
  FIRST_RELEASE_FILTER=$(IFS=,; printf '%s' "${FIRST_RELEASE_PROJECTS[*]}")
  echo "Running first releases at 0.1.0 for: ${FIRST_RELEASE_PROJECTS[*]}"
  pnpm exec nx release 0.1.0 \
    --first-release \
    --projects="$FIRST_RELEASE_FILTER" \
    --git-push=false \
    "${DRY_RUN[@]}"
fi

if ((${#RELEASED_PROJECTS[@]})); then
  RELEASED_FILTER=$(IFS=,; printf '%s' "${RELEASED_PROJECTS[*]}")
  echo "Running conventional releases for: ${RELEASED_PROJECTS[*]}"
  pnpm exec nx release \
    --projects="$RELEASED_FILTER" \
    --git-push=false \
    "${DRY_RUN[@]}"
fi

if ((${#FIRST_RELEASE_PROJECTS[@]} == 0 && ${#RELEASED_PROJECTS[@]} == 0)); then
  echo "No releasable projects found."
fi
