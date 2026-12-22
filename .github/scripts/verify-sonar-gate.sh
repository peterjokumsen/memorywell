#!/usr/bin/env bash
# Explicitly verify the SonarCloud quality gate for the Compute Engine task
# produced by the current scanner run. Never treats missing or failed scanner
# metadata as a pass.
#
# Requires SONAR_TOKEN in the environment. Reads projectKey, serverUrl and
# ceTaskId from the SonarScanner metadata file (report-task.txt).
set -euo pipefail

metadata_file=".sonarqube/report-task.txt"
timeout_seconds=600
poll_seconds=5

usage() {
  cat <<'EOF'
Usage: verify-sonar-gate.sh [--metadata <report-task.txt>] [--timeout <seconds>] [--poll <seconds>]

Requires SONAR_TOKEN in the environment.
EOF
}

while (($# > 0)); do
  case "$1" in
    --metadata)
      metadata_file="${2:-}"
      shift 2
      ;;
    --timeout)
      timeout_seconds="${2:-}"
      shift 2
      ;;
    --poll)
      poll_seconds="${2:-}"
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

if [[ -z "${SONAR_TOKEN:-}" ]]; then
  echo "::error::SONAR_TOKEN is required to verify the SonarCloud quality gate." >&2
  exit 1
fi
if [[ ! -f "$metadata_file" ]]; then
  echo "::error::SonarScanner metadata file not found: $metadata_file" >&2
  exit 1
fi
if ! command -v curl >/dev/null 2>&1; then
  echo "::error::curl is required to verify the SonarCloud quality gate." >&2
  exit 1
fi
if ! command -v jq >/dev/null 2>&1; then
  echo "::error::jq is required to verify the SonarCloud quality gate." >&2
  exit 1
fi

project_key=""
server_url=""
ce_task_id=""

while IFS= read -r line || [[ -n "$line" ]]; do
  [[ -z "$line" ]] && continue
  key="${line%%=*}"
  value="${line#*=}"
  case "$key" in
    projectKey) project_key="$value" ;;
    serverUrl) server_url="${value%/}" ;;
    ceTaskId) ce_task_id="$value" ;;
    *) ;;
  esac
done <"$metadata_file"

if [[ -z "$project_key" || -z "$server_url" || -z "$ce_task_id" ]]; then
  echo "::error::Incomplete SonarScanner metadata in $metadata_file (need projectKey, serverUrl, ceTaskId)." >&2
  exit 1
fi

sonar_api() {
  local url="$1"
  # Feed credentials through stdin so the token never appears in curl's argv.
  printf 'user = "%s:"\n' "$SONAR_TOKEN" |
    curl --config - --silent --show-error --fail "$url"
}

task_url="${server_url}/api/ce/task?id=${ce_task_id}"
deadline=$((SECONDS + timeout_seconds))
analysis_id=""

while true; do
  task_json="$(sonar_api "$task_url")"
  task_status="$(jq -r '.task.status // empty' <<<"$task_json")"
  case "$task_status" in
    SUCCESS)
      analysis_id="$(jq -r '.task.analysisId // empty' <<<"$task_json")"
      break
      ;;
    FAILED | CANCELED)
      echo "::error::SonarCloud task ${ce_task_id} ended with status ${task_status}." >&2
      jq -r '.task.errorMessage // empty' <<<"$task_json" >&2 || true
      exit 1
      ;;
    PENDING | IN_PROGRESS)
      ;;
    "")
      echo "::error::SonarCloud task ${ce_task_id} response did not contain a status." >&2
      exit 1
      ;;
    *)
      echo "::error::Unexpected SonarCloud task status '${task_status}' for ${ce_task_id}." >&2
      exit 1
      ;;
  esac
  if ((SECONDS >= deadline)); then
    echo "::error::Timed out waiting for SonarCloud task ${ce_task_id} (timeout ${timeout_seconds}s)." >&2
    exit 1
  fi
  sleep "$poll_seconds"
done

if [[ -z "$analysis_id" || "$analysis_id" == "null" ]]; then
  echo "::error::SonarCloud task ${ce_task_id} succeeded without an analysisId." >&2
  exit 1
fi

gate_url="${server_url}/api/qualitygates/project_status?analysisId=${analysis_id}"
gate_json="$(sonar_api "$gate_url")"
gate_status="$(jq -r '.projectStatus.status // empty' <<<"$gate_json")"

if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  {
    echo "### SonarCloud quality gate"
    echo "- Project: \`${project_key}\`"
    echo "- Analysis: \`${analysis_id}\`"
    echo "- Status: **${gate_status:-unknown}**"
    jq -r '.projectStatus.conditions[]? | "- \(.metric): \(.actualValue // "?") (threshold \(.comparator // "?"): \(.errorThreshold // "?")) — \(.status // "?")"' <<<"$gate_json"
  } >>"$GITHUB_STEP_SUMMARY"
fi

if [[ "$gate_status" != "OK" ]]; then
  echo "::error::SonarCloud quality gate did not pass for analysis ${analysis_id} (status: ${gate_status:-unknown})." >&2
  jq -r '.projectStatus.conditions[]? | select(.status != "OK") | "\(.metric): actual=\(.actualValue // "?") threshold \(.comparator // "?") \(.errorThreshold // "?") status=\(.status // "?")"' <<<"$gate_json" >&2 || true
  exit 1
fi

echo "SonarCloud quality gate passed for analysis ${analysis_id} (project ${project_key})."
