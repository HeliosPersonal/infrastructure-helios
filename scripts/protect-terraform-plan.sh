#!/usr/bin/env bash
# Saved plans hold secrets in cleartext, so only an encrypted copy leaves the runner.
#   plan:  TF_PLAN_RECIPIENT_CERT (repository variable, PEM certificate). Writes tfplan.cms, plan.txt
#          and the plan_sha256 step output.
#   apply: TF_PLAN_DECRYPTION_KEY (production environment secret, PEM key) and TF_PLAN_SHA256 (the plan
#          job output, so a replaced artifact is refused: anyone can encrypt to a public certificate).
# To rotate, replace the variable and the secret together. Requires OpenSSL 3 and jq.
set -euo pipefail
umask 077

# Not `${VAR:?}`: under an EXIT trap, bash 3.2 turns that failure into exit status 0.
need() { [ -n "${!1:-}" ] || { echo "$1: $2" >&2; exit 1; }; }

dir=$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/helios-tfplan.XXXXXX")
trap 'rm -rf -- "$dir"' EXIT

case "${1:-}" in
  plan)
    need TF_PLAN_RECIPIENT_CERT "Set the plan recipient certificate repository variable"
    rm -f tfplan.cms plan.txt
    printf '%s\n' "$TF_PLAN_RECIPIENT_CERT" > "$dir/recipient.pem"
    openssl x509 -in "$dir/recipient.pem" -noout -checkend 0 > /dev/null
    if ! terraform plan -input=false -lock-timeout=60s -no-color -out="$dir/tfplan" > "$dir/diagnostics" 2>&1; then
      echo "Terraform plan failed. Inspect the error in an authorized private session." >&2
      # Only the lock identity is safe to print; it is what a manual force-unlock needs.
      sed -n '/^Lock Info:/,$p' "$dir/diagnostics" | grep -E '^ +(ID|Operation|Who|Created):' >&2 || true
      exit 1
    fi
    # Addresses, actions and attribute names only. Never values.
    terraform show -json "$dir/tfplan" | jq -r '
      def names: (.change.before // {}) as $b | (.change.after // {}) as $a | (.change.after_unknown // {}) as $u
        | [(($b + $a + $u) | keys[]) as $k
           | select($b[$k] != $a[$k] or ([$u[$k] | .. | select(. == true)] | length > 0)) | $k];
      def has($x): .change.actions | index($x) != null;
      def line:
        (if .change.actions == ["update"] then "# \(.address) will be updated in-place"
         elif .change.actions == ["delete"] then "# \(.address) will be destroyed"
         elif .change.actions == ["forget"] then "# \(.address) will no longer be managed"
         elif has("create") and has("delete") then "# \(.address) must be replaced"
         else "# \(.address) (\(.change.actions | join(", ")))"
         end)
        + (if has("update") or (has("create") and has("delete")) then " [changes: \(names | join(", "))]" else "" end)
        + (if .action_reason then " [reason: \(.action_reason)]" else "" end);
      [.resource_changes[]? | select(.mode == "managed")] as $all
      | ($all | map(select(.change.actions != ["no-op"]))) as $changes
      | ($all | map(select(.change.importing))) as $imports
      | ($all | map(select(.previous_address))) as $moves
      | ($changes[] | line),
        ($moves[] | "# \(.address) has moved from \(.previous_address)"),
        ($imports[] | "# \(.address) will be imported"),
        (.resource_drift[]? | "# \(.address) changed outside Terraform (\(.change.actions | join(", ")))"),
        ((.output_changes // {}) | to_entries[] | select(.value.actions != ["no-op"])
          | "# output.\(.key) (\(.value.actions | join(", ")))"),
        "Plan: \([$changes[] | select(has("create"))] | length) to add, \([$changes[] | select(has("update"))] | length) to change, \([$changes[] | select(has("delete"))] | length) to destroy.",
        "Also: \($imports | length) to import, \($moves | length) to move, \([$changes[] | select(has("forget"))] | length) to forget."
    ' > "$dir/plan.txt"
    openssl cms -encrypt -binary -aes-256-gcm -outform DER \
      -in "$dir/tfplan" -out "$dir/tfplan.cms" "$dir/recipient.pem"
    digest=$(openssl dgst -sha256 -r "$dir/tfplan.cms" | cut -d' ' -f1)
    mv "$dir/tfplan.cms" "$dir/plan.txt" .
    cat plan.txt
    echo "Encrypted plan sha256: $digest"
    echo "plan_sha256=$digest" >> "${GITHUB_OUTPUT:-/dev/null}"
    ;;
  apply)
    need TF_PLAN_DECRYPTION_KEY "Set the plan decryption key secret in the production environment"
    need TF_PLAN_SHA256 "The plan job must supply the encrypted plan digest"
    if [ "$(openssl dgst -sha256 -r tfplan.cms | cut -d' ' -f1)" != "$TF_PLAN_SHA256" ]; then
      echo "The downloaded plan does not match the one the plan job produced." >&2
      exit 1
    fi
    printf '%s\n' "$TF_PLAN_DECRYPTION_KEY" > "$dir/key.pem"
    unset TF_PLAN_DECRYPTION_KEY
    openssl cms -decrypt -binary -inform DER -inkey "$dir/key.pem" \
      -in tfplan.cms -out "$dir/tfplan"
    rm -f "$dir/key.pem"
    terraform apply -input=false -lock-timeout=60s "$dir/tfplan"
    ;;
  *)
    echo "Usage: $0 plan|apply" >&2
    exit 2
    ;;
esac
