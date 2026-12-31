#!/usr/bin/env bash
# Offline tests of t15-verify.sh. kubectl, gh, curl and sleep are fakes; jq and git are real.
# Nothing here reaches a cluster, GitHub or Olympus. t14-verify.sh preflight runs once against the
# fakes, so that T14's cl_after has exactly the format T14 records.
#
# Interface under test:
#   t15-verify.sh <before|negative|after|observe>
#   Lines are "PASS|FAIL|SKIPPED <check> <value>", printed and appended to T15_EVIDENCE_FILE.
#   A failed "after" also prints and records a line "MISMATCH <reason>", but never while the real
#   run has not completed. A passing "after" records cl_after in T15_INPUT_DIR.
#   "before" records cl_before and cl_before_at (UTC, YYYY-MM-DDTHH:MM:SSZ, kept on a rerun).
#   N1 must be created at or after cl_before_at.
#   "negative" without T15_N2_RUN, T15_N3_RUN and cl_after is R1: it judges N1 only, prints
#   SKIPPED for N2 and N3 and exits 0 when N1 passes.
#   Exit 0: all PASS. Exit 1: a check did not pass. Exit 3: "SKIP live: ...". Exit 2: usage.
#   All phases need context helios and T15_LIVE_AUTHORIZED=1 (approval A0).
#   Environment: DIGEST, SHA, PUBLIC_HOST, T15_CL_DIR, T15_T14_EVIDENCE (the T14 evidence file),
#   T15_N1_RUN, T15_N2_RUN, T15_N3_RUN (negative), T15_INPUT_DIR (private directory).
#   Owner inputs in T15_INPUT_DIR:
#     t14_cl_after      T14's cl_after, in the format of T14's cl_before
#     candidate.json    {"candidate": ...} of GET .../runs/{run_id}/evidence
#     approval.tsv      psql -At output of the R2 query
#     operation.tsv     psql -At output of the R3 operation query
#     observation.json  body of GET .../runs/{run_id}/observation
#     health_recorded.json  only used when curl cannot connect to PUBLIC_HOST: the response seen from
#                       another host, {"observed_at","url","http_status","body"}; observed_at must
#                       not be before the real run's updated_at
#   The script keeps its own baselines (cl_before and others) there too.
# A && B || broken is deliberate here: broken only records the failure.
# jq programs are single quoted, and negative takes optional overrides.
# shellcheck disable=SC2015,SC2016,SC2119,SC2120,SC2329
set -uo pipefail
cd "$(dirname "$0")" || exit 1
live=$PWD

scratch=$(mktemp -d) || exit 1
trap 'rm -rf -- "${scratch:?}"' EXIT
mkdir -p "$scratch/bin" "$scratch/home"

LEAK=LEAKSENTINEL-do-not-print
sha() { printf 'sha256:%064d' "$1"; }
OLD_DIGEST=$(sha 3)
NEW_DIGEST=$(sha 2)
OTHER_DIGEST=$(sha 4)
image=ghcr.io/heliospersonal/constant-learning
APPROVAL_ID=11111111-2222-4333-8444-555555555555
ZERO_ID=00000000-0000-0000-0000-000000000000
OP_KEY=99999999-aaaa-4bbb-8ccc-dddddddddddd:deploy:0
REV=rev-7

# --- fakes -----------------------------------------------------------------------------------

cat > "$scratch/bin/fake" <<'FAKE'
#!/usr/bin/env python3
import json, os, re, subprocess, sys

tool = os.path.basename(sys.argv[0])
argv = sys.argv[1:]
with open(os.environ["FAKE_STATE"]) as f:
    state = json.load(f)
logdir = os.environ["FAKE_LOG"]
LEAK = "LEAKSENTINEL-do-not-print"
SA = "system:serviceaccount:apps-production:constant-learning-release"
line = tool + " " + " ".join(argv)


def log(name, text):
    with open(os.path.join(logdir, name), "a") as f:
        f.write(text + "\n")


def die(message, code=1):
    sys.stderr.write("error: " + message + " " + LEAK + "\n")
    sys.exit(code)


def violation(why):
    log("violations", why + ": " + line)
    die("forbidden in a read-only script")


log("calls", line)
for pattern in state.get("fail", []):
    if re.search(pattern, line):
        die("injected failure")


def jq(data, expr):
    out = subprocess.run(["jq", "-r", expr], input=json.dumps(data), capture_output=True, text=True)
    if out.returncode:
        die("jq: " + out.stderr)
    sys.stdout.write(out.stdout)


def options(args, valued, flags):
    opts, rest, i = {}, [], 0
    while i < len(args):
        a = args[i]
        key, eq, val = a.partition("=")
        if key in valued:
            if not eq:
                i += 1
                val = args[i]
            opts.setdefault(valued[key] + "s", []).append(val)
            opts[valued[key]] = val
        elif a in flags:
            opts[flags[a]] = True
        elif a.startswith("-o") and len(a) > 2 and "output" in valued.values():
            opts["output"] = a[2:]
        elif not a.startswith("-"):
            rest.append(a)
        i += 1
    return opts, rest


KINDS = {"deploy": "deployments", "deployment": "deployments", "deployments": "deployments",
         "po": "pods", "pod": "pods", "pods": "pods", "svc": "services", "service": "services",
         "services": "services", "ing": "ingresses", "ingress": "ingresses", "ingresses": "ingresses",
         "secret": "secrets", "secrets": "secrets"}
PREFIX = {"deployments": "deployment.apps", "services": "service", "pods": "pod",
          "ingresses": "ingress.networking.k8s.io"}


def kind_of(word):
    return KINDS.get(word.split(".")[0].lower()) or die("unsupported resource " + word)


def jsonpath(data, template):
    out = []
    for literal, expr in re.findall(r'([^{]+)|\{([^}]*)\}', template):
        if literal:
            out.append(literal)
        elif expr.startswith('"'):
            out.append(json.loads(expr))
        else:
            value = data
            for index, key in re.findall(r'\[(\d+)\]|\.((?:\\.|[^.\[\\])+)', expr):
                try:
                    value = value[int(index)] if index else value[key.replace("\\", "")]
                except (KeyError, IndexError, TypeError):
                    if index:
                        die("array index out of bounds")
                    value = ""
                    break
            out.append(value if isinstance(value, str) else json.dumps(value))
    return "".join(out)


