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


bootstrap_preflight_uses_verified_probes() {
    local dir=$1 output rc
    mkdir -p "$dir/bin"
    cat > "$dir/bin/kubectl" <<'STUB'
#!/usr/bin/env bash
set -eu
if [[ "$*" == 'config current-context' ]]; then printf 'helios\n'; exit 0; fi
[[ "$1 $2" == '--context helios' && "$3" == '--request-timeout=30s' ]] || exit 1
shift 3
case "$*" in
    '-n olympus get deploy olympus-api olympus-orchestrator -o json')
        printf '{"items":[{"spec":{"replicas":%s},"status":{"replicas":%s}},{"spec":{"replicas":0},"status":{"replicas":0}}]}\n' "${MOCK_REPLICAS:-0}" "${MOCK_REPLICAS:-0}" ;;
    '-n olympus get cronjob olympus-backup -o json') printf '{"spec":{"suspend":true}}\n' ;;
    '-n olympus get pod pvc-probe-backup -o json') claim=${MOCK_BACKUP_CLAIM:-olympus-backup} ;;
    '-n olympus exec pvc-probe-backup -- df -Pk /data') printf 'Filesystem 1024-blocks Used Available Capacity Mounted\n/dev/shared 1000 500 %s 50%% /data\n' "${MOCK_AVAILABLE:-500}"; exit 0 ;;
    *) printf 'unexpected kubectl invocation: %s\n' "$*" >&2; exit 1 ;;
esac
if [[ -n ${claim:-} ]]; then
    printf '{"spec":{"containers":[{"name":"probe","volumeMounts":[{"name":"data","mountPath":"/data"}]}],"volumes":[{"name":"data","persistentVolumeClaim":{"claimName":"%s"}}]}}\n' "$claim"
fi
STUB
    chmod +x "$dir/bin/kubectl"
    rc=0
    output=$(PATH="$dir/bin:$PATH" T12_STAGING_PEAK_KIB=300 T12_STAGING_RESERVE_KIB=200 T12_LIVE_AUTHORIZED=1 T12_EVIDENCE_FILE="$dir/evidence.md" ./t12-verify.sh bootstrap-preflight 2>&1) || rc=$?
    if [[ $rc != 0 ]] || ! grep -Fxq 'PASS bootstrap_staged verified' <<<"$output" || ! grep -Fxq 'PASS backup_staging_capacity verified' <<<"$output"; then
        printf 'expected bootstrap-preflight PASS, exit 0; got exit %s: %s\n' "$rc" "$output" >&2
        return 1
    fi
    rc=0
    output=$(PATH="$dir/bin:$PATH" MOCK_BACKUP_CLAIM=wrong T12_STAGING_PEAK_KIB=300 T12_STAGING_RESERVE_KIB=200 T12_LIVE_AUTHORIZED=1 T12_EVIDENCE_FILE="$dir/evidence.md" ./t12-verify.sh bootstrap-preflight 2>&1) || rc=$?
    [[ $rc != 0 ]] && grep -Fxq 'FAIL backup_staging_capacity missing or failed evidence' <<<"$output" || return 1
    rc=0
    output=$(PATH="$dir/bin:$PATH" MOCK_AVAILABLE=499 T12_STAGING_PEAK_KIB=300 T12_STAGING_RESERVE_KIB=200 T12_LIVE_AUTHORIZED=1 T12_EVIDENCE_FILE="$dir/evidence.md" ./t12-verify.sh bootstrap-preflight 2>&1) || rc=$?
    [[ $rc != 0 ]] && grep -Fxq 'FAIL backup_staging_capacity missing or failed evidence' <<<"$output" || return 1
    rc=0
    output=$(PATH="$dir/bin:$PATH" T12_STAGING_PEAK_KIB='' T12_STAGING_RESERVE_KIB=200 T12_LIVE_AUTHORIZED=1 T12_EVIDENCE_FILE="$dir/evidence.md" ./t12-verify.sh bootstrap-preflight 2>&1) || rc=$?
    [[ $rc != 0 ]] && grep -Fxq 'FAIL backup_staging_capacity missing or failed evidence' <<<"$output" || return 1
    rc=0
    output=$(PATH="$dir/bin:$PATH" MOCK_REPLICAS=1 T12_STAGING_PEAK_KIB=300 T12_STAGING_RESERVE_KIB=200 T12_LIVE_AUTHORIZED=1 T12_EVIDENCE_FILE="$dir/evidence.md" ./t12-verify.sh staging-capacity 2>&1) || rc=$?
    [[ $rc == 0 ]] && grep -Fxq 'PASS backup_staging_capacity verified' <<<"$output" || return 1
    rc=0
    output=$(PATH="$dir/bin:$PATH" MOCK_REPLICAS=1 MOCK_AVAILABLE=499 T12_STAGING_PEAK_KIB=300 T12_STAGING_RESERVE_KIB=200 T12_LIVE_AUTHORIZED=1 T12_EVIDENCE_FILE="$dir/evidence.md" ./t12-verify.sh staging-capacity 2>&1) || rc=$?
    [[ $rc != 0 ]] && grep -Fxq 'FAIL backup_staging_capacity missing or failed evidence' <<<"$output" || return 1
    rc=0
    output=$(PATH="$dir/bin:$PATH" MOCK_REPLICAS=1 T12_STAGING_PEAK_KIB=300 T12_STAGING_RESERVE_KIB=200 T12_LIVE_AUTHORIZED=1 T12_EVIDENCE_FILE="$dir/evidence.md" ./t12-verify.sh bootstrap-preflight 2>&1) || rc=$?
    [[ $rc != 0 ]] && grep -Fxq 'FAIL bootstrap_staged missing or failed evidence' <<<"$output"
}

scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
for test in node_checks_fail_without_pid_limit plan_with_destroy_is_rejected lb_service_is_rejected \
    healthz_wrong_service_fails manual_job_is_not_scheduled changed_checksum_fails \
    status_200_is_rejected generation_change_fails missing_workflow_file_fails guard_success_conclusion_fails \
    destination_pointing_at_olympus_fails preflight_skips_without_context bootstrap_preflight_uses_verified_probes; do
    "$test" "$scratch"
    printf 'ok %s\n' "$test"
done
