#!/usr/bin/env bash
# Owner-authorized checks. Checks are invoked by name through check().
# shellcheck disable=SC2329
set -uo pipefail
umask 077
live_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source-path=SCRIPTDIR
# shellcheck source=lib.sh
source "$live_dir/lib.sh"
root=$(cd "$live_dir/../../.." && pwd)
repo=HeliosPersonal/infrastructure-helios
inputs=${T12_INPUT_DIR:-$live_dir/../evidence}
evidence=${T12_EVIDENCE_FILE:-$live_dir/../evidence/t12-$(date -u +%F).md}
failed=0

record() { printf '%s\n' "$1" | tee -a "$evidence"; }
check() {
    local label=$1
    shift
    if "$@" >/dev/null 2>&1; then
        record "PASS $label verified" || exit 1
    else
        record "FAIL $label missing or failed evidence" || exit 1
        failed=1
    fi
}

k() { kubectl --context helios --request-timeout=30s "$@"; }
oly() { k -n olympus "$@"; }
read_input() { cat -- "$inputs/$1"; }
admin_sql() {
    [[ -n ${T12_PG_ADMIN_SERVICE:-} ]] || return 1
    PGSERVICE=$T12_PG_ADMIN_SERVICE psql -X -v ON_ERROR_STOP=1 -Atq -F $'\t' "$@"
}
resource_json() { k -n "$1" get "$2" -o json; }
healthy() {
    local body
    body=$(curl -q -fsS --noproxy '*' --max-time 10 http://127.0.0.1:18080/healthz) && health_body "$body"
}

cl_snapshot() {
    local name data hash
    for name in deployment service ingress; do
        data=$(resource_json apps-production "$name/constant-learning") || return 1
        if [[ "$name" == deployment ]]; then
            jq -er '.metadata.generation, (.spec.template.spec.containers[] | select(.name == "constant-learning").image)' <<<"$data" || return 1
        fi
        hash=$(jq -Sce '.spec' <<<"$data" | shasum -a 256) || return 1
        printf '%s=%s\n' "$name" "${hash%% *}"
    done
    k -n apps-production get pods -l app=constant-learning -o json | jq -er '
      [.items[] | select(.metadata.deletionTimestamp == null) |
        .status.containerStatuses[]? | select(.name == "constant-learning" and .ready == true) | .imageID]
      | unique | if length == 1 and .[0] != "" then .[0] else error("no unique ready image") end'
}
cl_unchanged() { local now; now=$(cl_snapshot) && printf '%s\n' "$now" | cmp -s - "$inputs/$1"; }

preflight() {
    k cluster-info && k get nodes && k get ns apps-production infra-production ingress monitoring
}
local_names() {
    workflow_files "$root/.github/workflows/olympus-deploy.yml" "$root/deploy/targets/constant-learning-production.yaml" &&
        [[ -s "$root/terraform/olympus.tf" && -s "$root/terraform/postgres.tf" ]]
}
pg_capacity() {
    local spare disk
    spare=$(admin_sql -c "SELECT current_setting('max_connections')::integer - count(*) FROM pg_stat_activity") || return 1
    [[ "$spare" =~ ^[0-9]+$ ]] && (( spare >= 40 )) || return 1
    disk=$(k -n infra-production exec postgres-0 -c postgresql -- df -BG --output=avail,pcent /bitnami/postgresql) || return 1
    awk 'END { exit !(NR == 2 && $1 ~ /^[0-9]+G$/ && $2 ~ /^[0-9]+%$/ && $1+0 >= 20 && $2+0 <= 80) }' <<<"$disk"
}
db_result() { grep -Fxq -- "$1"$'\tt' <<<"$db_results"; }
db_neighbors() {
    local databases database result
    databases=$(admin_sql -d production_olympus -c "SELECT datname FROM pg_database WHERE datallowconn AND datname <> 'production_olympus' ORDER BY 1") || return 1
    [[ -n "$databases" ]] || return 1
    while IFS= read -r database; do
        [[ "$database" =~ ^[A-Za-z0-9_-]+$ ]] || return 1
        result=$(admin_sql -d "$database" -f "$live_dir/sql/olympus-verify-neighbor.sql") || return 1
        [[ "$result" == "$(printf 'db_neighbors_unreadable\t%s\tolympus_app\tt\ndb_neighbors_unreadable\t%s\tolympus_backup\tt\ndb_neighbors_unreadable\t%s\tolympus_migrator\tt' "$database" "$database" "$database")" ]] || return 1
    done <<<"$databases"
}
node_ready() { k get nodes -o json | jq -e '.items | length == 1 and any(.[0].status.conditions[]; .type == "Ready" and .status == "True")'; }
node_pid_limit() {
    local name config
    name=$(k get node -o jsonpath='{.items[0].metadata.name}') && [[ "$name" =~ ^[a-z0-9.-]+$ ]] &&
        config=$(k get --raw "/api/v1/nodes/$name/proxy/configz") && pid_limit "$config"
}
cp_objects() {
    k get namespace olympus olympus-agents && oly get deploy olympus-api olympus-orchestrator olympus-telegram &&
        oly get service olympus-api && oly get pvc olympus-artifacts olympus-backup &&
        oly get cronjob olympus-backup && oly get configmap olympus-config
}
cp_rollout() {
    oly get deploy olympus-api olympus-orchestrator -o json | jq -e '
      .items | length == 2 and all(.[]; .spec.replicas == 1 and .status.availableReplicas == 1 and
        .status.updatedReplicas == 1 and .metadata.generation == .status.observedGeneration)'
}
cp_migrations() {
    local applied
    oly get job olympus-migrate-first -o json | jq -e '.status.succeeded == 1 and any(.status.conditions[]; .type == "Complete" and .status == "True")' >/dev/null &&
        oly logs job/olympus-migrate-first | jq -Rse 'split("\n") | map(fromjson?) | any(.[]; .event == "migrated" and (.applied | type == "number") and .applied > 0)' >/dev/null &&
        applied=$(admin_sql -d production_olympus -c 'SELECT count(*) FROM olympus._sqlx_migrations WHERE success') &&
        [[ "$applied" =~ ^[1-9][0-9]*$ ]]
}
cp_project() {
    [[ $(admin_sql -d production_olympus -c "SELECT count(*) FROM olympus.project p WHERE p.slug = 'constant-learning' AND p.archived_at IS NULL AND EXISTS (SELECT 1 FROM olympus.workflow_revision w WHERE w.project_id=p.id AND w.workflow_key='default')") == 1 ]]
}
cp_pool() {
    local sessions deploys configured
    sessions=$(admin_sql -d production_olympus -c "SELECT count(*) FROM pg_stat_activity WHERE usename='olympus_app'") &&
        [[ "$sessions" =~ ^[0-9]+$ ]] && (( sessions <= 16 )) || return 1
    configured=$(oly get configmap olympus-config -o json | jq -er '.data.OLYMPUS_DB_POOL_MAX') &&
        [[ "$configured" =~ ^[1-8]$ ]] || return 1
    deploys=$(oly get deploy olympus-api olympus-orchestrator -o json) &&
        jq -e '.items | length == 2 and all(.[]; .spec.replicas == 1 and
          any(.spec.template.spec.containers[0].env[]; .name == "OLYMPUS_DB_POOL_MAX" and
            .valueFrom.configMapKeyRef == {name:"olympus-config", key:"OLYMPUS_DB_POOL_MAX"}))' <<<"$deploys"
}
cp_private_routes() {
    local json ns host hooks
    host=${T12_OLY_HOST:-olympus.devoverflow.org}
    hooks=${T12_HOOK_HOST:-olympus-hooks.devoverflow.org}
    for ns in olympus olympus-agents; do
        json=$(k -n "$ns" get svc -o json) && private_services "$json" || return 1
    done
    oly get ingress -o json | jq -e --arg web "$host" --arg hook "$hooks" '
      ([.items[].spec.rules[].host] | sort) == ([$web, $hook] | sort) and
      all(.items[]; (.spec.defaultBackend == null) and
        all(.spec.rules[].http.paths[]; .backend.service.name == "olympus-api" and
          .backend.service.port.number == 8080))'
}
agent_default_deny() {
    k -n olympus-agents get networkpolicy -o json | jq -e 'any(.items[].spec; .podSelector == {} and
      (.policyTypes | sort) == ["Egress", "Ingress"] and (.egress // []) == [] and (.ingress // []) == [])'
}

artifact_persisted() {
    local before after
    before=$(read_input artifact_before.sha256) && after=$(read_input artifact_after.sha256) &&
        matching_hashes "$before" "$after"
}
bootstrap_staged() {
    oly get deploy olympus-api olympus-orchestrator -o json | jq -e '
      .items | length == 2 and all(.[]; .spec.replicas == 0 and (.status.replicas // 0) == 0)' >/dev/null &&
        oly get cronjob olympus-backup -o json | jq -e '.spec.suspend == true'
}
bootstrap_copy() {
    local marker set_id log local_manifest azure_manifest
    oly get job olympus-backup-bootstrap -o json | jq -e '.status.succeeded == 1 and any(.status.conditions[]; .type == "Complete" and .status == "True")' >/dev/null || return 1
    marker=$(oly exec pvc-probe-backup -- cat /data/LATEST.json) &&
        set_id=$(jq -er 'select(.schema_version_max == 0 and .encryption == "age" and
          (.verified_at | fromdateiso8601) >= (.created_at | fromdateiso8601)) |
          .set_id | select(test("^[0-9]{8}T[0-9]{6}Z$"))' <<<"$marker") &&
        log=$(oly logs job/olympus-backup-bootstrap) && grep -Eq "^backup: verified Azure set $set_id in slot-[012]$" <<<"$log" &&
        local_manifest=$(jq -Sc . <<<"$marker") &&
        azure_manifest=$(jq -Sc . "$inputs/bootstrap-azure/manifest.json") &&
        [[ "$local_manifest" == "$azure_manifest" ]] && verified_set_files "$inputs/bootstrap-azure"
}
backup_staging_capacity() {
    local free peak reserve
    # df available already excludes all retained sets and other existing filesystem use.
    peak=${T12_STAGING_PEAK_KIB:-}
    reserve=${T12_STAGING_RESERVE_KIB:-}
    [[ "$peak" =~ ^[1-9][0-9]{0,11}$ && "$reserve" =~ ^[1-9][0-9]{0,11}$ ]] || return 1
    oly get pod pvc-probe-backup -o json | jq -e '
      .spec as $spec | ($spec.containers | length) == 1 and
      $spec.containers[0].name == "probe" and
      any($spec.containers[0].volumeMounts[]; .mountPath == "/data" and
        .subPath == null and .subPathExpr == null and
        (.name as $volume | any($spec.volumes[]; .name == $volume and
          .persistentVolumeClaim.claimName == "olympus-backup")))' >/dev/null || return 1
    free=$(oly exec pvc-probe-backup -- df -Pk /data) || return 1
    awk -v peak="$peak" -v reserve="$reserve" '
      NR == 2 && NF == 6 && $4 ~ /^[0-9]+$/ { available = $4; valid = 1 }
      END { exit !(NR == 2 && valid && available >= peak + reserve) }' <<<"$free"
}
bootstrap_preflight() {
    check bootstrap_staged bootstrap_staged
    check backup_staging_capacity backup_staging_capacity
}
backup_job() {
    local name cron job uid
    name=${T12_BACKUP_JOB:-}
    [[ "$name" =~ ^olympus-backup-[0-9]+$ ]] || return 1
    cron=$(oly get cronjob olympus-backup -o json) &&
        uid=$(jq -er 'select(.spec.schedule == "0 2 * * *" and .spec.timeZone == "Etc/UTC") | .metadata.uid' <<<"$cron") &&
        job=$(oly get job "$name" -o json) && scheduled_job "$job" "$uid"
}
backup_set() {
    local marker set_id log probe_at
    backup_job || return 1
    marker=$(oly exec pvc-probe-backup -- cat /data/LATEST.json) &&
        probe_at=$(read_input artifact_probe_epoch) && [[ "$probe_at" =~ ^[1-9][0-9]{0,9}$ ]] &&
        set_id=$(jq -er --argjson probe "$probe_at" '
          select(.schema_version_max > 0 and (.verified_at | fromdateiso8601) >= (.created_at | fromdateiso8601) and
            (.created_at | fromdateiso8601) > $probe and .encryption == "age" and
            (.db_dump.sha256 | test("^[0-9a-f]{64}$")) and
            (.artifacts.sha256 | test("^[0-9a-f]{64}$"))) | .set_id | select(test("^[0-9]{8}T[0-9]{6}Z$"))' <<<"$marker") || return 1
    log=$(oly logs "job/$T12_BACKUP_JOB") && grep -Eq "^backup: verified Azure set $set_id in slot-[012]$" <<<"$log" &&
        oly exec pvc-probe-backup -- test -s "/data/sets/$set_id/db.dump.age" &&
        oly exec pvc-probe-backup -- test -s "/data/sets/$set_id/artifacts.tar.age" &&
        oly exec pvc-probe-backup -- test -s "/data/sets/$set_id/manifest.json"
}
restore_elapsed() {
    local start end
    start=$(read_input T0) && end=$(read_input T1) && elapsed_within "$start" "$end" "$1"
}
identical_evidence() { [[ -f "$inputs/$1" && -f "$inputs/$2" ]] && cmp -s "$inputs/$1" "$inputs/$2"; }
restore_counts() { [[ -s "$inputs/counts_before.tsv" ]] && identical_evidence counts_before.tsv counts_restored.tsv; }
restore_artifacts() { identical_evidence artifacts_before.sha256 artifacts_restored.sha256 && artifact_persisted; }

request_status() { curl -q --noproxy '*' -sS --max-time 15 -o /dev/null -w '%{http_code}' "$@"; }
access_status() {
    local host=$1 route=$2 result
    shift 2
    result=$(request_status "https://$host$route") && status_in "$result" "$@"
}
origin_denied() {
    local result
    result=$(request_status -k --resolve "$portal:443:10.12.15.60" "https://$portal/api/v1/auth/session") &&
        status_in "$result" 401 403 404
}
machine_denied() {
    local host result
    for host in "$portal" "$hooks"; do
        result=$(request_status -X POST "https://$host/api/v1/machine/ci-results") &&
            status_in "$result" 302 401 403 404 || return 1
    done
}
unsigned_denied() {
    local result
    result=$(request_status -X POST --data '{}' "https://$hooks/api/v1/webhooks/github") && status_in "$result" 401 403
}
workflow_installed() {
    local result
    local_names && result=$(gh api "repos/$repo/actions/workflows/olympus-deploy.yml") &&
        jq -e '.state == "active" and .path == ".github/workflows/olympus-deploy.yml"' <<<"$result"
}
workflow_denial() {
    local run outside_guard guard_id log
    [[ ${T12_GUARD_RUN_ID:-} =~ ^[0-9]+$ ]] || return 1
    run=$(gh run view "$T12_GUARD_RUN_ID" -R "$repo" --json event,workflowName,displayTitle,conclusion,jobs) || return 1
    guard_id=$(jq -er 'select(.event == "workflow_dispatch" and .workflowName == "Olympus deploy" and
      .displayTitle == "olympus-deploy constant-learning-production 00000000-0000-0000-0000-000000000000") |
      .jobs[] | select(.name == "Claim the approval") | .databaseId' <<<"$run") || return 1
    [[ "$guard_id" =~ ^[0-9]+$ ]] || return 1
    log=$(gh run view -R "$repo" --job "$guard_id" --log-failed) || return 1
    outside_guard=$(jq -r '.jobs[] | select(.name != "Claim the approval") | .conclusion' <<<"$run") || return 1
    [[ "$outside_guard" == skipped ]] && guard_denied "$run" "$log"
}

ruleset_result() {
    jq -e --arg key "$1" '(.test_repository | type == "string" and length > 0) and
      .owner_approved == true and (.evidence_url | startswith("https://github.com/")) and
      .outcomes[$key] == true' "$inputs/ruleset-sandbox.json"
}
installation_scope() {
    jq -e '.reviewed_by_owner == true and (.installation_ids | length > 0 and all(.[]; type == "number" and . > 0)) and
      (.repositories | sort) == ["HeliosPersonal/infrastructure-helios", "HeliosPersonal/olympus"]' "$inputs/app-installation.json"
}
alert_rule() {
    jq -e '.reviewed_by_owner == true and (.module_revision | test("^[a-f0-9]{40}$")) and
      (.enabled_rules | index("OlympusOrchestratorDown") != null and index("OlympusBackupNotSucceeding") != null)' "$inputs/alerts.json"
}
alert_phone() {
    local stop alert phone restored
    stop=$(read_input T_stop) && alert=$(read_input T_alert) && phone=$(read_input T_phone) && restored=$(read_input T_restored) &&
        elapsed_within "$stop" "$alert" 600 && elapsed_within "$alert" "$phone" 120 &&
        elapsed_within "$stop" "$phone" 720 && elapsed_within "$phone" "$restored" 900 &&
        elapsed_within "$stop" "$restored" 900
}

phase() {
    local db_results portal hooks
    case "$1" in
        preflight) check preflight preflight; check names_confirmed local_names ;;
        capacity) check pg_capacity pg_capacity ;;
        db)
            db_results=$(admin_sql -d production_olympus -f "$live_dir/sql/olympus-verify.sql" 2>/dev/null) || db_results=
            check db_roles db_result db_roles
            check db_schema_owner db_result db_schema_owner
            check db_no_memberships db_result db_no_memberships
            check db_app_ddl_denied grep -Fxq $'db_app_ddl_denied\tt' "$inputs/db-app.tsv"
            check db_neighbors_unreadable db_neighbors ;;
        node) check node_ready node_ready; check node_pid_limit node_pid_limit ;;
        plan) check terraform_plan plan_allowed "$inputs/plan.txt" ;;
        control-plane)
            check cp_objects cp_objects; check cp_rollout cp_rollout; check cp_healthz healthy
            check cp_migrations cp_migrations; check cp_project_registered cp_project
            check cp_pool_budget cp_pool; check cp_private_routes cp_private_routes ;;
        staging-capacity) check backup_staging_capacity backup_staging_capacity ;;
        bootstrap-preflight) bootstrap_preflight ;;
        bootstrap-copy)
            bootstrap_preflight; check bootstrap_off_node_copy bootstrap_copy ;;
        bootstrap)
            bootstrap_preflight; check bootstrap_off_node_copy bootstrap_copy
            check cp_migrations cp_migrations ;;
        isolation) check agents_ns_default_deny agent_default_deny ;;
        artifacts) check artifact_persists_across_restart artifact_persisted ;;
        backup) check backup_staging_capacity backup_staging_capacity; check backup_scheduled_job backup_job; check backup_set_written backup_set ;;
        restore)
            check restore_within_rto restore_elapsed 14400; check restore_target_60m restore_elapsed 3600
            check restore_counts_equal restore_counts; check restore_artifacts_equal restore_artifacts ;;
        access)
            portal=${T12_OLY_HOST:-olympus.devoverflow.org}; hooks=${T12_HOOK_HOST:-olympus-hooks.devoverflow.org}
            [[ "$portal" =~ ^olympus\.[a-z0-9.-]+$ && "$hooks" == "olympus-hooks.${portal#olympus.}" ]] || return 1
            check access_unauth_denied access_status "$portal" /api/v1/auth/session 302 401 403
            check origin_direct_denied origin_denied
            check machine_routes_denied_public machine_denied
            check webhook_unsigned_rejected unsigned_denied
            check webhook_host_only_webhook access_status "$hooks" /api/v1/auth/session 404 ;;
        workflow)
            check workflow_installed workflow_installed; check workflow_rejects_missing_approval workflow_denial
            check cl_unchanged_after_probe cl_unchanged cl_before_workflow ;;
        ruleset)
            check ruleset_allows_verified_pr ruleset_result passing_up_to_date_pr_merged
            check ruleset_blocks_direct_push ruleset_result direct_push_denied
            check ruleset_blocks_failed_check ruleset_result failed_required_check_denied
            check ruleset_blocks_non_olympus ruleset_result app_non_olympus_update_denied
            check ruleset_allows_olympus_prefix ruleset_result app_olympus_update_allowed
            check app_installed_two_repos installation_scope ;;
        alerts)
            check alert_rules_deployed alert_rule
            check alert_destination_independent independent_destination "$(read_input alert-destination.json 2>/dev/null)"
            check alert_deadman_reaches_owner alert_phone ;;
        cl) check cl_unchanged cl_unchanged cl_baseline ;;
        cl-snapshot) cl_snapshot || return 1 ;;
        all)
            local step
            for step in preflight capacity db node control-plane access workflow ruleset cl; do phase "$step" || failed=1; done ;;
    esac
}

case "${1:-}" in
    plan|artifacts|restore|ruleset|alerts) ;;
    preflight|capacity|db|node|control-plane|staging-capacity|bootstrap-preflight|bootstrap-copy|bootstrap|isolation|backup|access|workflow|cl|cl-snapshot|all)
        if [[ $(kubectl config current-context 2>/dev/null) != helios ]]; then
            record 'SKIP live: kubectl context helios not selected' || exit 1
            exit 3
        fi
        if [[ ${T12_LIVE_AUTHORIZED:-} != 1 ]]; then
            record 'SKIP live: T12 read-only checks not authorized' || exit 1
            exit 3
        fi
        ;;
    *) printf 'usage: %s <preflight|capacity|db|node|plan|control-plane|staging-capacity|bootstrap-preflight|bootstrap-copy|bootstrap|isolation|artifacts|backup|restore|access|workflow|ruleset|alerts|cl|cl-snapshot|all>\n' "$0" >&2; exit 2 ;;
esac
phase "$1" || exit 1
exit "$failed"
