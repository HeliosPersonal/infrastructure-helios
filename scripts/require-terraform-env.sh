#!/usr/bin/env bash
# An unset secret is an empty string in a workflow, and Terraform would plan to remove what depends
# on it. Fails when a wired ARM_* or TF_VAR_* value is empty, or none is wired. Prints names only.
set -euo pipefail

found=0
missing=()
for name in $(compgen -e | grep -E '^(ARM|TF_VAR)_' || true); do
  found=1
  [ -n "${!name}" ] || missing+=("$name")
done
if [ "$found" = 0 ]; then
  echo "No ARM_* or TF_VAR_* value is wired into this job." >&2
  exit 1
fi
if [ "${#missing[@]}" -gt 0 ]; then
  echo "Empty: ${missing[*]}. Check the secrets of the job's environment." >&2
  exit 1
fi
