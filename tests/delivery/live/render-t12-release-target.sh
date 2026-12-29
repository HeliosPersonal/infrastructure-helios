#!/usr/bin/env bash
# Emit the Olympus admin reader's NewReleaseTarget JSON from the Helios target.
set -euo pipefail
if [[ $# != 2 || ! "$1" =~ ^HeliosPersonal/constant-learning/\.github/workflows/[A-Za-z0-9._-]+\.ya?ml@refs/heads/main$ ||
      ! "$2" =~ ^sha256:[0-9a-f]{64}$ ]]; then
    printf 'usage: %s REVIEWED_CANDIDATE_WORKFLOW_REF CURRENT_IMAGE_DIGEST\n' "$0" >&2
    exit 2
fi
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
jq -e --arg source "$1" --arg digest "$2" '
  select(.target == "constant-learning-production" and .source_repository == "HeliosPersonal/constant-learning") |
  {target_id: .target, namespace, deployment, image_repo: .image_repository, public_host,
   source_repository, source_workflow: $source, deploy_repository: "HeliosPersonal/infrastructure-helios",
   deploy_workflow: ".github/workflows/olympus-deploy.yml",
   base_digest: $digest}' "$here/../../../deploy/targets/constant-learning-production.yaml"
