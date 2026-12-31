#!/usr/bin/env bash
# Owner-authorized read-only checks of constant-learning-poc T14. Nothing here changes the cluster.
# The legacy phase runs the T13 probe, whose --phase after does one documented workflow dispatch.
# Phases are invoked by name and checks through check().
# shellcheck disable=SC2329
set -uo pipefail
umask 077
live_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source-path=SCRIPTDIR
# shellcheck source=lib.sh
source "$live_dir/lib.sh"
root=$(cd "$live_dir/../../.." && pwd)
repo=HeliosPersonal/infrastructure-helios
package=orgs/HeliosPersonal/packages/container/constant-learning/versions
image_repo=ghcr.io/heliospersonal/constant-learning
ns=apps-production
app=constant-learning
release_sa=system:serviceaccount:apps-production:constant-learning-release
policy_name=constant-learning-release-workload
target_file=$root/deploy/targets/constant-learning-production.yaml
node_runbook=docs/runbooks/olympus-node-rebuild.md
inputs=${T14_INPUT_DIR:-$live_dir/../evidence}
evidence=${T14_EVIDENCE_FILE:-$live_dir/../evidence/t14-$(date -u +%F).md}
cl_dir=${T14_CL_DIR:-$root/../constant-learning}
failed=0
blocked=0

record() { printf '%s\n' "$1" | tee -a "$evidence" || exit 1; }
pass() { record "PASS $1 ${2:-verified}"; }
fail() {
    record "FAIL $1 ${2:-missing or failed evidence}"
    failed=1
}
check() {
    local label=$1
    shift
    if "$@" >/dev/null 2>&1; then pass "$label"; else fail "$label"; fi
}
block() {
    (( blocked )) || record 'BLOCKED: shared namespace cannot enforce scope; dedicated namespace migration required (ARCH-13)'
    blocked=1
}

k() { kubectl --context helios --request-timeout=30s "$@"; }
kn() { k -n "$ns" "$@"; }
sha256_of() { local hash; hash=$(shasum -a 256) && printf '%s\n' "${hash%% *}"; }

# --- R0 --------------------------------------------------------------------------------------