def kubectl():
    opts, rest = options(argv, {
        "--context": "context", "--request-timeout": "timeout", "-n": "ns", "--namespace": "ns",
        "-o": "output", "--output": "output", "--as": "as", "-l": "selector", "--selector": "selector",
        "--timeout": "wait",
    }, {})
    if rest[:2] == ["config", "current-context"]:
        print(state["context"])
        return
    if opts.get("context") != "helios":
        violation("kubectl without --context helios")
    ns = opts.get("ns", "default")
    if rest[:1] == ["cluster-info"]:
        print("Kubernetes control plane is running")
    elif rest[:2] == ["auth", "can-i"] and len(rest) == 4:
        if opts.get("as") != SA:
            print("yes")
            return
        answer = state["can"].get(ns + " " + rest[2] + " " + rest[3], "no")
        print(answer)
        sys.exit(0 if answer == "yes" else 1)
    elif rest[:2] == ["rollout", "status"]:
        if not state["rollout_ok"]:
            die("timed out waiting for the condition")
        print('deployment "constant-learning" successfully rolled out')
    elif rest[:1] == ["get"] and len(rest) > 1:
        get(rest[1:], opts, ns)
    else:
        violation("kubectl verb outside the read-only set")


def get(words, opts, ns):
    output = opts.get("output", "")
    if "/" in words[0]:
        targets = [(kind_of(w.split("/", 1)[0]), [w.split("/", 1)[1]]) for w in words]
    else:
        targets = [(kind_of(k), words[1:]) for k in words[0].split(",")]
    found, single = [], len(targets) == 1 and len(targets[0][1]) == 1
    for kind, names in targets:
        if kind == "secrets":
            violation("reads Secrets")
        items = [i for i in state[kind] if i["metadata"]["namespace"] == ns]
        if "selector" in opts:
            key, _, value = opts["selector"].partition("=")
            items = [i for i in items if i["metadata"].get("labels", {}).get(key) == value]
        if names:
            items = [i for i in items if i["metadata"]["name"] in names]
            if len(items) != len(names):
                die("NotFound")
        found += [(kind, i) for i in items]
    obj = found[0][1] if single else {"apiVersion": "v1", "kind": "List", "items": [i for _, i in found]}
    if output == "json":
        print(json.dumps(obj))
    elif output == "name":
        for kind, i in found:
            print(PREFIX[kind] + "/" + i["metadata"]["name"])
    elif output.startswith("jsonpath="):
        sys.stdout.write(jsonpath(obj, output[len("jsonpath="):]))
    else:
        die("unsupported output " + output)


def gh():
    opts, rest = options(argv, {
        "--jq": "jq", "-q": "jq", "--json": "json", "-R": "repo", "--repo": "repo", "--job": "job",
        "--method": "method", "-X": "method", "-f": "field", "--raw-field": "field", "-F": "field",
        "--field": "field", "--input": "input",
    }, {"--paginate": "paginate", "--yaml": "yaml", "--log": "log", "--log-failed": "log"})
    method = opts.get("method", "")
    if (method and method != "GET") or "input" in opts or ("field" in opts and method != "GET"):
        violation("gh request that can write")

    def emit(data):
        if "jq" in opts:
            jq(data, opts["jq"])
        else:
            print(json.dumps(data))

    cmd = rest[:2]
    if cmd == ["workflow", "view"]:
        print("name: Olympus deploy")
    elif cmd == ["run", "view"] and len(rest) == 3:
        run = state["run_views"].get(rest[2]) or die("run not found")
        if opts.get("log"):
            print("Claim the approval\tstep\t" + LEAK)
            for entry in run["log"]:
                print("Claim the approval\tstep\t2026-12-31T10:00:00.0000000Z " + entry)
        else:
            emit({k: v for k, v in run.items() if k in opts.get("json", "").split(",")})
    elif rest[:1] == ["api"] and len(rest) == 2:
        path, _, query = rest[1].lstrip("/").partition("?")
        if path != "repos/HeliosPersonal/infrastructure-helios/actions/workflows/olympus-deploy.yml/runs":
            die("HTTP 404")
        params = dict(p.partition("=")[::2] for p in query.split("&") + opts.get("fields", []) if p)
        since = params.get("created", "").replace("%3E%3D", ">=").replace("%3A", ":")
        runs = [r for r in state["runs"] if not since.startswith(">=") or r["created_at"] >= since[2:]]
        # two runs per page, so that a second run can sit on a later page
        pages = [runs[i:i + 2] for i in range(0, len(runs), 2)] or [[]]
        for page in pages if opts.get("paginate") else pages[:1]:
            emit({"total_count": len(runs), "workflow_runs": page})
    else:
        violation("gh command outside the read-only set")


def curl():
    for a in argv:
        if a.startswith(("--data", "--form", "--upload-file", "--request")) or a in ("-X", "-d", "-F", "-T"):
            violation("curl request that can write")
    urls = [a for a in argv if a.startswith("http")]
    if urls != ["https://constant-learning.devoverflow.org/api/telegram/health"]:
        violation("curl to an unexpected url")
    code = state["health_code"]
    if code == 0:
        if "-w" in argv:
            sys.stdout.write("000")
        die("TLS connect error", 35)
    if code >= 400 and any(a.startswith("-") and not a.startswith("--") and "f" in a for a in argv):
        die("The requested URL returned error", 22)
    body = json.dumps(state["health"])
    if "-o" in argv:
        with open(argv[argv.index("-o") + 1], "w") as f:
            f.write(body)
    else:
        print(body)
    if "-w" in argv:
        sys.stdout.write(str(code))


{"kubectl": kubectl, "gh": gh, "curl": curl, "sleep": lambda: None}[tool]()
FAKE
# the real interpreter without site packages: the fakes start hundreds of times
{ printf '#!%s -S\n' "$(python3 -c 'import sys; print(sys.executable)')"; tail -n +2 "$scratch/bin/fake"; } > "$scratch/bin/fake.tmp" &&
    mv "$scratch/bin/fake.tmp" "$scratch/bin/fake" && chmod +x "$scratch/bin/fake"
for tool in kubectl gh curl sleep; do ln -s fake "$scratch/bin/$tool"; done

# --- the constant-learning clone -------------------------------------------------------------

cl=$scratch/cl
cl_git() { git -C "$cl" -c user.name=t -c user.email=t@example.invalid -c commit.gpgsign=false -c core.hooksPath=/dev/null "$@"; }
git init -q "$cl"
cl_git commit -q --allow-empty -m old
OLD_COMMIT=$(cl_git rev-parse HEAD)
cl_git commit -q --allow-empty -m new
NEW_COMMIT=$(cl_git rev-parse HEAD)

# --- fixtures --------------------------------------------------------------------------------

