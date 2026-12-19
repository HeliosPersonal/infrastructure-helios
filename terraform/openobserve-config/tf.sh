#!/usr/bin/env bash
# Run terraform in this module with every secret read from Infisical.
#
#   ./tf.sh init
#   ./tf.sh plan
#   ./tf.sh apply
#
# Secrets (Infisical project infra-production, environment prod):
#   path /                    OPENOBSERVE_ROOT_USER_EMAIL, OPENOBSERVE_ROOT_USER_PASSWORD
#   path /openobserve-config  TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
#
# Nothing is written to disk and no value is printed. Needs the Infisical CLI
# (logged in with `infisical login`), kubectl on the helios context and terraform.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"

PROJECT_ID="6bd6e8d0-f0b3-4ab9-bb0c-99d96e5b2e22" # infra-production
ENVIRONMENT="prod"
PORT=5080

# The Infisical project lives on the EU cloud; the CLI defaults to the US one.
export INFISICAL_DOMAIN="${INFISICAL_DOMAIN:-https://eu.infisical.com}"

for tool in infisical kubectl terraform nc; do
  command -v "$tool" >/dev/null 2>&1 || {
    echo "tf.sh: '$tool' is required but not installed" >&2
    exit 1
  }
done

if [ "$#" -eq 0 ]; then
  echo "usage: ./tf.sh <terraform arguments>" >&2
  exit 2
fi

# OpenObserve is reachable from the cluster network only: open a port-forward
# unless one is already listening, and close it when this script ends.
forward_pid=""
if ! nc -z 127.0.0.1 "$PORT" >/dev/null 2>&1; then
  kubectl -n monitoring port-forward svc/openobserve "${PORT}:5080" --address 127.0.0.1 >/dev/null 2>&1 &
  forward_pid=$!
  trap '[ -n "$forward_pid" ] && kill "$forward_pid" 2>/dev/null || true' EXIT
  for _ in $(seq 1 20); do
    nc -z 127.0.0.1 "$PORT" >/dev/null 2>&1 && break
    sleep 1
  done
  nc -z 127.0.0.1 "$PORT" >/dev/null 2>&1 || {
    echo "tf.sh: the port-forward to svc/openobserve did not open (VPN and kubectl context helios?)" >&2
    exit 1
  }
fi

# `infisical run` takes --path twice, so both folders land in one environment.
# The inner command maps the secret names to the Terraform variables and fails,
# naming the key, when one is missing. Not `exec`: the trap above must still run
# when terraform ends.
# shellcheck disable=SC2016 # the inner script is meant to expand in the child shell
infisical run --silent --projectId "$PROJECT_ID" --env "$ENVIRONMENT" \
  --path / --path /openobserve-config -- \
  bash -c '
    : "${OPENOBSERVE_ROOT_USER_EMAIL:?missing in Infisical path /}"
    : "${OPENOBSERVE_ROOT_USER_PASSWORD:?missing in Infisical path /}"
    : "${TELEGRAM_BOT_TOKEN:?missing in Infisical path /openobserve-config}"
    : "${TELEGRAM_CHAT_ID:?missing in Infisical path /openobserve-config}"
    export TF_VAR_openobserve_username="$OPENOBSERVE_ROOT_USER_EMAIL"
    export TF_VAR_openobserve_password="$OPENOBSERVE_ROOT_USER_PASSWORD"
    export TF_VAR_telegram_bot_token="$TELEGRAM_BOT_TOKEN"
    export TF_VAR_telegram_chat_id="$TELEGRAM_CHAT_ID"
    exec terraform "$@"
  ' tf-run "$@"