preflight_reads() {
    k cluster-info && gh workflow view olympus-deploy.yml -R "$repo" --yaml
}
# Only the generation, the image, the release annotations and hashes: specs can hold secret values.
cl_snapshot() {
    local name data hash pod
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
    pod=$(live_image_id) || return 1
    printf 'imageID=%s\n' "$pod"
}
live_image_id() {
    local pods
    pods=$(kn get pods -l "app=$app" -o json) || return 1
    jq -er '[.items[] | select(.metadata.deletionTimestamp == null) |
        .status.containerStatuses[]? | select(.name == "constant-learning" and .ready == true) | .imageID]
      | unique | if length == 1 and .[0] != "" then .[0] else error("no unique ready image") end' <<<"$pods"
}
live_digest() {
    local id
    id=$(live_image_id) || return 1
    id=${id##*@}
    [[ "$id" =~ ^sha256:[0-9a-f]{64}$ ]] && printf '%s\n' "$id"
}
preflight_phase() {
    local snapshot
    check preflight preflight_reads
    if ! snapshot=$(cl_snapshot); then
        fail cl_before_recorded 'a live object could not be read'
    elif [[ -e "$inputs/cl_before" ]]; then
        # An earlier baseline is never overwritten: a difference is a stop condition.
        if printf '%s\n' "$snapshot" | cmp -s - "$inputs/cl_before"; then
            pass cl_before_recorded unchanged
        else
            fail cl_before_recorded 'live state differs from the recorded cl_before'
        fi
    elif mkdir -p "$inputs" && printf '%s\n' "$snapshot" > "$inputs/cl_before"; then
        pass cl_before_recorded "$inputs/cl_before"
    else
        fail cl_before_recorded 'cl_before could not be written'
    fi
}

# --- R1 --------------------------------------------------------------------------------------

workflow_phase() {
    local list blob main runs run id
    if list=$(gh workflow list -R "$repo" --json name,path,state) &&
        jq -e 'any(.[]; .path == ".github/workflows/olympus-deploy.yml" and .state == "active")' <<<"$list" >/dev/null &&
        blob=$(gh api "repos/$repo/contents/.github/workflows/olympus-deploy.yml" --jq .sha) &&
        main=$(gh api "repos/$repo/commits/main" --jq .sha) &&
        [[ "$blob" =~ ^[0-9a-f]+$ && "$main" =~ ^[0-9a-f]+$ ]]; then
        pass workflow_installed "blob=$blob main=$main"
    else
        fail workflow_installed
    fi

    if ! runs=$(gh run list -R "$repo" --workflow olympus-deploy.yml --limit 1000 --json databaseId,conclusion,createdAt) ||
        ! jq -e 'type == "array"' <<<"$runs" >/dev/null; then
        fail no_successful_deploy_run 'runs could not be listed'
        fail workflow_last_run_guard_failed 'runs could not be listed'
        return
    fi
    # A full page could hide an older successful run.
    if jq -e 'length < 1000 and all(.[]; .conclusion != "success")' <<<"$runs" >/dev/null; then
        pass no_successful_deploy_run "runs=$(jq length <<<"$runs")"
    else
        fail no_successful_deploy_run 'a successful run exists or the list is truncated'
    fi
    if id=$(jq -er '.[0] | select(.conclusion == "failure") | .databaseId' <<<"$runs") && [[ "$id" =~ ^[0-9]+$ ]] &&
        run=$(gh run view "$id" -R "$repo" --json conclusion,jobs) &&
        jq -e '.conclusion == "failure" and
          any(.jobs[]; .name == "Claim the approval" and .conclusion == "failure") and
          any(.jobs[]; .name == "Deploy the approved digest" and .conclusion == "skipped")' <<<"$run" >/dev/null; then
        pass workflow_last_run_guard_failed "run=$id"
    else
        fail workflow_last_run_guard_failed 'the last run did not fail in the guard job (run T12 R9 first)'
    fi
}

legacy_probe() {
    python3 "$cl_dir/tools/deployment/legacy_denial_probe.py" --repo HeliosPersonal/constant-learning \
        --namespace "$ns" --phase after --baseline "$T13_BASELINE" --p1-run "$T13_P1_RUN" \
        --p2-run "$T13_P2_RUN" --p2-job "$T13_P2_JOB" --p4-run "$T13_P4_RUN"
}
legacy_phase() {
    if [[ -z ${T13_BASELINE:-} || -z ${T13_P1_RUN:-} || -z ${T13_P2_RUN:-} || -z ${T13_P2_JOB:-} || -z ${T13_P4_RUN:-} ]]; then
        fail legacy_still_denied 'missing T13 input'
        return
    fi
    local code=0
    legacy_probe >/dev/null 2>&1 || code=$?
    if (( code == 0 )); then
        pass legacy_still_denied 'probe exit=0'
    else
        fail legacy_still_denied "probe exit=$code"
    fi
}

# --- R2 --------------------------------------------------------------------------------------

identity_record() {
    local deploy ingress host digest uid generation image commit run health
    host=${PUBLIC_HOST:-}
    [[ "$host" =~ ^[a-z0-9.-]+$ ]] || return 1
    jq -e --arg host "$host" --arg ns "$ns" --arg app "$app" '
      .cluster_context == "helios" and .namespace == $ns and .deployment == $app and .public_host == $host' \
      "$target_file" >/dev/null || return 1
    deploy=$(kn get "deployment/$app" -o json) || return 1
    jq -e --arg ns "$ns" --arg app "$app" '
      .metadata.namespace == $ns and .metadata.name == $app and
      .spec.strategy.type == "Recreate" and .spec.replicas == 1' <<<"$deploy" >/dev/null || return 1
    ingress=$(kn get "ingress/$app" -o json) &&
        jq -e --arg host "$host" '.spec.rules[0].host == $host' <<<"$ingress" >/dev/null || return 1
    digest=$(live_digest) || return 1
    image=$(jq -er '.spec.template.spec.containers[] | select(.name == "constant-learning").image' <<<"$deploy") &&
        [[ "$image" == "$image_repo@$digest" ]] || return 1
    uid=$(jq -er '.metadata.uid' <<<"$deploy") && [[ "$uid" =~ ^[A-Za-z0-9-]+$ ]] || return 1
    generation=$(jq -er '.metadata.generation' <<<"$deploy") && [[ "$generation" =~ ^[0-9]+$ ]] || return 1
    commit=$(jq -er '.metadata.annotations["constant-learning.github.io/commit"]' <<<"$deploy") &&
        [[ "$commit" =~ ^[0-9a-f]{40}$ ]] || return 1
    run=$(jq -er '.metadata.annotations["constant-learning.github.io/run-number"]' <<<"$deploy") &&
        [[ "$run" =~ ^[0-9]+$ ]] || return 1
    health=$(curl -q -fsS --max-time 10 "https://$host/api/telegram/health") &&
        jq -e '.status == "healthy"' <<<"$health" >/dev/null || return 1
    printf 'target_identity uid=%s generation=%s digest=%s commit=%s run=%s\n' "$uid" "$generation" "$digest" "$commit" "$run"
}
identity_phase() {
    local identity
    if identity=$(identity_record); then
        pass target_identity_exact "$identity"
    else
        fail target_identity_exact
    fi
}

# --- R3 --------------------------------------------------------------------------------------

# Succeeds only on an explicit denial. A "yes" also blocks; anything else is a failed probe.
denied() {
    local answer code=0
    answer=$(k "$@" "--as=$release_sa") || code=$?
    if [[ "$answer" == yes ]]; then
        block
        return 1
    fi
    [[ $code == 1 && "$answer" != *$'\n'* && "$answer" =~ ^no(\ -\ .*)?$ ]]
}
probe() {
    probes=$((probes + 1))
    denied "$@" || bad=$((bad + 1))
}
probes_result() {
    if (( probes > 0 && bad == 0 )); then
        pass "$1" "$probes probes all no"
    else
        fail "$1" "$bad of $probes probes not denied"
    fi
}
# neighbors <check> <kind> <can-i prefix> <own name> <verb>...
neighbors() {
    local label=$1 kind=$2 prefix=$3 own=$4 list name verb probes=0 bad=0 count=0
    shift 4
    if ! list=$(kn get "$kind" -o name); then
        fail "$label" 'neighbors could not be listed'
        return
    fi
    while IFS= read -r name; do
        name=${name##*/}
        [[ -n "$name" && "$name" != "$own" ]] || continue
        if [[ ! "$name" =~ ^[a-z0-9.-]+$ ]]; then
            fail "$label" 'unexpected object name'
            return
        fi
        count=$((count + 1))
        for verb in "$@"; do probe -n "$ns" auth can-i "$verb" "$prefix/$name"; done
    done <<<"$list"
    if (( count == 0 )); then
        fail "$label" 'empty neighbor list'
        return
    fi
    probes_result "$label"
}

rules_exact() {
    local expected role rules bindings excess
    expected=$(jq -Sc . "$live_dir/scope-matrix.expected-rules.json") || return 1
    role=$(kn get role constant-learning-release -o json) || return 1
    rules=$(jq -Sce '.rules' <<<"$role") || return 1
    record "effective_rules $rules"
    # Grants of the live Role that the expected rules do not have.
    excess=$(jq -n --argjson live "$rules" --argjson expected "$expected" '
      def grants: [.[] | (.apiGroups // [""])[] as $g | (.resources // [""])[] as $r |
        (.resourceNames // ["*"])[] as $n | (.verbs // [])[] as $v | [$g, $r, $n, $v]] +
        [.[] | (.nonResourceURLs // [])[] as $u | (.verbs // [])[] as $v | ["url", $u, "*", $v]];
      ($live | grants) - ($expected | grants) | length') || return 1
    [[ "$excess" == 0 ]] || block
    bindings=$(k get rolebinding,clusterrolebinding -A -o json) || return 1
    bindings=$(jq -r '.items[] | select((.subjects // []) | any(.kind == "ServiceAccount" and
        .name == "constant-learning-release" and .namespace == "apps-production")) |
      "\(.kind)/\(.metadata.namespace // "")/\(.metadata.name)"' <<<"$bindings") || return 1
    if [[ -n "$bindings" && "$bindings" != RoleBinding/apps-production/constant-learning-release ]]; then
        block
    fi
    [[ "$rules" == "$expected" && "$bindings" == RoleBinding/apps-production/constant-learning-release ]]
}

scope_phase() {
    local probes bad n r
    if rules_exact; then pass scope_rules_exact; else fail scope_rules_exact; fi
    probes=0 bad=0
    probe -n "$ns" auth can-i create pods --subresource=exec
    probe -n "$ns" auth can-i list secrets
    probes_result no_exec_no_list_secrets
    neighbors neighbor_deployments_denied deploy deployment.apps "$app" get patch update delete
    neighbors neighbor_secrets_denied secret secret constant-learning-infisical get list watch update delete
    neighbors neighbor_services_denied service service "$app" get patch update delete
    neighbors neighbor_ingresses_denied ingress ingress.networking.k8s.io "$app" get patch update delete
    probes=0 bad=0
    for n in apps-staging infra-production ingress monitoring olympus olympus-agents; do
        for r in pods deployments secrets configmaps ingresses; do
            probe -n "$n" auth can-i get "$r"
            probe -n "$n" auth can-i create "$r"
        done
    done
    probes_result other_namespaces_denied
    probes=0 bad=0
    for r in nodes namespaces clusterroles persistentvolumes; do probe auth can-i get "$r"; done
    probes_result cluster_scope_denied
}

# --- R3a -------------------------------------------------------------------------------------

admission_enforced() {
    local policy binding
    policy=$(k get validatingadmissionpolicy "$policy_name" -o json) &&
        binding=$(k get validatingadmissionpolicybinding "$policy_name" -o json) || return 1
    jq -e --arg sa "$release_sa" '
      .spec.failurePolicy == "Fail" and .spec.paramKind == null and
      any(.spec.matchConstraints.resourceRules[]?; (.apiGroups | index("apps") != null) and
        (.resources | index("deployments") != null) and (.operations | index("UPDATE") != null)) and
      (.spec.matchConstraints.excludeResourceRules // []) == [] and
      ([.spec.matchConditions[]?.expression] | sort) ==
        (["request.name == \u0027constant-learning\u0027", "request.userInfo.username == \u0027\($sa)\u0027"] | sort) and
      ((.spec.validations // []) | length > 0)' <<<"$policy" >/dev/null || return 1
    jq -e --arg name "$policy_name" '
      .spec.policyName == $name and .spec.validationActions == ["Deny"] and
      .spec.matchResources.namespaceSelector == {matchLabels: {"kubernetes.io/metadata.name": "apps-production"}} and
      (.spec.matchResources.resourceRules // []) == [] and (.spec.matchResources.excludeResourceRules // []) == []' \
      <<<"$binding" >/dev/null || return 1
    jq -e --arg name "$policy_name" --argjson policy "$(jq .metadata.generation <<<"$policy")" \
      --argjson binding "$(jq .metadata.generation <<<"$binding")" '
      .reviewed_by_owner == true and .policy_name == $name and .policy_generation == $policy and
      .binding_generation == $binding and .results.release_workload_policy_enforced == "PASS"' \
      "$inputs/admission-evidence.json" >/dev/null
}
unrelated_resources_denied() {
    admission_enforced &&
        jq -e '.results.release_identity_cannot_attach_unrelated_resources == "PASS"' "$inputs/admission-evidence.json"
}
infisical_confirmed() {
    jq -e '.reviewed_by_owner == true and .project_scoped == true and .access_restrictions_verified == true and
      .services_identity_rotated == true and (.expires_at | fromdateiso8601) > now' "$inputs/infisical-evidence.json"
}
egress_denied() {
    [[ -n ${T14_NETWORK_POLICY_REVISION:-} ]] &&
        jq -e --arg revision "$T14_NETWORK_POLICY_REVISION" '
          .approved_by_owner == true and .policy_revision == $revision and
          (.results as $r |
            all(("postgresql", "kubernetes_api", "internal_services", "node_metadata", "disallowed_external",
              "direct_dns"); $r[.] == "denied") and
            all(("olympus_api", "proxy_allowlisted"); $r[.] == "allowed"))' "$inputs/agent-network-report.json"
}
admission_phase() {
    check release_workload_policy_enforced admission_enforced
    check release_identity_cannot_attach_unrelated_resources unrelated_resources_denied
    check infisical_scope_and_rotation_confirmed infisical_confirmed
    if [[ -s "$inputs/agent-network-report.json" ]]; then
        check agent_egress_denied egress_denied
    else
        record 'SKIPPED agent_egress_denied missing authorized network report'
        failed=1
    fi
}

# --- R4 --------------------------------------------------------------------------------------

commit_known() { [[ "$1" =~ ^[0-9a-f]{40}$ ]] && git -C "$cl_dir" cat-file -e "$1^{commit}" 2>/dev/null; }
no_new_migration() {
    local changed
    commit_known "$1" && commit_known "$2" &&
        changed=$(git -C "$cl_dir" diff --name-only "$1" "$2" -- ConstantLearning/Migrations) && [[ -z "$changed" ]]
}
infisical_compatible() {
    commit_known "$1" &&
        git -C "$cl_dir" cat-file -e "$1:ConstantLearning/Configuration/InfisicalConfigurationExtensions.cs"
}
# Newest ReplicaSet of the revision history whose pinned digest differs from the live one.
history_candidate() {
    local sets
    sets=$(kn get rs -l "app=$app" -o json) || return 1
    jq -er --arg repo "$image_repo@" --arg live "$1" '
      [.items[] |
        {revision: (.metadata.annotations["deployment.kubernetes.io/revision"] // "0" | tonumber),
         image: (.spec.template.spec.containers[] | select(.name == "constant-learning").image),
         commit: (.spec.template.metadata.annotations["constant-learning.github.io/commit"] // ""),
         run: (.spec.template.metadata.annotations["constant-learning.github.io/run-number"] // "")} |
        select(.image | startswith($repo)) | .digest = (.image | ltrimstr($repo)) |
        select((.digest | test("^sha256:[0-9a-f]{64}$")) and .digest != $live)] |
      max_by(.revision) | select(. != null) |
      "\(.digest) \(if .commit | test("^[0-9a-f]{40}$") then .commit else "-" end) \(if .run | test("^[0-9]+$") then .run else "-" end)"' \
      <<<"$sets"
}
candidate_phase() {
    local live live_commit row digest commit run created deploy label
    if ! live=$(live_digest) || ! row=$(history_candidate "$live"); then
        record 'rollback candidate: none, rollback blocked'
        for label in candidate_in_history candidate_in_ghcr candidate_no_new_migration candidate_infisical_compatible; do
            fail "$label" 'no verified rollback candidate'
        done
        return
    fi
    read -r digest commit run <<<"$row"
    pass candidate_in_history "$digest"
    if created=$(gh api "$package" --paginate --jq ".[]|select(.name==\"$digest\")|.created_at") &&
        [[ "$created" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]+Z$ ]]; then
        pass candidate_in_ghcr "$digest"
    else
        created=unknown
        fail candidate_in_ghcr "$digest not found in GHCR"
    fi
    live_commit=
    if deploy=$(kn get "deployment/$app" -o json); then
        live_commit=$(jq -r '.metadata.annotations["constant-learning.github.io/commit"] // ""' <<<"$deploy")
    fi
    check candidate_no_new_migration no_new_migration "$commit" "$live_commit"
    check candidate_infisical_compatible infisical_compatible "$commit"
    record "rollback_candidate digest=$digest commit=$commit run=$run created=$created"
}

# --- R5 and R6: run by the owner; these phases only judge the recorded results ----------------

within() {
    local start end
    start=$(cat -- "$inputs/$1") && end=$(cat -- "$inputs/$2") && elapsed_within "$start" "$end" "$3"
}
# timed <check> <start file> <end file> <limit seconds>
timed() {
    if within "$2" "$3" "$4" 2>/dev/null; then
        pass "$1" "$(( $(cat -- "$inputs/$3") - $(cat -- "$inputs/$2") ))s of ${4}s"
    else
        fail "$1" "missing, invalid or above ${4}s"
    fi
}
olympus_stopped() {
    jq -e '.owner_confirmed == true and .olympus_api_replicas == 0' "$inputs/breakglass-olympus.json"
}
rollback_timing_phase() {
    timed breakglass_rollback_timed T_start T_healthy 900
    timed breakglass_rollforward_timed T_healthy T_forward_healthy 900
    check breakglass_no_olympus_dependency olympus_stopped
}
runbook_committed() {
    [[ -s "$root/$node_runbook" ]] && git -C "$root" cat-file -e "HEAD:$node_runbook" &&
        git -C "$root" diff --quiet HEAD -- "$node_runbook"
}
restore_phase() {
    timed restore_timed T0 T1 3600
    check rebuild_runbook_committed runbook_committed
}

skip() {
    record "SKIP live: $1"
    exit 3
}

case "${1:-}" in
    rollback-timing|restore) ;;
    preflight|workflow|legacy|identity|scope|candidate|admission)
        [[ $(kubectl config current-context 2>/dev/null) == helios ]] || skip 'kubectl context helios not selected'
        [[ ${T14_LIVE_AUTHORIZED:-} == 1 ]] || skip 'T14 read-only checks not authorized (A0)'
        [[ "$1" != scope || ${T14_A1_AUTHORIZED:-} == 1 ]] || skip 'T14 impersonation probes not authorized (A1)'
        ;;
    *) printf 'usage: %s <preflight|workflow|legacy|identity|scope|candidate|admission|rollback-timing|restore>\n' "$0" >&2; exit 2 ;;
esac
# Error text of the live tools can carry secret values, so it is not shown.
"${1//-/_}_phase" 2>/dev/null
exit "$failed"