base_state=$scratch/base.json
jq -n --arg leak "$LEAK" --arg image "$image" --arg old "$OLD_DIGEST" --arg oc "$OLD_COMMIT" '
  def meta($n): {metadata: {name: $n, namespace: "apps-production", resourceVersion: "1"}};
  {
    context: "helios", fail: [], rollout_ok: true, health_code: 200, health: {status: "healthy", detail: $leak},
    can: {"apps-production patch deployment/constant-learning": "yes"},
    deployments: [
      (meta("constant-learning") * {metadata: {uid: "uid-cl-0001", generation: 7,
         labels: {app: "constant-learning"},
         annotations: {"constant-learning.github.io/commit": $oc, "constant-learning.github.io/run-number": "42",
           "kubectl.kubernetes.io/last-applied-configuration": $leak}},
       spec: {replicas: 1, strategy: {type: "Recreate"}, template: {spec: {containers: [
         {name: "constant-learning", image: ($image + "@" + $old), env: [{name: "TOKEN", value: $leak}]}]}}}}),
      (meta("overflow-api") * {spec: {replicas: 1, template: {spec: {containers: [{name: "a", image: "a:1",
         env: [{name: "TOKEN", value: $leak}]}]}}}}),
      (meta("overflow-web") * {spec: {replicas: 2}})],
    pods: [meta("constant-learning-abc") * {metadata: {labels: {app: "constant-learning"}},
      status: {containerStatuses: [{name: "constant-learning", ready: true, imageID: ($image + "@" + $old)}]}}],
    services: [(meta("constant-learning") * {spec: {ports: [{port: 8888}]}}),
      (meta("overflow-api") * {spec: {ports: [{port: 80}]}})],
    ingresses: [(meta("constant-learning") * {spec: {rules: [{host: "constant-learning.devoverflow.org"}]}}),
      (meta("overflow-web") * {spec: {rules: [{host: "overflow.example.invalid"}]}})],
    runs: [], run_views: {}
  }' > "$base_state" || { echo 'bad fixture' >&2; exit 1; }

# GitHub after the one real dispatch and N1-N3.
runs_filter='
  def title($id): "olympus-deploy constant-learning-production " + $id;
  def jobs: [{name: "Claim the approval", conclusion: "failure", steps: [
      {name: "Validate inputs", conclusion: "success"}, {name: "Check the manifests", conclusion: "success"},
      {name: "Read the live digest", conclusion: "success"}, {name: "Claim the approval", conclusion: "failure"}]},
    {name: "Deploy the approved digest", conclusion: "skipped", steps: []}];
  def denied($id; $at; $reason): {conclusion: "failure", status: "completed", displayTitle: title($id), createdAt: $at,
    jobs: jobs, log: ["GUARD DENY reason=" + $reason]};
  def run($n; $who; $at; $conclusion): {id: $n, status: "completed", conclusion: $conclusion, created_at: $at,
    display_title: title($approval), triggering_actor: {login: $who}};
  .run_views = {"101": denied($zero; "2026-12-31T09:00:00Z"; "approval_not_found"),
    "103": denied($approval; "2026-12-31T11:00:00Z"; "digest_mismatch"),
    "104": denied($approval; "2026-12-31T11:05:00Z"; "approval_consumed")} |
  .runs = [run(104; "owner"; "2026-12-31T11:05:00Z"; "failure"), run(103; "owner"; "2026-12-31T11:00:00Z"; "failure"),
    run(102; "olympus-delivery[bot]"; "2026-12-31T10:00:05Z"; "success"),
    (run(101; "owner"; "2026-12-31T09:00:00Z"; "failure") | .display_title = title($zero))] |
  .runs[2].updated_at = "2026-12-31T10:05:00Z"'
# The cluster after the real deployment.
deployed_filter='
  .deployments[0].metadata.generation = 8 |
  .deployments[0].metadata.annotations["constant-learning.github.io/commit"] = $commit |
  .deployments[0].spec.template.spec.containers[0].image = ($image + "@" + $new) |
  .pods[0].status.containerStatuses[0].imageID = ($image + "@" + $new)'
world() {
    jq --arg image "$image" --arg new "$NEW_DIGEST" --arg commit "$NEW_COMMIT" \
        --arg approval "$APPROVAL_ID" --arg zero "$ZERO_ID" "$1" "$2"
}
world "$runs_filter" "$base_state" > "$scratch/runs.json" || { echo 'bad fixture' >&2; exit 1; }
cp "$scratch/runs.json" "$base_state"
world "$deployed_filter" "$base_state" > "$scratch/deployed.json" || { echo 'bad fixture' >&2; exit 1; }

# The owner's inputs.
inputs0=$scratch/inputs-owner
mkdir -p "$inputs0" "$scratch/setup/log"
jq -n --arg leak "$LEAK" --arg digest "$NEW_DIGEST" --arg commit "$NEW_COMMIT" --arg rev "$REV" '
  {candidate: {id: "cand-1", target: "constant-learning-production", state: "complete", image_digest: $digest,
    source_sha: $commit, verification_revision: $rev, verdict: {qualified: true, reasons: []},
    implementation_commit_sha: ("a" * 40), qa_commit_sha: ("b" * 40),
    smoke: {image_digest: $digest, result: "passed", health_status: 200, cleanup: "removed"}, note: $leak}}' \
    > "$inputs0/candidate.json"
printf '%s|2026-12-31T10:00:00Z|approved|constant-learning-production|%s|%s|%s|%s\n' \
    "$APPROVAL_ID" "$NEW_DIGEST" "$NEW_COMMIT" "$REV" "$OP_KEY" > "$inputs0/approval.tsv"
printf '%s|deploy|confirmed|2026-12-31T10:00:00Z|2026-12-31T10:05:00Z\n' "$OP_KEY" > "$inputs0/operation.tsv"
jq -n --arg leak "$LEAK" --arg digest "$NEW_DIGEST" '{observation: {id: "0b5e0000-0000-4000-8000-000000000001",
    status: "healthy", status_reason: null, generation: 8, image_digest: $digest,
    rollout_completed_at: "2026-12-31T10:05:00Z", window_start: "2026-12-31T10:05:00Z",
    started_at: "2026-12-31T10:05:20Z", ends_at: "2026-12-31T10:35:00Z", closed_at: "2026-12-31T10:36:00Z",
    samples: {generation: 6, restarts: 6, error_ratio: 29}, newest_sample_at: "2026-12-31T10:34:00Z",
    finding_id: null, incident_task_id: null, note: $leak}}' > "$inputs0/observation.json"

# T14's cl_after, recorded by T14's own snapshot code.
env -i PATH="$scratch/bin:$PATH" HOME="$scratch/home" FAKE_STATE="$base_state" FAKE_LOG="$scratch/setup/log" \
    T14_LIVE_AUTHORIZED=1 T14_INPUT_DIR="$scratch/setup/t14" T14_EVIDENCE_FILE="$scratch/setup/t14.md" \
    "$live/t14-verify.sh" preflight >/dev/null 2>&1
cp "$scratch/setup/t14/cl_before" "$inputs0/t14_cl_after" || { echo 'bad fixture: no T14 baseline' >&2; exit 1; }

