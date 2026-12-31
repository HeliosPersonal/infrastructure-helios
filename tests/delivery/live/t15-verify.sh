#!/usr/bin/env bash
# Owner-authorized read-only checks of constant-learning-poc T15. Nothing here changes the cluster,
# GitHub or Olympus: the owner approves and dispatches, and these phases only judge the results.
# Any missing or failed read is FAIL. T15_INPUT_DIR is a private directory that holds the owner's
# inputs and the baselines of the earlier phases.
# Phases are invoked by name. jq programs are single quoted.
# shellcheck disable=SC2016,SC2329
set -uo pipefail
umask 077
live_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source-path=SCRIPTDIR
# shellcheck source=lib.sh
source "$live_dir/lib.sh"
root=$(cd "$live_dir/../../.." && pwd)
repo=HeliosPersonal/infrastructure-helios
workflow=olympus-deploy.yml
dispatcher='olympus-delivery[bot]'
target=constant-learning-production
image_repo=ghcr.io/heliospersonal/constant-learning
ns=apps-production
app=constant-learning
release_sa=system:serviceaccount:apps-production:constant-learning-release
target_file=$root/deploy/targets/constant-learning-production.yaml
zero_id=00000000-0000-0000-0000-000000000000
uuid_re='^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
digest_re='^sha256:[0-9a-f]{64}$'
utc_re='^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$'
# Refusals of the approval itself. A failure of the guard's own tools proves no denial.
rejections='target_mismatch|digest_mismatch|source_mismatch|approval_not_found|approval_revoked|approval_consumed|approval_expired|candidate_superseded|target_revision_stale'
inputs=${T15_INPUT_DIR:-}
evidence=${T15_EVIDENCE_FILE:-$live_dir/../evidence/t15-$(date -u +%F).md}
t14_evidence=${T15_T14_EVIDENCE:-}
cl_dir=${T15_CL_DIR:-$root/../constant-learning}
digest=${DIGEST:-}
source_sha=${SHA:-}
failed=0
failures=

record() { printf '%s\n' "$1" | tee -a "$evidence" || exit 1; }
pass() { record "PASS $1 ${2:-verified}"; }
fail() {
    record "FAIL $1 ${2:-missing or failed evidence}"
    failed=1
    failures="$failures $1"
}
skip() {
    record "SKIP live: $1"
    exit 3
}

k() { kubectl --context helios --request-timeout=30s "$@"; }
kn() { k -n "$ns" "$@"; }
sha256_of() { local hash; hash=$(shasum -a 256) && printf '%s\n' "${hash%% *}"; }

# --- live state ------------------------------------------------------------------------------

# The format of T14's cl_before. Only the generation, the image, the release annotations and
# hashes: specs can hold secret values.
cl_snapshot() {
    local name data hash id
    for name in deployment service ingress; do
        data=$(kn get "$name/$app" -o json) || return 1
        if [[ "$name" == deployment ]]; then
            jq -er '"generation=\(.metadata.generation)",
              "image=\(.spec.template.spec.containers[] | select(.name == "constant-learning").image)",
              ((.metadata.annotations // {}) | to_entries | sort_by(.key)[] |
                select(.key | test("^(constant-learning\\.github\\.io|olympus\\.dev)/")) | "annotation \(.key)=\(.value)")' \
              <<<"$data" || return 1
            hash=$(jq -S 'del(.spec.template.spec.containers[0].image)|.spec' <<<"$data" | sha256_of) || return 1
            printf 'deploy_spec_noimg=%s\n' "$hash"
        fi
        hash=$(jq -Sce '.spec' <<<"$data" | sha256_of) || return 1
        printf '%s_spec=%s\n' "$name" "$hash"
    done
    id=$(live_image_id) || return 1
    printf 'imageID=%s\n' "$id"
}
# The one image ID of the pods: every pod of the app must be ready with it.
live_image_id() {
    local pods
    pods=$(kn get pods -l "app=$app" -o json) || return 1
    jq -er '[.items[] | select(.metadata.deletionTimestamp == null) |
        [.status.containerStatuses[]? | select(.name == "constant-learning" and .ready == true) | .imageID]
        | if length == 1 then .[0] else "" end]
      | unique | if length == 1 and .[0] != "" then .[0] else error("no unique ready image") end' <<<"$pods"
}
# Spec hashes of every other Deployment, Service and Ingress of the namespace. The target's own
# objects are the mutable ones of the target file.
neighbor_snapshot() {
    local kind list names name hash
    for kind in deployments services ingresses; do
        list=$(kn get "$kind" -o json) || return 1
        jq -e --arg app "$app" 'any(.items[]; .metadata.name == $app)' <<<"$list" >/dev/null || return 1
        names=$(jq -r --arg app "$app" '[.items[].metadata.name | select(. != $app)] | sort[]' <<<"$list") || return 1
        while IFS= read -r name; do
            [[ -n "$name" ]] || continue
            hash=$(jq -Sce --arg name "$name" '.items[] | select(.metadata.name == $name) | .spec' <<<"$list" |
                sha256_of) || return 1
            printf '%s/%s %s\n' "$kind" "$name" "$hash"
        done <<<"$names"
    done
}
# keep <file> <content>: a recorded baseline is never overwritten; a difference fails.
keep() {
    if [[ -e "$inputs/$1" ]]; then
        printf '%s\n' "$2" | cmp -s - "$inputs/$1"
    else
        printf '%s\n' "$2" > "$inputs/$1"
    fi
}
unchanged_since() {
    local now
    [[ -s "$inputs/$1" ]] && now=$(cl_snapshot) && printf '%s\n' "$now" | cmp -s - "$inputs/$1"
}
generation_in() {
    local value
    value=$(sed -n 's/^generation=//p' "$inputs/$1") && [[ "$value" =~ ^[0-9]+$ ]] && printf '%s\n' "$value"
}

