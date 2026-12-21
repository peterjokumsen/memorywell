#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 2 || $# -gt 3 ]]; then
  echo "Usage: $0 <base-sha> <head-sha> [--dry-run]" >&2
  exit 2
fi

BASE_SHA=$1
HEAD_SHA=$2
DRY_RUN=false
if [[ "${3:-}" == "--dry-run" ]]; then
  DRY_RUN=true
elif [[ $# -eq 3 ]]; then
  echo "Usage: $0 <base-sha> <head-sha> [--dry-run]" >&2
  exit 2
fi

TEMP_DIR=${RUNNER_TEMP:-/tmp/opencode}
mkdir -p "$TEMP_DIR"
TEMP_FILES=()
cleanup() {
  if ((${#TEMP_FILES[@]})); then
    rm -f -- "${TEMP_FILES[@]}"
  fi
}
trap cleanup EXIT

PROJECT_GRAPH=$(pnpm exec nx graph --print)
PROJECTS=$(node -e '
  const graph = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
  for (const [name, node] of Object.entries(graph.graph.nodes)) {
    if (!name.includes("Tests")) console.log(`${name}\t${node.data.root}`);
  }
' <<<"$PROJECT_GRAPH")

PUBLISHED=0
while IFS=$'\t' read -r project root; do
  [[ -n "$project" ]] || continue

  manifest="$root/package.json"
  [[ -f "$manifest" ]] || continue

  old_version=$(git show "$BASE_SHA:$manifest" 2>/dev/null | node -e '
    let json = "";
    process.stdin.on("data", (chunk) => json += chunk);
    process.stdin.on("end", () => {
      try {
        process.stdout.write(JSON.parse(json).version ?? "");
      } catch {
        process.stdout.write("");
      }
    });
  ' || true)
  new_version=$(git show "$HEAD_SHA:$manifest" | node -e '
    let json = "";
    process.stdin.on("data", (chunk) => json += chunk);
    process.stdin.on("end", () => process.stdout.write(JSON.parse(json).version ?? ""));
  ')

  [[ -n "$new_version" && "$old_version" != "$new_version" ]] || continue

  tag="$project@$new_version"
  changelog="$root/CHANGELOG.md"
  notes_file="$(mktemp "$TEMP_DIR/release-notes.XXXXXX")"
  changelog_file="$(mktemp "$TEMP_DIR/release-changelog.XXXXXX")"
  TEMP_FILES+=("$notes_file" "$changelog_file")
  git show "$HEAD_SHA:$changelog" >"$changelog_file"
  node - "$changelog_file" "$new_version" "$notes_file" <<'NODE'
const fs = require('node:fs');
const [changelogPath, version, notesPath] = process.argv.slice(2);
const lines = fs.readFileSync(changelogPath, 'utf8').trimEnd().split(/\r?\n/);
const start = lines.findIndex(
  (line) => line === `## ${version}` || line.startsWith(`## ${version} (`)
);
if (start < 0) throw new Error(`No changelog entry found for ${version}`);
let end = start + 1;
while (end < lines.length && !lines[end].startsWith('## ')) end += 1;
fs.writeFileSync(notesPath, `${lines.slice(start, end).join('\n').trim()}\n`);
NODE

  local_tag_exists=false
  if git show-ref --verify --quiet "refs/tags/$tag"; then
    tag_commit=$(git rev-parse "$tag^{commit}")
    if [[ "$tag_commit" != "$HEAD_SHA" ]]; then
      echo "Local tag $tag already points to $tag_commit, not $HEAD_SHA." >&2
      exit 1
    fi
    local_tag_exists=true
  fi

  if [[ "$DRY_RUN" == true ]]; then
    if [[ "$local_tag_exists" == true ]]; then
      echo "Tag already points at $HEAD_SHA; would ensure GitHub Release: $tag"
    else
      echo "Would create tag and GitHub Release: $tag at $HEAD_SHA"
    fi
    PUBLISHED=$((PUBLISHED + 1))
    continue
  fi

  remote_tag_ref=$(git ls-remote --refs origin "refs/tags/$tag" | awk 'NR == 1 { print $1 }')
  if [[ -n "$remote_tag_ref" ]]; then
    git fetch --no-tags origin "refs/tags/$tag:refs/release-check/$tag"
    tag_commit=$(git rev-parse "refs/release-check/$tag^{commit}")
    if [[ "$tag_commit" != "$HEAD_SHA" ]]; then
      echo "Tag $tag already points to $tag_commit, not $HEAD_SHA." >&2
      exit 1
    fi
  else
    if [[ "$local_tag_exists" != true ]]; then
      git tag "$tag" "$HEAD_SHA"
    fi
    git push origin "refs/tags/$tag"
  fi

  if gh release view "$tag" >/dev/null 2>&1; then
    echo "GitHub Release already exists: $tag"
  else
    gh release create "$tag" \
      --title "$tag" \
      --notes-file "$notes_file" \
      --target "$HEAD_SHA"
  fi

  PUBLISHED=$((PUBLISHED + 1))
done <<<"$PROJECTS"

if ((PUBLISHED == 0)); then
  echo "No project versions changed between $BASE_SHA and $HEAD_SHA."
fi
