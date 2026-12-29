#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
# shellcheck source-path=SCRIPTDIR
# shellcheck source=lib.sh
source ./lib.sh

expect_failure() {
    if "$@"; then printf 'not ok %s\n' "$1" >&2; exit 1; fi
}

node_checks_fail_without_pid_limit() {
    expect_failure pid_limit '{"kubeletconfig":{"podPidsLimit":-1}}'
    pid_limit '{"kubeletconfig":{"podPidsLimit":2048}}'
}
plan_with_destroy_is_rejected() {
    expect_failure plan_allowed <(printf 'Plan: 0 to add, 0 to change, 1 to destroy.\n')
    expect_failure plan_allowed <(printf '  # kubernetes_manifest.constant_learning will be updated in-place\n  ~ resource "x" "y" {\nPlan: 0 to add, 1 to change, 0 to destroy.\n')
    plan_allowed <(printf '  # kubernetes_manifest.olympus["40-api.json.tftpl"] will be updated in-place\n  ~ resource "x" "y" {\nPlan: 0 to add, 1 to change, 0 to destroy.\n')
}
lb_service_is_rejected() {
    expect_failure private_services '{"items":[{"spec":{"type":"LoadBalancer"}}]}'
    private_services '{"items":[{"spec":{"type":"ClusterIP"}}]}'
}
healthz_wrong_service_fails() {
    expect_failure health_body '{"status":"ok","service":"other"}'
    health_body '{"status":"ok","service":"olympus-api"}'
}
manual_job_is_not_scheduled() {
    expect_failure scheduled_job '{"metadata":{"name":"olympus-backup-manual"},"status":{"succeeded":1}}' cron-uid
    scheduled_job '{"metadata":{"name":"olympus-backup-123456","ownerReferences":[{"kind":"CronJob","name":"olympus-backup","uid":"cron-uid","controller":true}]},"status":{"succeeded":1,"startTime":"2026-12-29T02:00:00Z","completionTime":"2026-12-29T02:04:00Z"}}' cron-uid
}
equal_device_ids_fail() {
    expect_failure distinct_devices 100 100
    expect_failure distinct_devices '' 100
    distinct_devices 100 200
}
changed_checksum_fails() {
    expect_failure matching_hashes "$(printf '%064d' 1)" "$(printf '%064d' 2)"
    matching_hashes "$(printf '%064d' 1)" "$(printf '%064d' 1)"
}
status_200_is_rejected() {
    expect_failure status_in 200 302 401 403
    status_in 403 302 401 403
}
generation_change_fails() {
    expect_failure cmp -s <(printf 'generation=1\n') <(printf 'generation=2\n')
}
missing_workflow_file_fails() {
    expect_failure workflow_files /nonexistent ../../../deploy/targets/constant-learning-production.yaml
    workflow_files ../../../.github/workflows/olympus-deploy.yml ../../../deploy/targets/constant-learning-production.yaml
}
guard_success_conclusion_fails() {
    local jobs
    jobs='[{"name":"Claim the approval","conclusion":"failure","steps":[{"name":"Check the manifests","conclusion":"success"},{"name":"Read the live digest","conclusion":"success"},{"name":"Claim the approval","conclusion":"failure"}]},{"name":"Deploy the approved digest","conclusion":"skipped"}]'
    expect_failure guard_denied "{\"conclusion\":\"success\",\"jobs\":$jobs}" 'GUARD DENY reason=approval_not_found'
    expect_failure guard_denied "{\"conclusion\":\"failure\",\"jobs\":$jobs}" 'GUARD DENY reason=manifest_rejected'
    guard_denied "{\"conclusion\":\"failure\",\"jobs\":$jobs}" 'GUARD DENY reason=approval_not_found'
}
destination_pointing_at_olympus_fails() {
    expect_failure independent_destination '{"name":"telegram-olympus","independent":false,"reviewed_by_owner":true}'
    independent_destination '{"name":"telegram-olympus","independent":true,"reviewed_by_owner":true}'
}
preflight_skips_without_context() {
    local rc=0 output
    output=$(KUBECONFIG=/dev/null T12_LIVE_AUTHORIZED=1 T12_EVIDENCE_FILE="$1/evidence.md" ./t12-verify.sh preflight) || rc=$?
    [[ "$rc" == 3 && "$output" == 'SKIP live: kubectl context helios not selected' ]]
    grep -Fxq "$output" "$1/evidence.md"
}

scratch=$(mktemp -d)
trap 'rm -f -- "$scratch/evidence.md"; rmdir -- "$scratch"' EXIT
for test in node_checks_fail_without_pid_limit plan_with_destroy_is_rejected lb_service_is_rejected \
    healthz_wrong_service_fails manual_job_is_not_scheduled equal_device_ids_fail changed_checksum_fails \
    status_200_is_rejected generation_change_fails missing_workflow_file_fails guard_success_conclusion_fails \
    destination_pointing_at_olympus_fails preflight_skips_without_context; do
    "$test" "$scratch"
    printf 'ok %s\n' "$test"
done
