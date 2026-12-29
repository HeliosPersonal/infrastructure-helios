#!/usr/bin/env bash
set -euo pipefail
umask 077

dir=$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/helios-tfplan.XXXXXX")
trap 'rm -rf -- "$dir"' EXIT

case "${1:-}" in
  plan)
    : "${TF_PLAN_RECIPIENT_CERT:?Set the plan recipient certificate repository variable}"
    rm -f tfplan.cms plan.txt
    printf '%s\n' "$TF_PLAN_RECIPIENT_CERT" > "$dir/recipient.pem"
    openssl x509 -in "$dir/recipient.pem" -noout -checkend 0 > /dev/null
    if ! terraform plan -input=false -lock-timeout=60s -no-color -out="$dir/tfplan" > "$dir/diagnostics" 2>&1; then
      echo "Terraform plan failed. Inspect the error in an authorized private session." >&2
      exit 1
    fi
    terraform show -json "$dir/tfplan" | jq -r '
      [.resource_changes[]? | select(.mode == "managed" and .change.actions != ["no-op"])] as $changes
      | ($changes | map(
          if .change.actions == ["update"] then "# \(.address) will be updated in-place"
          elif .change.actions == ["delete"] then "# \(.address) will be destroyed"
          elif (.change.actions | index("create")) and (.change.actions | index("delete"))
          then "# \(.address) must be replaced"
          else "# \(.address) (\(.change.actions | join(", ")))"
          end
        )[]),
        "Plan: \([$changes[] | select(.change.actions | index("create"))] | length) to add, \([$changes[] | select(.change.actions | index("update"))] | length) to change, \([$changes[] | select(.change.actions | index("delete"))] | length) to destroy."
    ' > "$dir/plan.txt"
    openssl cms -encrypt -binary -aes-256-gcm -outform DER \
      -in "$dir/tfplan" -out "$dir/tfplan.cms" "$dir/recipient.pem"
    mv "$dir/tfplan.cms" "$dir/plan.txt" .
    cat plan.txt
    ;;
  apply)
    : "${TF_PLAN_DECRYPTION_KEY:?Set the plan decryption key secret in the production environment}"
    printf '%s\n' "$TF_PLAN_DECRYPTION_KEY" > "$dir/key.pem"
    unset TF_PLAN_DECRYPTION_KEY
    openssl cms -decrypt -binary -inform DER -inkey "$dir/key.pem" \
      -in tfplan.cms -out "$dir/tfplan"
    rm -f "$dir/key.pem"
    terraform apply -input=false "$dir/tfplan"
    ;;
  *)
    echo "Usage: $0 plan|apply" >&2
    exit 2
    ;;
esac