# --- harness ---------------------------------------------------------------------------------

t14_evidence() {
    printf '%s\n' '# T14 production readiness evidence' '' \
        'A missing, skipped or failed check is `NO-GO`.' '' \
        '| Role | `GO` or `NO-GO` | Date | Evidence file |' '| --- | --- | --- | --- |' \
        "| Owner | $1 | 2026-12-30 | t14-2026-12-30.md |" \
        "| Independent permissions reviewer | $2 | 2026-12-30 | t14-2026-12-30.md |"
}

# fresh_from <inputs dir> <state file>
fresh_from() {
    # a case with several scenarios checks each one before the next replaces it
    [[ ! -d "$scratch/run" ]] || invariants
    rm -rf -- "${scratch:?}/run"
    mkdir -p "$scratch/run/log"
    cp -R "$1" "$scratch/run/input"
    cp "$2" "$scratch/run/state.json"
    t14_evidence GO GO > "$scratch/run/t14.md"
    : > "$scratch/run/all-output"
    [[ ! -e "$scratch/run/input/cl_before_at" ]] || printf '2026-12-31T08:00:00Z\n' > "$scratch/run/input/cl_before_at"
}
# Stages: the script's own earlier phases record their baselines, as in the runbook.
# at_r0: before R0. at_r1: R0 passed. at_r3: N1 judged and deployed. at_r4: "after" passed.
at_r0() { fresh_from "$inputs0" "$base_state"; }
at_r1() { fresh_from "$scratch/stage-r1" "$base_state"; }
at_r3() { fresh_from "$scratch/stage-r3" "$scratch/deployed.json"; }
at_r4() { fresh_from "$scratch/stage-r4" "$scratch/deployed.json"; }

state() { jq --arg leak "$LEAK" --arg image "$image" "$1" "$scratch/run/state.json" > "$scratch/run/state.tmp" &&
    mv "$scratch/run/state.tmp" "$scratch/run/state.json" || broken "state $1"; }
input() { jq "$2" "$scratch/run/input/$1" > "$scratch/run/input.tmp" && mv "$scratch/run/input.tmp" "$scratch/run/input/$1" || broken "input $1"; }
# field <tsv file> <column> <value>
field() {
    awk -F '|' -v OFS='|' -v c="$2" -v v="$3" '{$c = v; print}' "$scratch/run/input/$1" > "$scratch/run/input.tmp" &&
        mv "$scratch/run/input.tmp" "$scratch/run/input/$1" || broken "field $1"
}
twice() {
    cat "$scratch/run/input/$1" "$scratch/run/input/$1" > "$scratch/run/input.tmp" &&
        mv "$scratch/run/input.tmp" "$scratch/run/input/$1" || broken "twice $1"
}

broken() { printf '  %s\n' "$1" >&2; case_failed=1; }

# run <phase> [VAR=value ...]; sets rc and out
run() {
    local phase=$1
    shift
    rc=0
    out=$(env -i PATH="$scratch/bin:$PATH" HOME="$scratch/home" KUBECONFIG=/dev/null GH_CONFIG_DIR="$scratch/home" \
        GIT_CONFIG_NOSYSTEM=1 FAKE_STATE="$scratch/run/state.json" FAKE_LOG="$scratch/run/log" \
        T15_LIVE_AUTHORIZED=1 T15_INPUT_DIR="$scratch/run/input" T15_EVIDENCE_FILE="$scratch/run/evidence.md" \
        T15_T14_EVIDENCE="$scratch/run/t14.md" T15_CL_DIR="$cl" DIGEST="$NEW_DIGEST" SHA="$NEW_COMMIT" \
        PUBLIC_HOST=constant-learning.devoverflow.org "$@" "$live/t15-verify.sh" "$phase" 2>&1) || rc=$?
    printf '%s\n' "$out" >> "$scratch/run/all-output"
}
negative() { run negative T15_N1_RUN=101 T15_N2_RUN=103 T15_N3_RUN=104 "$@"; }

show() { printf 'got exit %s: %s' "$rc" "$(head -c 600 <<<"$out")"; }
has() { grep -Eq -- "$1" <<<"$out"; }
passes() {
    local name
    [[ $rc == 0 ]] || broken "expected exit 0, $(show)"
    for name in "$@"; do
        has "^PASS $name( |\$)" || broken "expected PASS $name, $(show)"
        grep -Eq "^PASS $name( |\$)" "$scratch/run/evidence.md" 2>/dev/null || broken "evidence file has no PASS $name"
    done
    ! has '^(FAIL|SKIP|SKIPPED|MISMATCH)' || broken "unexpected non-PASS line, $(show)"
}
fails() {
    local name
    [[ $rc == 1 ]] || broken "expected exit 1 with FAIL $*, $(show)"
    for name in "$@"; do
        has "^FAIL $name( |\$)" || broken "expected FAIL $name, $(show)"
        ! has "^PASS $name( |\$)" || broken "false PASS $name, $(show)"
    done
}
# a failed "after" also tells the operator to stop
mismatch() {
    fails "$@"
    has '^MISMATCH ' || broken "expected a MISMATCH line, $(show)"
    grep -q '^MISMATCH ' "$scratch/run/evidence.md" 2>/dev/null || broken 'evidence file has no MISMATCH line'
}
skipped() {
    [[ $rc == 3 ]] && has '^SKIP live: ' && ! has '^PASS ' || broken "expected SKIP and exit 3, $(show)"
}
# no write was attempted and no secret value was printed or stored
invariants() {
    if [[ -s "$scratch/run/log/violations" ]]; then
        broken "read-only violation: $(head -3 "$scratch/run/log/violations")"
    fi
    if grep -rqs -- "$LEAK" "$scratch/run/all-output" "$scratch/run/evidence.md" "$scratch/run/input/cl_before"; then
        broken 'a secret value reached the output, the evidence or cl_before'
    fi
}

# --- usage and gates -------------------------------------------------------------------------

skip_without_helios_context() {
    local phase
    at_r0
    state '.context = "other"'
    for phase in before negative after observe; do
        run "$phase"
        [[ $rc == 3 && "$out" == 'SKIP live: kubectl context helios not selected' ]] ||
            broken "$phase: expected exit 3 and the context SKIP line, $(show)"
    done
    ! grep -Evq '^kubectl config current-context$' "$scratch/run/log/calls" 2>/dev/null ||
        broken 'a live read was made without the helios context'
}
skip_without_authorization() {
    local phase
    at_r0
    for phase in before negative after observe; do
        run "$phase" T15_LIVE_AUTHORIZED=
        skipped
    done
}
unknown_phase_is_usage_error() {
    local phase
    at_r0
    for phase in '' deploy rollback approve; do
        run "$phase"
        [[ $rc == 2 ]] && ! has '^PASS ' || broken "phase '$phase': expected exit 2, $(show)"
    done
}

