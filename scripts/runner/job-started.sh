#!/usr/bin/env bash
# Job-started hook of the self-hosted runner, which is the cluster node. It fails every job that does
# not run reviewed code of a listed branch, whatever the workflow file of that ref says.
# Install: a root-owned copy outside the runner's work folder, named by ACTIONS_RUNNER_HOOK_JOB_STARTED.
# Merging a change here changes nothing on the runner. See docs/DEPLOY_BOUNDARY.md.
set -euo pipefail

refuse() {
  echo "::error::This runner refuses the job: $1" >&2
  # A failed hook alone is not enough: the runner still runs the `if: always()` steps. The hook's
  # parent is the process that runs this one job, so ending it leaves no step to run.
  parent=$(ps -o comm= -p "$PPID" || true)
  if [ "${parent##*/}" = Runner.Worker ]; then
    kill -9 "$PPID"
  fi
  exit 1
}

repository=${GITHUB_REPOSITORY:-}
ref=${GITHUB_REF:-}
event=${GITHUB_EVENT_NAME:-}

case "$repository $ref" in
  "HeliosPersonal/infrastructure-helios refs/heads/main") ;;
  "HeliosPersonal/constant-learning refs/heads/main") ;;
  "HeliosPersonal/overflow refs/heads/main") ;;
  "HeliosPersonal/overflow refs/heads/development") ;;
  *) refuse "$repository at $ref is not on the list" ;;
esac
case "$event" in
  push | workflow_dispatch) ;;
  *) refuse "event $event" ;;
esac
# The workflow file itself comes from the same ref.
case "${GITHUB_WORKFLOW_REF:-}" in
  "$repository/.github/workflows/"*"@$ref") ;;
  *) refuse "the workflow is not from $ref" ;;
esac
