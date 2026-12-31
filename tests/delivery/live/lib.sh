#!/usr/bin/env bash

pid_limit() { jq -e '.kubeletconfig.podPidsLimit == 2048' <<<"$1" >/dev/null; }
health_body() { jq -e '.status == "ok" and .service == "olympus-api"' <<<"$1" >/dev/null; }

plan_allowed() {
    awk '
        /^  # / && /will be|must be/ {
            if ($2 !~ /(^|\.|\["[^".]*[-_])olympus([_."-]|$|\[)/ || /destroyed|replaced/) bad = 1
            changes++
        }
        /^Plan:/ {
            plans++
            if ($0 !~ /^Plan: [0-9]+ to add, [0-9]+ to change, 0 to destroy\.$/) bad = 1
            expected = $2 + $5
        }
        END { exit !(plans == 1 && !bad && changes == expected) }
    ' "$1"
}

private_services() {
    jq -e '.items | type == "array" and all(.[]; .spec.type == "ClusterIP" and
      ((.spec.externalIPs // []) | length == 0))' <<<"$1" >/dev/null
}

scheduled_job() {
    jq -e '
      .metadata.name | test("^olympus-backup-[0-9]+$")' <<<"$1" >/dev/null &&
    jq -e --arg uid "$2" '
      any(.metadata.ownerReferences[]?; .kind == "CronJob" and .name == "olympus-backup"
        and .controller == true and .uid == $uid and $uid != "") and .status.succeeded == 1
      and ((.status.completionTime | fromdateiso8601) - (.status.startTime | fromdateiso8601)
        | . >= 0 and . <= 1800)' <<<"$1" >/dev/null
}

distinct_devices() { [[ "$1" =~ ^[0-9]+$ && "$2" =~ ^[0-9]+$ && "$1" != "$2" ]]; }
matching_hashes() { [[ "$1" =~ ^[0-9a-f]{64}$ && "$1" == "$2" ]]; }

status_in() {
    local actual=$1 expected
    shift
    for expected in "$@"; do [[ "$actual" != "$expected" ]] || return 0; done
    return 1
}

workflow_files() {
    [[ -s "$1" && -s "$2" ]] && jq -e '
      .target == "constant-learning-production" and .cluster_context == "helios" and
      .namespace == "apps-production" and .deployment == "constant-learning" and
      .release_identity.service_account == "constant-learning-release" and
      (has("image_digest") | not)' "$2" >/dev/null
}

# The run failed in the claim step of the guard job and the deploy job never started.
guard_job_denied() {
    jq -e '
      .conclusion == "failure" and (.jobs | length == 2) and
      any(.jobs[]; .name == "Claim the approval" and .conclusion == "failure" and
        any(.steps[]; .name == "Check the manifests" and .conclusion == "success") and
        any(.steps[]; .name == "Read the live digest" and .conclusion == "success") and
        any(.steps[]; .name == "Claim the approval" and .conclusion == "failure")) and
      any(.jobs[]; .name == "Deploy the approved digest" and .conclusion == "skipped")' \
      <<<"$1" >/dev/null
}

guard_denied() {
    guard_job_denied "$1" && grep -Eq 'GUARD DENY reason=approval_not_found[[:space:]]*$' <<<"$2"
}

independent_destination() {
    jq -e '.name == "telegram-olympus" and .independent == true and .reviewed_by_owner == true' \
      <<<"$1" >/dev/null
}

# Evidence durations use UNIX seconds to work in macOS and Linux Bash.
elapsed_within() {
    [[ "$1" =~ ^[1-9][0-9]{0,9}$ && "$2" =~ ^[1-9][0-9]{0,9}$ ]] &&
        (( $2 >= $1 && $2 - $1 <= $3 ))
}

verified_set_files() {
    local directory=$1 entry file actual expected
    for entry in db_dump artifacts; do
        case "$entry" in
            db_dump) file=db.dump.age ;;
            artifacts) file=artifacts.tar.age ;;
        esac
        [[ -s "$directory/$file" ]] || return 1
        actual=$(shasum -a 256 < "$directory/$file") &&
            expected=$(jq -er --arg entry "$entry" '.[$entry].sha256' "$directory/manifest.json") &&
            matching_hashes "${actual%% *}" "$expected" || return 1
    done
}