# --- R0 --------------------------------------------------------------------------------------

# Exactly one decision row of the role, and it says GO.
go_row() {
    awk -F '|' -v role="$1" '
        { gsub(/[ \t`]+/, " "); for (i = 1; i <= NF; i++) gsub(/^ | $/, "", $i) }
        $1 == "" && $2 == role { rows++; if ($3 == "GO") go++ }
        END { exit !(rows == 1 && go == 1) }' "$t14_evidence"
}
# Succeeds only on the expected explicit answer of the release identity.
can_i() {
    local expected=$1 answer code=0
    answer=$(kn auth can-i "$2" "deployment/$app" "--as=$release_sa") || code=$?
    case "$expected" in
        yes) [[ $code == 0 && "$answer" == yes ]] ;;
        no) [[ $code == 1 && "$answer" =~ ^no(\ -\ .*)?$ ]] ;;
    esac
}
readiness() {
    [[ -s "$t14_evidence" ]] && go_row Owner && go_row 'Independent permissions reviewer' &&
        can_i yes patch && can_i no delete
}
candidate_ready() {
    local live
    [[ "$digest" =~ $digest_re && "$source_sha" =~ ^[0-9a-f]{40}$ ]] || return 1
    jq -es --arg target "$target" --arg digest "$digest" --arg sha "$source_sha" 'length == 1 and (.[0].candidate |
        .target == $target and .state == "complete" and .verdict.qualified == true and
        .image_digest == $digest and .source_sha == $sha and
        (.verification_revision | type == "string" and length > 0) and
        .smoke.result == "passed" and .smoke.image_digest == $digest and .smoke.health_status == 200 and
        .smoke.cleanup == "removed" and
        (.qa_commit_sha | type == "string" and test("^[0-9a-f]{40}$")))' "$inputs/candidate.json" >/dev/null || return 1
    git -C "$cl_dir" cat-file -e "$source_sha^{commit}" || return 1
    live=$(live_image_id) && [[ "${live##*@}" =~ $digest_re && "${live##*@}" != "$digest" ]]
}
before_phase() {
    local snapshot neighbors
    if readiness; then pass readiness_go; else fail readiness_go; fi
    if [[ -s "$inputs/t14_cl_after" ]] && snapshot=$(cl_snapshot) &&
        printf '%s\n' "$snapshot" | cmp -s - "$inputs/t14_cl_after" &&
        neighbors=$(neighbor_snapshot) && keep cl_before "$snapshot" && keep neighbors_before "$neighbors" &&
        { [[ -s "$inputs/cl_before_at" ]] || date -u +%Y-%m-%dT%H:%M:%SZ > "$inputs/cl_before_at"; }; then
        pass baseline_matches_t14 "${snapshot//$'\n'/; }"
    else
        fail baseline_matches_t14 'live state could not be read or differs from the recorded baseline'
    fi
    if candidate_ready; then pass candidate_ready "digest=$digest sha=$source_sha"; else fail candidate_ready; fi
}

# --- R2 input --------------------------------------------------------------------------------

# The single row of the R2 query. Sets approval_* and succeeds only when it is well formed.
load_approval() {
    local extra
    approval_id='' approval_at='' approval_key=''
    [[ -s "$inputs/approval.tsv" && $(grep -c '' "$inputs/approval.tsv") == 1 ]] || return 1
    IFS='|' read -r approval_id approval_at approval_decision approval_target approval_digest approval_sha \
        approval_revision approval_key extra < "$inputs/approval.tsv" || return 1
    [[ "$approval_id" =~ $uuid_re && "$approval_id" != "$zero_id" && "$approval_at" =~ $utc_re && -z "$extra" ]]
}

# --- R1 and R4 -------------------------------------------------------------------------------

# denied_run <run id> <approval id> <accepted reasons> [created not before]: prints the reason.
denied_run() {
    local run log reason
    [[ "$1" =~ ^[0-9]+$ ]] || return 1
    run=$(gh run view "$1" -R "$repo" --json conclusion,jobs,displayTitle,createdAt) || return 1
    jq -e --arg title "olympus-deploy $target $2" --arg since "${4:-}" \
        '.displayTitle == $title and .createdAt >= $since' <<<"$run" >/dev/null || return 1
    guard_job_denied "$run" || return 1
    log=$(gh run view "$1" -R "$repo" --log) || return 1
    reason=$(sed -nE 's/.*GUARD DENY reason=([a-z_]+)[[:space:]]*$/\1/p' <<<"$log" | sort -u) || return 1
    [[ "$reason" =~ ^($3)$ ]] && printf '%s\n' "$reason"
}
# Before the real deployment production must still be cl_before. Once "after" recorded cl_after,
# that can no longer be observed, so only the run that was already judged at R1 counts.
# N1 must not be older than the baseline of R0.
missing_approval_denied() {
    local reason since
    since=$(cat -- "$inputs/cl_before_at") && [[ "$since" =~ $utc_re ]] || return 1
    reason=$(denied_run "$1" "$zero_id" approval_not_found "$since") || return 1
    if [[ -s "$inputs/cl_after" ]]; then
        [[ -s "$inputs/n1_denied" && $(cat -- "$inputs/n1_denied") == "$1" ]] || return 1
    else
        unchanged_since cl_before && printf '%s\n' "$1" > "$inputs/n1_denied" || return 1
    fi
    printf '%s\n' "$reason"
}
# later_denied <run id> <accepted reasons>: a run after the approval that left cl_after as it was.
later_denied() {
    local reason
    load_approval && reason=$(denied_run "$1" "$approval_id" "$2" "$approval_at") &&
        unchanged_since cl_after && printf '%s\n' "$reason"
}
negative_phase() {
    local n1=${T15_N1_RUN:-} n2=${T15_N2_RUN:-} n3=${T15_N3_RUN:-} reason label accepted id
    if reason=$(missing_approval_denied "$n1"); then
        pass deny_missing_approval "run=$n1 reason=$reason"
    else
        fail deny_missing_approval
    fi
    # R1: before the deployment there is no consumed approval to try
    if [[ -z "$n2" && -z "$n3" && ! -e "$inputs/cl_after" ]]; then
        record 'SKIPPED deny_digest_mismatch due at R4'
        record 'SKIPPED deny_consumed_approval due at R4'
        return
    fi
    for label in deny_digest_mismatch deny_consumed_approval; do
        case "$label" in
            deny_digest_mismatch) id=$n2 accepted=digest_mismatch ;;
            *) id=$n3 accepted=$rejections ;;
        esac
        # one run cannot prove both denials
        if [[ "$n2" != "$n3" ]] && reason=$(later_denied "$id" "$accepted"); then
            pass "$label" "run=$id reason=$reason"
        else
            fail "$label"
        fi
    done
}

# --- R3 --------------------------------------------------------------------------------------

approval_row() {
    load_approval || return 1
    [[ "$approval_decision" == approved && "$approval_target" == "$target" &&
        "$digest" =~ $digest_re && "$approval_digest" == "$digest" &&
        "$source_sha" =~ ^[0-9a-f]{40}$ && "$approval_sha" == "$source_sha" &&
        "$approval_key" =~ ^[0-9a-f-]{36}:deploy:[0-9]+$ ]] || return 1
    jq -es --arg revision "$approval_revision" \
        'length == 1 and $revision != "" and .[0].candidate.verification_revision == $revision' \
        "$inputs/candidate.json" >/dev/null
}
# Exactly one run of the dispatcher for this approval; any other run with the same name is a
# failed one. Prints "<id> <updated_at>"; exit 2 while that run has not completed.
single_dispatch() {
    local pages run id status conclusion updated
    load_approval || return 1
    pages=$(gh api --method GET --paginate "repos/$repo/actions/workflows/$workflow/runs" \
        -f "created=>=$approval_at" -f event=workflow_dispatch -F per_page=100) || return 1
    run=$(jq -ers --arg title "olympus-deploy $target $approval_id" --arg app "$dispatcher" '
      [.[].workflow_runs[] | select(.display_title == $title)] |
      [.[] | select(.triggering_actor.login == $app)] as $own |
      select(($own | length) == 1 and
        all(.[] | select(.triggering_actor.login != $app); .conclusion == "failure")) |
      $own[0] | "\(.id) \(.status) \(.conclusion // "-") \(.updated_at // "-")"' <<<"$pages") || return 1
    read -r id status conclusion updated <<<"$run"
    printf '%s %s\n' "$id" "$updated"
    [[ "$status" == completed ]] || return 2
    [[ "$conclusion" == success ]]
}
# recorded_health <url> <completion of the real run>: the response another host saw after it.
recorded_health() {
    [[ "$2" =~ $utc_re ]] && jq -es --arg url "$1" --arg since "$2" --arg utc "$utc_re" '
      length == 1 and (.[0] | .url == $url and .http_status == 200 and .body.status == "healthy" and
        (.observed_at | type == "string" and test($utc) and . >= $since))' \
      "$inputs/health_recorded.json" >/dev/null
}
# healthy <completion of the real run>: prints where the healthy response was seen.
healthy() {
    local host url response attempt code reached=0
    host=${PUBLIC_HOST:-}
    [[ -n "$host" ]] && jq -e --arg host "$host" '.public_host == $host' "$target_file" >/dev/null || return 1
    url=https://$host/api/telegram/health
    # 12 attempts of at most 5 s with 5 s between them stay within 2 minutes
    for attempt in 1 2 3 4 5 6 7 8 9 10 11 12; do
        [[ $attempt == 1 ]] || sleep 5
        code=0
        response=$(curl -q -fsS --max-time 5 -w '\n%{http_code}' "$url") || code=$?
        # 6, 7 and 35: no name, no connection, no TLS, so this host saw no response at all
        case $code in 6|7|35) continue ;; esac
        reached=1
        [[ $code == 0 && "${response##*$'\n'}" == 200 ]] &&
            jq -es 'length == 1 and .[0].status == "healthy"' <<<"${response%$'\n'*}" >/dev/null &&
            { echo 'health=200 healthy'; return 0; }
    done
    (( ! reached )) && recorded_health "$url" "$1" && echo 'health=200 healthy from health_recorded.json'
}
# workload_reports_digest <completion of the real run>: prints the new generation and the health.
workload_reports_digest() {
    local before deploy id health
    [[ "$digest" =~ $digest_re ]] && before=$(generation_in cl_before) || return 1
    # no --request-timeout: it would cut the watch
    kubectl --context helios -n "$ns" rollout status "deployment/$app" --timeout=8m >/dev/null || return 1
    deploy=$(kn get "deployment/$app" -o json) || return 1
    jq -e --argjson generation "$((before + 1))" --arg image "$image_repo@$digest" '
      .metadata.generation == $generation and
      [.spec.template.spec.containers[] | select(.name == "constant-learning").image] == [$image]' \
      <<<"$deploy" >/dev/null || return 1
    id=$(live_image_id) && [[ "${id##*@}" == "$digest" ]] && health=$(healthy "$1") || return 1
    printf 'generation=%s %s\n' "$((before + 1))" "$health"
}
only_target_changed() {
    local now
    [[ -s "$inputs/cl_before" && -s "$inputs/neighbors_before" ]] && now=$(neighbor_snapshot) &&
        printf '%s\n' "$now" | cmp -s - "$inputs/neighbors_before"
}
operation_confirmed() {
    local key kind state rest
    load_approval && [[ -n "$approval_key" ]] || return 1
    [[ -s "$inputs/operation.tsv" && $(grep -c '' "$inputs/operation.tsv") == 1 ]] || return 1
    IFS='|' read -r key kind state rest < "$inputs/operation.tsv" || return 1
    [[ "$key" == "$approval_key" && "$kind" == deploy && "$state" == confirmed ]]
}
after_phase() {
    local run code=0 updated='' workload snapshot
    if approval_row; then
        pass approval_row "approval=$approval_id decided=$approval_at"
    else
        fail approval_row
    fi
    run=$(single_dispatch) || code=$?
    case $code in
        0)
            pass single_dispatch "run=${run%% *}"
            updated=${run##* }
            ;;
        2)
            # nothing is decided yet: no MISMATCH and no cl_after
            fail single_dispatch "run=${run%% *} has not completed; run after again"
            return
            ;;
        *) fail single_dispatch ;;
    esac
    if workload=$(workload_reports_digest "$updated"); then
        pass workload_reports_digest "digest=$digest $workload"
    else
        fail workload_reports_digest
    fi
    if only_target_changed; then pass only_target_changed; else fail only_target_changed; fi
    if operation_confirmed; then
        pass operation_confirmed "operation_key=$approval_key state=confirmed"
    else
        fail operation_confirmed
    fi
    # cl_after is the baseline of N2, N3 and the observation
    if (( ! failed )); then
        if snapshot=$(cl_snapshot) && keep cl_after "$snapshot"; then
            pass cl_after_recorded "${snapshot//$'\n'/; }"
        else
            fail cl_after_recorded 'live state could not be read or differs from the recorded cl_after'
        fi
    fi
    (( ! failed )) || record "MISMATCH failed:$failures; stop: no retry, no rollback, no cluster write"
}

# --- R5 --------------------------------------------------------------------------------------

# observation <jq condition on .observation>
observation() {
    jq -es --arg digest "$digest" --argjson generation "${generation:-0}" '
      def at: sub("\\.[0-9]+"; "") | sub("\\+00:00$"; "Z") | fromdateiso8601;
      length == 1 and (.[0].observation | type == "object" and
        (.id | type == "string" and test("^[0-9a-f-]{36}$")) and ('"$1"'))' "$inputs/observation.json" >/dev/null
}
observe_phase() {
    local generation='' deploy live summary=
    if observation '.status_reason != "late_start" and ((.started_at | at) - (.rollout_completed_at | at)) <= 60'; then
        pass observation_started_automatically
    else
        fail observation_started_automatically
    fi
    # the generation that "after" saw, and it is still the live one
    if generation=$(generation_in cl_after) && deploy=$(kn get "deployment/$app" -o json) &&
        live=$(jq -er '.metadata.generation' <<<"$deploy") && [[ "$live" == "$generation" ]] &&
        observation '.generation == $generation and .image_digest == $digest'; then
        pass observation_bound_to_generation "generation=$generation"
    else
        fail observation_bound_to_generation
    fi
    # A finding closes as soon as it is confirmed; healthy needs the whole window and every signal.
    if observation '(.ends_at | at) - (.window_start | at) >= 1800 and (.closed_at | type == "string") and
        ((.status == "finding" and (.finding_id | type == "string" and length > 0)) or
         (.status == "healthy" and (.closed_at | at) >= (.ends_at | at) and
           ([.samples.generation, .samples.restarts, .samples.error_ratio] | all(type == "number" and . > 0))))' &&
        summary=$(jq -r '.observation | "id=\(.id) window_start=\(.window_start) window_end=\(.ends_at) verdict=\(.status)"' \
            "$inputs/observation.json"); then
        pass observation_window_closed "$summary"
    else
        fail observation_window_closed
    fi
}

case "${1:-}" in
    before|negative|after|observe)
        [[ $(kubectl config current-context 2>/dev/null) == helios ]] || skip 'kubectl context helios not selected'
        [[ ${T15_LIVE_AUTHORIZED:-} == 1 ]] || skip 'T15 read-only checks not authorized (A0)'
        if [[ -z "$inputs" ]] || ! mkdir -p "$inputs"; then skip 'T15_INPUT_DIR is not set to a private directory'; fi
        ;;
    *) printf 'usage: %s <before|negative|after|observe>\n' "$0" >&2; exit 2 ;;
esac
# Error text of the live tools can carry secret values, so it is not shown.
"$1_phase" 2>/dev/null
exit "$failed"