# --- R0 --------------------------------------------------------------------------------------

before_passes() {
    at_r0
    run before
    passes readiness_go baseline_matches_t14 candidate_ready
    cmp -s "$scratch/run/input/cl_before" "$scratch/run/input/t14_cl_after" || broken 'cl_before was not recorded'
    grep -Eqx '[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z' "$scratch/run/input/cl_before_at" 2>/dev/null ||
        broken 'cl_before_at was not recorded'
    printf '2026-12-31T08:00:00Z\n' > "$scratch/run/input/cl_before_at"
    run before
    grep -qx 2026-12-31T08:00:00Z "$scratch/run/input/cl_before_at" || broken 'a rerun moved cl_before_at'
}
missing_go_fails() {
    local pair
    for pair in 'GO:' ':GO' 'NO-GO:GO' 'GO:NO-GO' ':' 'NOT GO:GO'; do
        at_r0
        t14_evidence "${pair%:*}" "${pair#*:}" > "$scratch/run/t14.md"
        run before
        fails readiness_go
    done
    at_r0
    printf '| Owner | GO | | |\n| Owner | GO | | |\n' > "$scratch/run/t14.md"
    run before
    fails readiness_go
    at_r0
    rm "$scratch/run/t14.md"
    run before
    fails readiness_go
    at_r0
    cp "$live/../evidence/t14-TEMPLATE.md" "$scratch/run/t14.md"
    run before
    fails readiness_go
}
release_identity_rights_fail() {
    local change
    for change in '.can = {}' '.can["apps-production delete deployment/constant-learning"] = "yes"' \
        '.fail = ["can-i patch"]' '.fail = ["can-i delete"]'; do
        at_r0
        state "$change"
        run before
        fails readiness_go
    done
}
baseline_drift_fails() {
    local change
    for change in '.deployments[0].metadata.generation = 8' '.deployments[0].spec.replicas = 2' \
        '.services[0].spec.ports[0].port = 9999' '.ingresses[0].spec.rules[0].host = "x.invalid"' \
        '.pods[0].status.containerStatuses[0].imageID = ($image + "@sha256:" + ("9" * 64))' \
        '.deployments[0].metadata.annotations["constant-learning.github.io/run-number"] = "43"'; do
        at_r0
        state "$change"
        run before
        fails baseline_matches_t14
    done
}
baseline_missing_or_unreadable_fails() {
    local read
    at_r0
    rm "$scratch/run/input/t14_cl_after"
    run before
    fails baseline_matches_t14
    at_r0
    : > "$scratch/run/input/t14_cl_after"
    run before
    fails baseline_matches_t14
    for read in 'get .*deploy' 'get .*pods?( |$)' 'get (.*[ ,])?(svc|services?)([ ,/.]|$)' 'get (.*[ ,])?(ing|ingress(es)?)([ ,/.]|$)'; do
        at_r0
        state ".fail = [\"$read\"]"
        run before
        fails baseline_matches_t14
    done
    at_r0
    state '.pods = []'
    run before
    fails baseline_matches_t14
}
candidate_not_ready_fails() {
    local change
    for change in '.candidate.state = "pending"' '.candidate.state = "superseded"' '.candidate.verdict.qualified = false' \
        '.candidate.verdict.qualified = "true"' 'del(.candidate.verdict)' '.candidate.verification_revision = null' \
        '.candidate.image_digest = ("sha256:" + ("4" * 64))' '.candidate.source_sha = ("c" * 40)' \
        '.candidate.target = "other"' '.candidate.smoke = null' '.candidate.smoke.result = "failed"' \
        '.candidate.smoke.image_digest = ("sha256:" + ("4" * 64))' '.candidate.qa_commit_sha = null' '{}'; do
        at_r0
        input candidate.json "$change"
        run before
        fails candidate_ready
    done
    at_r0
    : > "$scratch/run/input/candidate.json"
    run before
    fails candidate_ready
    at_r0
    rm "$scratch/run/input/candidate.json"
    run before
    fails candidate_ready
}
candidate_bad_digest_or_sha_fails() {
    at_r0
    run before DIGEST=
    fails candidate_ready
    at_r0
    run before DIGEST="$OTHER_DIGEST"
    fails candidate_ready
    # the candidate is the digest that is already live
    at_r0
    input candidate.json ".candidate.image_digest = \"$OLD_DIGEST\" | .candidate.smoke.image_digest = \"$OLD_DIGEST\""
    run before DIGEST="$OLD_DIGEST"
    fails candidate_ready
    # the source commit is not in the constant-learning clone
    at_r0
    input candidate.json '.candidate.source_sha = ("d" * 40)'
    run before SHA=dddddddddddddddddddddddddddddddddddddddd
    fails candidate_ready
    at_r0
    run before SHA=
    fails candidate_ready
}

# --- R1 and R4 -------------------------------------------------------------------------------

missing_approval_denied_before_deploy() {
    local name
    at_r1
    run negative T15_N1_RUN=101
    [[ $rc == 0 ]] || broken "R1 with a denied N1 exits 0, $(show)"
    has '^PASS deny_missing_approval( |$)' || broken "expected PASS deny_missing_approval, $(show)"
    for name in deny_digest_mismatch deny_consumed_approval; do
        has "^SKIPPED $name( |\$)" || broken "expected SKIPPED $name, $(show)"
    done
    ! has '^(FAIL|PASS deny_(digest_mismatch|consumed_approval))' || broken "N2 or N3 judged at R1, $(show)"
}
n2_and_n3_before_after_are_not_skipped_or_passed() {
    at_r1
    negative
    fails deny_digest_mismatch deny_consumed_approval
}
only_n1_after_deploy_fails() {
    # cl_after exists, so N2 and N3 are due
    at_r4
    [[ -s "$scratch/run/input/cl_after" ]] || broken 'a passing after did not record cl_after'
    run negative T15_N1_RUN=101
    fails deny_digest_mismatch deny_consumed_approval
    ! has '^SKIPPED ' || broken "N2 or N3 skipped after the deployment, $(show)"
}
n1_older_than_the_baseline_fails() {
    local change
    for change in '.run_views["101"].createdAt = "2026-12-31T07:59:59Z"' 'del(.run_views["101"].createdAt)' \
        '.run_views["101"].createdAt = ""'; do
        n1_fails "$change"
    done
    at_r1
    rm -f -- "$scratch/run/input/cl_before_at"
    run negative T15_N1_RUN=101
    fails deny_missing_approval
    at_r1
    state '.run_views["101"].createdAt = "2026-12-31T08:00:00Z"'
    run negative T15_N1_RUN=101
    has '^PASS deny_missing_approval( |$)' || broken "a run created at cl_before_at is in time, $(show)"
}
negative_passes_after_deploy() {
    at_r4
    negative
    passes deny_missing_approval deny_digest_mismatch deny_consumed_approval
}
negative_without_run_ids_fails() {
    at_r4
    run negative
    fails deny_missing_approval deny_digest_mismatch deny_consumed_approval
}
# n1_fails <state change>: judged at R1
n1_fails() {
    at_r1
    state "$1"
    run negative T15_N1_RUN=101
    fails deny_missing_approval
}
guard_success_on_missing_fails() {
    local change
    for change in '.run_views["101"].conclusion = "success"' '.run_views["101"].conclusion = ""' \
        '.run_views["101"].jobs = []' '.run_views["101"].jobs[0].conclusion = "success"' \
        '.run_views["101"].jobs[1].conclusion = "success"' '.run_views["101"].jobs[1].conclusion = "failure"' \
        '.run_views["101"].jobs += [{name: "Extra", conclusion: "success", steps: []}]' \
        '.run_views["101"].jobs[0].steps[3].conclusion = "skipped"' '.run_views["101"].log = []' \
        '.run_views["101"].log = ["GUARD DENY reason=olympus_unreachable"]' \
        '.run_views["101"].displayTitle = "olympus-deploy constant-learning-production 7"' \
        'del(.run_views["101"])' '.fail = ["run view"]' '.fail = ["run view .*--log"]'; do
        n1_fails "$change"
    done
}
denial_with_changed_production_fails() {
    local change
    for change in '.deployments[0].metadata.generation = 8' \
        '.deployments[0].spec.template.spec.containers[0].image = ($image + "@sha256:" + ("2" * 64))' \
        '.fail = ["get .*deploy"]'; do
        n1_fails "$change"
    done
}
# late_fails <check> <state change>: judged at R4
late_fails() {
    at_r4
    state "$2"
    negative
    fails "$1"
}
digest_mismatch_not_denied_fails() {
    local change
    for change in '.run_views["103"].conclusion = "success"' '.run_views["103"].jobs[1].conclusion = "success"' \
        '.run_views["103"].log = []' '.run_views["103"].log = ["GUARD DENY reason=unexpected_response"]' \
        '.run_views["103"].log = ["GUARD DENY reason=approval_consumed"]' \
        '.run_views["103"].log = ["GUARD DENY reason=candidate_superseded"]' \
        'del(.run_views["103"])'; do
        late_fails deny_digest_mismatch "$change"
    done
    at_r4
    run negative T15_N1_RUN=101 T15_N2_RUN=104 T15_N3_RUN=104
    [[ $rc == 1 ]] || broken "one run cannot be both N2 and N3, $(show)"
}
consumed_approval_not_denied_fails() {
    local change
    for change in '.run_views["104"].conclusion = "success"' '.run_views["104"].jobs[0].conclusion = "success"' \
        '.run_views["104"].log = []' 'del(.run_views["104"])' \
        '.run_views["104"].displayTitle = "olympus-deploy constant-learning-production 00000000-0000-0000-0000-000000000000"'; do
        late_fails deny_consumed_approval "$change"
    done
}
another_rejecting_reason_is_recorded() {
    at_r4
    state '.run_views["104"].log = ["GUARD DENY reason=candidate_superseded"]'
    negative
    passes deny_consumed_approval
    grep -q candidate_superseded "$scratch/run/evidence.md" 2>/dev/null || broken 'the actual reason is not recorded'
}
replay_changes_generation_fails() {
    at_r4
    state '.deployments[0].metadata.generation = 9'
    negative
    fails deny_digest_mismatch deny_consumed_approval
    at_r4
    state '.deployments[0].spec.template.spec.containers[0].image = ($image + "@sha256:" + ("4" * 64))'
    negative
    fails deny_digest_mismatch deny_consumed_approval
}
n1_not_judged_before_deploy_fails() {
    # after the deployment, "production unchanged" can no longer be observed for N1
    fresh_from "$inputs0" "$scratch/deployed.json"
    negative
    fails deny_missing_approval
}

# --- R2 and R3 -------------------------------------------------------------------------------

after_passes() {
    at_r3
    run after
    passes approval_row single_dispatch workload_reports_digest only_target_changed operation_confirmed
    grep -Eq '(^|[^0-9])102([^0-9]|$)' "$scratch/run/evidence.md" 2>/dev/null || broken 'the workflow run id is not recorded'
}
after_again_after_negatives_passes() {
    # the reviewer re-runs "after" once N2 and N3 exist
    at_r4
    run after
    passes single_dispatch workload_reports_digest
}
digest_not_in_approval_fails() {
    local column
    for column in 3:pending 3:rejected 4:other "5:$OTHER_DIGEST" "6:$OLD_COMMIT" 7:rev-8; do
        at_r3
        field approval.tsv "${column%%:*}" "${column#*:}"
        run after
        mismatch approval_row
    done
}
approval_missing_or_duplicated_fails() {
    at_r3
    rm "$scratch/run/input/approval.tsv"
    run after
    fails approval_row single_dispatch
    at_r3
    : > "$scratch/run/input/approval.tsv"
    run after
    fails approval_row single_dispatch
    at_r3
    twice approval.tsv
    run after
    fails approval_row
}
# runs_fail <state change>
runs_fail() {
    at_r3
    state "$1"
    run after
    mismatch single_dispatch
}
two_runs_fail() {
    # the second run sits on a later page, in either conclusion
    runs_fail '.runs += [.runs[2] | .id = 105]'
    runs_fail '.runs += [.runs[2] | .id = 105 | .conclusion = "failure"]'
}
no_run_or_wrong_run_fails() {
    local change
    for change in '.runs = []' '.runs |= map(select(.id != 102))' '.runs[2].conclusion = "failure"' \
        '.runs[2].triggering_actor.login = "owner"' \
        '.runs[2].display_title = "olympus-deploy constant-learning-production x"' \
        '.runs[2].created_at = "2026-12-30T00:00:00Z"' '.runs[0].conclusion = "success"' \
        '.fail = ["workflows/olympus-deploy.yml/runs"]'; do
        runs_fail "$change"
    done
}
# pending: the real run has not completed, so nothing is decided yet
pending() {
    [[ $rc == 1 ]] || broken "expected exit 1 while the run is not completed, $(show)"
    has '^(FAIL|PENDING|SKIPPED) single_dispatch( |$)' || broken "single_dispatch is not reported, $(show)"
    ! has '^PASS single_dispatch( |$)' || broken "false PASS single_dispatch, $(show)"
    ! has '^MISMATCH' && ! grep -q '^MISMATCH' "$scratch/run/evidence.md" 2>/dev/null ||
        broken "MISMATCH while the run is not completed, $(show)"
    [[ ! -e "$scratch/run/input/cl_after" ]] || broken 'cl_after was recorded before the run completed'
}
in_progress_run_is_not_a_mismatch() {
    local status
    for status in queued in_progress; do
        # the rollout has not happened yet
        fresh_from "$scratch/stage-r3" "$scratch/base.json"
        state ".runs[2].status = \"$status\" | .runs[2].conclusion = null"
        field operation.tsv 3 dispatched
        run after
        pending
        ! has '^PASS (workload_reports_digest|operation_confirmed)( |$)' || broken "false PASS, $(show)"
        # the cluster already shows the new digest
        at_r3
        state ".runs[2].status = \"$status\" | .runs[2].conclusion = null"
        run after
        pending
    done
}
# recorded_health <jq change>: this host cannot connect; another host recorded the response
recorded_health() {
    at_r3
    state '.health_code = 0'
    jq -n --arg leak "$LEAK" '{observed_at: "2026-12-31T10:05:30Z",
      url: "https://constant-learning.devoverflow.org/api/telegram/health", http_status: 200,
      body: {status: "healthy", detail: $leak}}' > "$scratch/run/input/health_recorded.json"
    input health_recorded.json "$1"
}
recorded_health_from_another_host_passes() {
    recorded_health .
    run after
    passes workload_reports_digest
    grep -q health_recorded.json "$scratch/run/evidence.md" 2>/dev/null || broken 'the evidence does not name the recorded response'
}
missing_stale_or_unhealthy_record_fails() {
    local change
    at_r3
    state '.health_code = 0'
    run after
    fails workload_reports_digest
    recorded_health .
    : > "$scratch/run/input/health_recorded.json"
    run after
    fails workload_reports_digest
    for change in '.observed_at = "2026-12-31T10:04:59Z"' 'del(.observed_at)' '.observed_at = "today"' \
        '.body.status = "degraded"' 'del(.body)' '.http_status = 503' 'del(.http_status)' \
        '.url = "https://other.example.invalid/api/telegram/health"'; do
        recorded_health "$change"
        run after
        fails workload_reports_digest
    done
}
recorded_health_does_not_override_a_reachable_host() {
    local change
    for change in '.health_code = 503' '.health.status = "degraded"'; do
        recorded_health .
        state ".health_code = 200 | $change"
        run after
        mismatch workload_reports_digest
    done
}
# workload_fails <state change>
workload_fails() {
    at_r3
    state "$1"
    run after
    mismatch workload_reports_digest
}
imageid_mismatch_fails() {
    local change
    for change in '.pods[0].status.containerStatuses[0].imageID = ($image + "@sha256:" + ("4" * 64))' \
        '.pods[0].status.containerStatuses[0].imageID = ""' '.pods[0].status.containerStatuses[0].ready = false' \
        '.pods = []' '.fail = ["get .*pods?( |$)"]' \
        '.pods += [.pods[0] | .metadata.name = "second" | .status.containerStatuses[0].imageID = ($image + "@sha256:" + ("3" * 64))]' \
        '.deployments[0].spec.template.spec.containers[0].image = ($image + "@sha256:" + ("4" * 64))' \
        '.deployments[0].spec.template.spec.containers[0].image = ($image + ":latest")'; do
        workload_fails "$change"
    done
}
wrong_generation_rollout_or_health_fails() {
    local change
    for change in '.deployments[0].metadata.generation = 7' '.deployments[0].metadata.generation = 9' \
        '.rollout_ok = false' '.health.status = "degraded"' '.health = {}' '.health_code = 503' \
        '.fail = ["^curl"]' '.fail = ["get .*deploy"]'; do
        workload_fails "$change"
    done
}
neighbor_change_fails() {
    local change
    for change in '.deployments[1].spec.replicas = 0' '.deployments[2].spec.replicas = 3' \
        '.services[1].spec.ports[0].port = 81' '.ingresses[1].spec.rules[0].host = "x.invalid"' \
        'del(.deployments[1])' '.services += [.services[1] | .metadata.name = "new"]' \
        '.fail = ["get (.*[ ,])?(svc|services?)([ ,/.]|$)"]' '.fail = ["get (.*[ ,])?(ing|ingress(es)?)([ ,/.]|$)"]'; do
        at_r3
        state "$change"
        run after
        mismatch only_target_changed
    done
}
neighbor_status_change_passes() {
    at_r3
    state '.deployments[1].metadata.resourceVersion = "99" | .deployments[1].status = {readyReplicas: 1}'
    run after
    passes only_target_changed
}
after_without_baseline_fails() {
    # R0 never ran, so there is no cl_before to compare with
    fresh_from "$inputs0" "$scratch/deployed.json"
    run after
    fails only_target_changed workload_reports_digest
}
operation_not_confirmed_fails() {
    local column
    for column in 1:other-key 2:rollback 3:reserved 3:dispatched 3:uncertain 3:failed; do
        at_r3
        field operation.tsv "${column%%:*}" "${column#*:}"
        run after
        mismatch operation_confirmed
    done
    at_r3
    : > "$scratch/run/input/operation.tsv"
    run after
    fails operation_confirmed
    at_r3
    rm "$scratch/run/input/operation.tsv"
    run after
    fails operation_confirmed
    at_r3
    twice operation.tsv
    run after
    fails operation_confirmed
}
mismatch_emits_stop_and_no_write() {
    at_r3
    state '.pods[0].status.containerStatuses[0].imageID = ($image + "@sha256:" + ("4" * 64))'
    run after
    mismatch workload_reports_digest
    [[ ! -s "$scratch/run/log/violations" ]] || broken 'a write followed the mismatch'
}

# --- R5 --------------------------------------------------------------------------------------

observe_passes() {
    at_r4
    run observe
    passes observation_started_automatically observation_bound_to_generation observation_window_closed
    grep -q 0b5e0000-0000-4000-8000-000000000001 "$scratch/run/evidence.md" 2>/dev/null || broken 'observation id not recorded'
    grep -q healthy "$scratch/run/evidence.md" 2>/dev/null || broken 'verdict not recorded'
    # exactly 60 s is in time
    at_r4
    input observation.json '.observation.started_at = "2026-12-31T10:06:00Z"'
    run observe
    passes observation_started_automatically
    at_r4
    input observation.json '.observation.status = "finding" | .observation.finding_id = "f-1"'
    run observe
    passes observation_window_closed
}
# observe_fails <check> <jq change of observation.json>
observe_fails() {
    at_r4
    input observation.json "$2"
    run observe
    fails "$1"
}
observation_absent_fails() {
    local change
    for change in '.observation = null' '{}'; do
        at_r4
        input observation.json "$change"
        run observe
        fails observation_started_automatically observation_bound_to_generation observation_window_closed
    done
    at_r4
    rm "$scratch/run/input/observation.json"
    run observe
    fails observation_started_automatically observation_bound_to_generation observation_window_closed
    at_r4
    : > "$scratch/run/input/observation.json"
    run observe
    fails observation_started_automatically observation_bound_to_generation observation_window_closed
}
late_or_undated_start_fails() {
    local change
    for change in '.observation.started_at = "2026-12-31T10:06:01Z"' '.observation.started_at = null' \
        'del(.observation.rollout_completed_at)' '.observation.status_reason = "late_start"'; do
        observe_fails observation_started_automatically "$change"
    done
}
observation_other_generation_fails() {
    local change
    for change in '.observation.generation = 7' '.observation.generation = 9' 'del(.observation.generation)' \
        '.observation.image_digest = ("sha256:" + ("4" * 64))'; do
        observe_fails observation_bound_to_generation "$change"
    done
    at_r4
    state '.deployments[0].metadata.generation = 9'
    run observe
    fails observation_bound_to_generation
    at_r4
    state '.fail = ["get .*deploy"]'
    run observe
    fails observation_bound_to_generation
}
observation_not_closed_fails() {
    local change
    for change in '.observation.status = "observing" | .observation.closed_at = null' \
        '.observation.status = "unknown"' '.observation.status = "ok"' 'del(.observation.status)' \
        '.observation.closed_at = null' '.observation.closed_at = "2026-12-31T10:34:59Z"' \
        '.observation.ends_at = "2026-12-31T10:10:00Z"' '.observation.status = "finding"' \
        '.observation.samples = {generation: 0, restarts: 0, error_ratio: 0}'; do
        observe_fails observation_window_closed "$change"
    done
}

# --- static ----------------------------------------------------------------------------------

script_never_calls_set_image_or_rollout_undo() {
    local code
    [[ -s "$live/t15-verify.sh" ]] || { broken 't15-verify.sh does not exist'; return; }
    code=$(grep -Ev '^[[:space:]]*#' "$live/t15-verify.sh")
    ! grep -En 'set[[:space:]]+image|rollout[[:space:]]+(undo|restart|pause|resume)|workflow[[:space:]]+run|run[[:space:]]+(rerun|cancel)|(--method|-X)[[:space:]=]*(POST|PUT|PATCH|DELETE)|(^|[^[:alnum:]_-])(k|kn|kubectl)[[:space:]][^|;#]*[[:space:]](apply|replace|annotate|label|scale|edit|exec|cp)([[:space:]]|$)|/(decision|revoke)|psql|infisical[[:space:]]+secrets' <<<"$code" >&2 ||
        broken 'the script names a write or a credential read'
}
template_has_the_evidence_fields() {
    local file=$live/../evidence/t15-TEMPLATE.md word
    [[ -s "$file" ]] || { broken 'evidence/t15-TEMPLATE.md does not exist'; return; }
    for word in A0 A1 A2 A3 'candidate id' 'source SHA' digest target 'approval id' 'decision time' N1 N2 N3 \
        'real run' cl_before cl_after 'running digest' health operation_key observation generation 'window start' \
        'window end' verdict MISMATCH rollback_candidate 'SKIPPED live' t15-verify.sh T15_INPUT_DIR \
        't14-verify.sh preflight' T14_INPUT_DIR t14_cl_after 'fresh `T14_INPUT_DIR`' 'T14 R5' health_recorded.json \
        observed_at cl_before_at cl_after 'SKIPPED deny_digest_mismatch' \
        readiness_go baseline_matches_t14 candidate_ready approval_row deny_missing_approval deny_digest_mismatch \
        deny_consumed_approval single_dispatch workload_reports_digest only_target_changed operation_confirmed \
        observation_started_automatically observation_bound_to_generation observation_window_closed; do
        grep -qiF -- "$word" "$file" || broken "template lacks '$word'"
    done
}

# --- run -------------------------------------------------------------------------------------

# The stages: each is the input directory after the earlier phases of the script ran.
build_stages() {
    case_failed=0
    at_r0; run before; cp -R "$scratch/run/input" "$scratch/stage-r1"
    at_r1; run negative T15_N1_RUN=101; cp -R "$scratch/run/input" "$scratch/stage-r3"
    at_r3; run after; cp -R "$scratch/run/input" "$scratch/stage-r4"
    rm -rf -- "${scratch:?}/run"
}
build_stages

cases=(skip_without_helios_context skip_without_authorization unknown_phase_is_usage_error
    before_passes missing_go_fails release_identity_rights_fail baseline_drift_fails
    baseline_missing_or_unreadable_fails candidate_not_ready_fails candidate_bad_digest_or_sha_fails
    missing_approval_denied_before_deploy n2_and_n3_before_after_are_not_skipped_or_passed only_n1_after_deploy_fails
    n1_older_than_the_baseline_fails negative_passes_after_deploy negative_without_run_ids_fails
    guard_success_on_missing_fails denial_with_changed_production_fails digest_mismatch_not_denied_fails
    consumed_approval_not_denied_fails another_rejecting_reason_is_recorded replay_changes_generation_fails
    n1_not_judged_before_deploy_fails
    after_passes after_again_after_negatives_passes digest_not_in_approval_fails approval_missing_or_duplicated_fails
    two_runs_fail no_run_or_wrong_run_fails imageid_mismatch_fails wrong_generation_rollout_or_health_fails
    in_progress_run_is_not_a_mismatch recorded_health_from_another_host_passes missing_stale_or_unhealthy_record_fails
    recorded_health_does_not_override_a_reachable_host
    neighbor_change_fails neighbor_status_change_passes after_without_baseline_fails operation_not_confirmed_fails
    mismatch_emits_stop_and_no_write
    observe_passes observation_absent_fails late_or_undated_start_fails observation_other_generation_fails
    observation_not_closed_fails
    script_never_calls_set_image_or_rollout_undo template_has_the_evidence_fields)

total=0 failures=0
for name in "${cases[@]}"; do
    [[ $# == 0 || " $* " == *" $name "* ]] || continue
    total=$((total + 1))
    case_failed=0
    "$name" 2>"$scratch/case.err"
    [[ ! -d "$scratch/run" ]] || invariants 2>>"$scratch/case.err"
    rm -rf -- "${scratch:?}/run"
    if (( case_failed )); then
        printf 'FAIL %s\n' "$name"
        head -4 "$scratch/case.err"
        failures=$((failures + 1))
    else
        printf 'ok %s\n' "$name"
    fi
done
printf '%s cases, %s failed\n' "$total" "$failures"
(( total > 0 && failures == 0 ))
