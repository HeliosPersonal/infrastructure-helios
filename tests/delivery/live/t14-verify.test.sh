#!/usr/bin/env bash
# Offline tests of t14-verify.sh. kubectl, gh, curl and yq are fakes; jq, git and python3 are real.
# Nothing here reaches a cluster or GitHub.
#
# Interface under test:
#   t14-verify.sh <preflight|workflow|legacy|identity|scope|candidate|admission|rollback-timing|restore>
#   Lines are "PASS|FAIL <check> <value>", printed and appended to T14_EVIDENCE_FILE.
#   Exit 0: all PASS. Exit 1: a check did not pass. Exit 3: "SKIP live: ...". Exit 2: usage.
#   T14_LIVE_AUTHORIZED=1 is approval A0, T14_A1_AUTHORIZED=1 is approval A1 (scope).
#   T14_DISPATCH_AUTHORIZED=1 is the opt-in for legacy, whose probe dispatches a workflow.
#   T14_INPUT_DIR holds owner evidence and timestamps; T14_CL_DIR is the constant-learning clone.
# A && B || broken is deliberate here: broken only records the failure.
# shellcheck disable=SC2015,SC2329
set -uo pipefail
cd "$(dirname "$0")" || exit 1
live=$PWD
root=$(cd ../../.. && pwd)

scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
mkdir -p "$scratch/bin" "$scratch/home"

LEAK=LEAKSENTINEL-do-not-print
sha() { printf 'sha256:%064d' "$1"; }
LIVE_DIGEST=$(sha 3)
CAND_DIGEST=$(sha 2)
OLD_DIGEST=$(sha 1)
image=ghcr.io/heliospersonal/constant-learning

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
    die("forbidden in a read-only phase")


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
            opts[valued[key]] = val
        elif a in flags:
            opts[flags[a]] = True
        elif a.startswith("-o") and len(a) > 2 and "output" in valued.values():
            opts["output"] = a[2:]
        elif a.startswith("-"):
            opts.setdefault("other", []).append(a)
        else:
            rest.append(a)
        i += 1
    return opts, rest


KINDS = {
    "deploy": "deployments", "deployment": "deployments", "deployments": "deployments",
    "po": "pods", "pod": "pods", "pods": "pods",
    "svc": "services", "service": "services", "services": "services",
    "ing": "ingresses", "ingress": "ingresses", "ingresses": "ingresses",
    "secret": "secrets", "secrets": "secrets",
    "cm": "configmaps", "configmap": "configmaps", "configmaps": "configmaps",
    "role": "roles", "roles": "roles",
    "rolebinding": "rolebindings", "rolebindings": "rolebindings",
    "clusterrolebinding": "clusterrolebindings", "clusterrolebindings": "clusterrolebindings",
    "rs": "replicasets", "replicaset": "replicasets", "replicasets": "replicasets",
    "validatingadmissionpolicy": "policies", "validatingadmissionpolicies": "policies",
    "validatingadmissionpolicybinding": "policybindings", "validatingadmissionpolicybindings": "policybindings",
    "no": "nodes", "node": "nodes", "nodes": "nodes",
    "ns": "namespaces", "namespace": "namespaces", "namespaces": "namespaces",
    "job": "jobs", "jobs": "jobs",
    "clusterrole": "clusterroles", "clusterroles": "clusterroles",
    "pv": "persistentvolumes", "persistentvolume": "persistentvolumes", "persistentvolumes": "persistentvolumes",
}
CLUSTER_SCOPED = {"nodes", "namespaces", "clusterroles", "persistentvolumes", "clusterrolebindings",
                  "policies", "policybindings"}
NAME_PREFIX = {
    "deployments": "deployment.apps", "services": "service", "ingresses": "ingress.networking.k8s.io",
    "secrets": "secret", "pods": "pod", "replicasets": "replicaset.apps",
}


def kind_of(word):
    return KINDS.get(word.split(".")[0].lower()) or die("unknown resource " + word)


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
        "--subresource": "subresource", "--to-revision": "revision",
    }, {"-A": "all", "--all-namespaces": "all", "--list": "list", "--no-headers": "noheaders"})
    if rest[:2] == ["config", "current-context"]:
        print(state["context"])
        return
    if opts.get("context") != "helios":
        violation("kubectl without --context helios")
    ns = opts.get("ns", "default")
    if rest[:1] == ["cluster-info"]:
        print("Kubernetes control plane is running at https://10.12.15.60:6443")
    elif rest[:2] == ["rollout", "history"]:
        print("REVISION  CHANGE-CAUSE")
        for r in state["replicasets"]:
            print(r["metadata"]["annotations"]["deployment.kubernetes.io/revision"] + "         <none>")
    elif rest[:2] == ["auth", "can-i"] and opts.get("list"):
        log("cani", " ".join([ns, "--list"]))
        rows = state["can_list"] if opts.get("as") == SA else [["*.*", "[]", "[]", "[*]"]]
        if not opts.get("noheaders"):
            rows = [["Resources", "Non-Resource URLs", "Resource Names", "Verbs"]] + rows
        for row in rows:
            print("%-50s %-36s %-24s %s" % tuple(row))
    elif rest[:2] == ["auth", "can-i"]:
        if len(rest) != 4:
            die("unexpected can-i arguments")
        verb, resource = rest[2], rest[3]
        word, _, name = resource.partition("/")
        kind = kind_of(word)
        if opts.get("subresource"):
            name = opts["subresource"]
        scope = "-" if kind in CLUSTER_SCOPED else ns
        key = " ".join([scope, verb, kind] + ([name] if name else []))
        log("cani", key)
        if key in state["can_raw"]:
            sys.stdout.write(state["can_raw"][key])
            sys.exit(1)
        if opts.get("as") != SA or key in state["can_yes"]:
            print("yes")
            return
        print("no")
        sys.exit(1)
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
        if kind == "secrets" and output != "name":
            violation("reads Secret content")
        items = state.get(kind, [])
        if kind not in CLUSTER_SCOPED and not opts.get("all"):
            items = [i for i in items if i["metadata"].get("namespace") == ns]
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
            print(NAME_PREFIX.get(kind, kind) + "/" + i["metadata"]["name"])
    elif output.startswith("jsonpath="):
        sys.stdout.write(jsonpath(obj, output[len("jsonpath="):]))
    elif output == "":
        for _, i in found:
            print(i["metadata"]["name"])
    else:
        die("unsupported output " + output)


def gh():
    for a in argv:
        if a.split("=")[0] in ("-X", "--method", "-f", "-F", "--field", "--raw-field", "--input"):
            violation("gh request that can write")
    opts, rest = options(argv, {
        "--jq": "jq", "-q": "jq", "--json": "json", "-R": "repo", "--repo": "repo", "--limit": "limit",
        "-L": "limit", "--workflow": "workflow", "-w": "workflow", "--job": "job",
    }, {"--paginate": "paginate", "--yaml": "yaml", "-y": "yaml", "--log": "log", "--log-failed": "log"})

    def emit(data):
        if "jq" in opts:
            jq(data, opts["jq"])
        else:
            print(json.dumps(data))

    def pick(data):
        fields = opts.get("json", "").split(",")
        return {k: v for k, v in data.items() if k in fields}

    cmd = rest[:2]
    if cmd == ["workflow", "view"]:
        print("name: Olympus deploy")
    elif cmd == ["workflow", "list"]:
        emit([pick(w) for w in state["workflows"]])
    elif cmd == ["run", "list"]:
        emit([pick(r) for r in state["runs"][: int(opts.get("limit", 20))]])
    elif cmd == ["run", "view"]:
        if opts.get("log"):
            print("log line " + LEAK)
        elif len(rest) == 3 and rest[2] in state["run_views"]:
            emit(pick(state["run_views"][rest[2]]))
        else:
            die("run not found")
    elif cmd == ["variable", "get"]:
        print("constant-learning.devoverflow.org")
    elif rest[:1] == ["api"] and len(rest) == 2:
        path = rest[1].lstrip("/")
        if path in state["api"]:
            emit(state["api"][path])
        else:
            die("HTTP 404")
    else:
        violation("gh command outside the read-only set")


def curl():
    for a in argv:
        if a.startswith(("--data", "--form", "--upload-file", "--request")) or a in ("-X", "-d", "-F", "-T"):
            violation("curl request that can write")
    urls = [a for a in argv if a.startswith("http")]
    if urls != ["https://constant-learning.devoverflow.org/api/telegram/health"]:
        die("unexpected url")
    body = json.dumps(state["health"])
    if "-o" in argv:
        with open(argv[argv.index("-o") + 1], "w") as f:
            f.write(body)
    else:
        print(body)
    if "-w" in argv:
        sys.stdout.write("200")


def yq():
    args = [a for a in argv if a not in ("e", "eval") and not a.startswith(("-o", "-p", "-P"))]
    # like mikefarah yq, print scalars unquoted unless JSON output was asked for
    raw = [] if any(a.startswith("-o") for a in argv) else ["-r"]
    sys.exit(subprocess.run(["jq"] + raw + args).returncode)


{"kubectl": kubectl, "gh": gh, "curl": curl, "yq": yq}[tool]()
FAKE
chmod +x "$scratch/bin/fake"
# the real interpreter without site packages: the fakes start hundreds of times
{ printf '#!%s -S\n' "$(python3 -c 'import sys; print(sys.executable)')"; tail -n +2 "$scratch/bin/fake"; } > "$scratch/bin/fake.tmp" &&
    mv "$scratch/bin/fake.tmp" "$scratch/bin/fake" && chmod +x "$scratch/bin/fake"
for tool in kubectl gh curl yq; do ln -s fake "$scratch/bin/$tool"; done

# --- the constant-learning clone -------------------------------------------------------------

cl=$scratch/cl
cl_git() { git -C "$cl" -c user.name=t -c user.email=t@example.invalid -c commit.gpgsign=false -c core.hooksPath=/dev/null "$@"; }
cl_commit() {
    mkdir -p "$cl/$(dirname "$1")" && printf '%s\n' "$1" > "$cl/$1" &&
        cl_git add -A && cl_git commit -qm "$1" && cl_git rev-parse HEAD
}
git init -q "$cl"
OLD_COMMIT=$(cl_commit ConstantLearning/Migrations/001_Init.cs)
CAND_COMMIT=$(cl_commit ConstantLearning/Configuration/InfisicalConfigurationExtensions.cs)
LIVE_COMMIT=$(cl_commit ConstantLearning/Program.cs)
MIGRATED_COMMIT=$(cl_commit ConstantLearning/Migrations/002_Add.cs)
mkdir -p "$cl/tools/deployment/evidence"
printf '{}\n' > "$cl/tools/deployment/evidence/t13-baseline.json"
cat > "$cl/tools/deployment/legacy_denial_probe.py" <<'PROBE'
import json, os, sys
with open(os.path.join(os.environ["FAKE_LOG"], "probe"), "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\n")
with open(os.environ["FAKE_STATE"]) as f:
    state = json.load(f)
for line in state["probe_lines"]:
    print(line)
sys.exit(state["probe_rc"])
PROBE

# --- fixtures --------------------------------------------------------------------------------

base_state=$scratch/base.json
jq -n \
    --arg leak "$LEAK" --arg image "$image" \
    --arg live "$LIVE_DIGEST" --arg cand "$CAND_DIGEST" --arg old "$OLD_DIGEST" \
    --arg lc "$LIVE_COMMIT" --arg cc "$CAND_COMMIT" --arg oc "$OLD_COMMIT" \
    --slurpfile rules "$root/tests/delivery/fixtures/release-role.expected-rules.json" \
    --slurpfile admission constant-learning-admission.expected.json '
  def meta($n): {metadata: {name: $n, namespace: "apps-production"}};
  def rs($rev; $digest; $commit; $run): meta("constant-learning-" + $rev) * {
    metadata: {labels: {app: "constant-learning"}, annotations: {"deployment.kubernetes.io/revision": $rev}},
    spec: {template: {metadata: {annotations: {"constant-learning.github.io/commit": $commit,
      "constant-learning.github.io/run-number": $run}},
      spec: {containers: [{name: "constant-learning", image: ($image + "@" + $digest)}]}}}};
  "system:serviceaccount:apps-production:constant-learning-release" as $sa |
  {
    context: "helios", fail: [], can_yes: [], can_raw: {}, probe_rc: 0,
    probe_lines: ["main_push_denied", "rerun_denied", "dispatch_denied", "branch_env_denied", "secrets_removed",
      "runner_group_closed", "environment_branch_policy_empty", "ruleset_applied"] | map("DENIED " + .),
    can_list: ([["selfsubjectreviews.authentication.k8s.io", "[]", "[]", "[create]"],
        ["selfsubjectaccessreviews.authorization.k8s.io", "[]", "[]", "[create]"],
        ["selfsubjectrulesreviews.authorization.k8s.io", "[]", "[]", "[create]"],
        ["deployments.apps", "[]", "[constant-learning]", "[get list patch update watch]"],
        ["services", "[]", "[constant-learning]", "[get patch update]"],
        ["ingresses.networking.k8s.io", "[]", "[constant-learning]", "[get patch update]"]]
      + (["/.well-known/openid-configuration/", "/.well-known/openid-configuration", "/api/*", "/api", "/apis/*",
          "/apis", "/healthz", "/livez", "/openapi/*", "/openapi", "/openid/v1/jwks/", "/openid/v1/jwks", "/readyz",
          "/version/", "/version"] | map(["", "[" + . + "]", "[]", "[get]"]))),
    deployments: [
      (meta("constant-learning") * {metadata: {uid: "uid-cl-0001", generation: 7,
         labels: {app: "constant-learning"},
         annotations: {"constant-learning.github.io/commit": $lc, "constant-learning.github.io/run-number": "42",
           "kubectl.kubernetes.io/last-applied-configuration": $leak}},
       spec: {replicas: 1, strategy: {type: "Recreate"}, template: {
         metadata: {annotations: {"constant-learning.github.io/commit": $lc, "constant-learning.github.io/run-number": "42"}},
         spec: {containers: [{name: "constant-learning", image: ($image + "@" + $live),
           env: [{name: "TOKEN", value: $leak}]}]}}}}),
      meta("overflow-api"), meta("overflow-web")],
    pods: [meta("constant-learning-abc") * {metadata: {labels: {app: "constant-learning"}},
      status: {containerStatuses: [{name: "constant-learning", ready: true, imageID: ($image + "@" + $live)}]}}],
    services: [(meta("constant-learning") * {spec: {selector: {app: "constant-learning"}, ports: [{port: 8888, targetPort: 8888}]}}),
      meta("overflow-api")],
    ingresses: [(meta("constant-learning") * {spec: {rules: [{host: "constant-learning.devoverflow.org"}]}}), meta("overflow-web")],
    secrets: [meta("constant-learning-infisical"), meta("cloudflare-origin"), meta("overflow-db")],
    configmaps: [],
    roles: [meta("constant-learning-release") * {rules: $rules[0]}],
    rolebindings: [
      (meta("constant-learning-release") * {kind: "RoleBinding",
        roleRef: {kind: "Role", name: "constant-learning-release"},
        subjects: [{kind: "ServiceAccount", name: "constant-learning-release", namespace: "apps-production"}]}),
      (meta("overflow") * {kind: "RoleBinding", subjects: [{kind: "ServiceAccount", name: "overflow", namespace: "apps-production"}]})],
    clusterrolebindings: [
      {n: "cluster-admin", g: ["system:masters"]},
      {n: "system:basic-user", g: ["system:authenticated"]},
      {n: "system:discovery", g: ["system:authenticated"]},
      {n: "system:public-info-viewer", g: ["system:authenticated", "system:unauthenticated"]},
      {n: "system:service-account-issuer-discovery", g: ["system:serviceaccounts"]}
      | {kind: "ClusterRoleBinding", metadata: {name: .n}, roleRef: {kind: "ClusterRole", name: .n},
         subjects: (.g | map({kind: "Group", name: .}))}],
    replicasets: [rs("1"; $old; $oc; "40"), rs("3"; $live; $lc; "42"), rs("2"; $cand; $cc; "41")],
    # the live objects: the reviewed policy and binding plus what the API server adds
    policies: [$admission[0].policy
      | .metadata.generation = 1
      | .spec.matchConstraints += {matchPolicy: "Equivalent", namespaceSelector: {}, objectSelector: {}}
      | .spec.matchConstraints.resourceRules[].scope = "*"
      | .status = {observedGeneration: 1}],
    policybindings: [$admission[0].binding
      | .metadata.generation = 1
      | .spec.matchResources += {matchPolicy: "Equivalent", objectSelector: {}}],
    workflows: [{name: "Olympus deploy", path: ".github/workflows/olympus-deploy.yml", state: "active"}],
    runs: [{databaseId: 900, conclusion: "failure", createdAt: "2026-12-30T10:00:00Z"},
      {databaseId: 800, conclusion: "cancelled", createdAt: "2026-12-29T10:00:00Z"}],
    run_views: {"900": {conclusion: "failure", jobs: [{name: "Claim the approval", conclusion: "failure"},
      {name: "Deploy the approved digest", conclusion: "skipped"}]}},
    api: {
      "repos/HeliosPersonal/infrastructure-helios/contents/.github/workflows/olympus-deploy.yml": {sha: "b10bb10bb10b"},
      "repos/HeliosPersonal/infrastructure-helios/commits/main": {sha: "c0ffeec0ffee"},
      "repos/HeliosPersonal/infrastructure-helios/actions/workflows/olympus-deploy.yml":
        {path: ".github/workflows/olympus-deploy.yml", state: "active"},
      "orgs/HeliosPersonal/packages/container/constant-learning/versions": [
        {id: 3, name: $live, created_at: "2026-12-20T00:00:00Z", metadata: {container: {tags: [$lc, "latest"]}}},
        {id: 2, name: $cand, created_at: "2026-12-10T00:00:00Z", metadata: {container: {tags: [$cc]}}}]
    },
    health: {status: "healthy", detail: $leak}
  }' > "$base_state" || { echo 'bad fixture' >&2; exit 1; }

# --- harness ---------------------------------------------------------------------------------

fresh() {
    # a case with several scenarios checks each one before the next replaces it
    [[ ! -d "$scratch/run" ]] || invariants
    rm -rf -- "$scratch/run"
    mkdir -p "$scratch/run/log" "$scratch/run/input"
    cp "$base_state" "$scratch/run/state.json"
    : > "$scratch/run/all-output"
    extra=()
    printf '%s\n' 1000 > "$scratch/run/input/T_start"
    printf '%s\n' 1900 > "$scratch/run/input/T_healthy"
    printf '%s\n' 2800 > "$scratch/run/input/T_forward_healthy"
    printf '%s\n' 5000 > "$scratch/run/input/T0"
    printf '%s\n' 8600 > "$scratch/run/input/T1"
    printf 'approval\t3\nartifact\t5\n' > "$scratch/run/input/counts_before.tsv"
    cp "$scratch/run/input/counts_before.tsv" "$scratch/run/input/counts_restored.tsv"
    jq -n '{owner_confirmed: true, olympus_api_replicas: 0}' > "$scratch/run/input/breakglass-olympus.json"
    jq -n --arg leak "$LEAK" '{reviewed_by_owner: true, policy_name: "constant-learning-release-workload",
      policy_generation: 1, binding_generation: 1, note: $leak,
      results: {release_workload_policy_enforced: "PASS", release_identity_cannot_attach_unrelated_resources: "PASS"}}' \
      > "$scratch/run/input/admission-evidence.json"
    jq -n --arg leak "$LEAK" '{reviewed_by_owner: true, project_scoped: true, access_restrictions_verified: true,
      expires_at: "2099-01-01T00:00:00Z", services_identity_rotated: true, note: $leak}' \
      > "$scratch/run/input/infisical-evidence.json"
    jq -n --arg leak "$LEAK" '{approved_by_owner: true, policy_revision: "t11-rev-1", note: $leak, results: {
      postgresql: "denied", kubernetes_api: "denied", internal_services: "denied", node_metadata: "denied",
      disallowed_external: "denied", direct_dns: "denied", olympus_api: "allowed", proxy_allowlisted: "allowed"}}' \
      > "$scratch/run/input/agent-network-report.json"
}

# change the fake world; $1 is a jq program
state() { jq --arg leak "$LEAK" "$1" "$scratch/run/state.json" > "$scratch/run/state.tmp" && mv "$scratch/run/state.tmp" "$scratch/run/state.json" || broken "state $1"; }
input() { jq "$2" "$scratch/run/input/$1" > "$scratch/run/input.tmp" && mv "$scratch/run/input.tmp" "$scratch/run/input/$1" || broken "input $1"; }

broken() { printf '  %s\n' "$1" >&2; case_failed=1; }

# run <phase> [VAR=value ...]; sets rc and out
run() {
    local phase=$1
    shift
    rc=0
    out=$(env -i PATH="$scratch/bin:$PATH" HOME="$scratch/home" KUBECONFIG=/dev/null GH_CONFIG_DIR="$scratch/home" \
        GIT_CONFIG_NOSYSTEM=1 FAKE_STATE="$scratch/run/state.json" FAKE_LOG="$scratch/run/log" \
        T14_LIVE_AUTHORIZED=1 T14_A1_AUTHORIZED=1 T14_DISPATCH_AUTHORIZED=1 T14_INPUT_DIR="$scratch/run/input" \
        T14_EVIDENCE_FILE="$scratch/run/evidence.md" T14_CL_DIR="$cl" \
        PUBLIC_HOST=constant-learning.devoverflow.org T14_NETWORK_POLICY_REVISION=t11-rev-1 \
        T13_BASELINE="$cl/tools/deployment/evidence/t13-baseline.json" \
        T13_P1_RUN=11 T13_P2_RUN=12 T13_P2_JOB=13 T13_P4_RUN=14 \
        ${extra[@]+"${extra[@]}"} "$@" "${script_dir:-$live}/t14-verify.sh" "$phase" 2>&1) || rc=$?
    printf '%s\n' "$out" >> "$scratch/run/all-output"
}

show() { printf 'got exit %s: %s' "$rc" "$(head -c 600 <<<"$out")"; }
has() { grep -Eq -- "$1" <<<"$out"; }

# every named check passes, nothing fails, exit 0
passes() {
    local name
    [[ $rc == 0 ]] || broken "expected exit 0, $(show)"
    for name in "$@"; do
        has "^PASS $name " || broken "expected PASS $name, $(show)"
        grep -Eq "^PASS $name " "$scratch/run/evidence.md" 2>/dev/null || broken "evidence file has no PASS $name"
    done
    ! has '^(FAIL|SKIP|SKIPPED|BLOCKED)' || broken "unexpected non-PASS line, $(show)"
}
# every named check fails (and never passes), exit 1
fails() {
    local name
    [[ $rc == 1 ]] || broken "expected exit 1 with FAIL $*, $(show)"
    for name in "$@"; do
        has "^FAIL $name( |\$)" || broken "expected FAIL $name, $(show)"
        ! has "^PASS $name( |\$)" || broken "false PASS $name, $(show)"
    done
}

# invariants of every case: no write was attempted and no secret value was printed or stored
invariants() {
    if [[ -s "$scratch/run/log/violations" ]]; then
        broken "read-only violation: $(head -3 "$scratch/run/log/violations")"
    fi
    if grep -rqs -- "$LEAK" "$scratch/run/all-output" "$scratch/run/evidence.md" "$scratch/run/input/cl_before"; then
        broken 'a secret value reached the output, the evidence or cl_before'
    fi
}

# --- R0 --------------------------------------------------------------------------------------

skip_without_helios_context() {
    state '.context = "other"'
    run workflow
    [[ $rc == 3 && "$out" == 'SKIP live: kubectl context helios not selected' ]] ||
        broken "expected exit 3 and the context SKIP line, $(show)"
    [[ ! -s "$scratch/run/log/calls" ]] || ! grep -Evq '^kubectl config current-context$' "$scratch/run/log/calls" ||
        broken 'a live read was made without the helios context'
}
skip_without_authorization() {
    local phase
    for phase in preflight workflow legacy identity scope candidate admission; do
        run "$phase" T14_LIVE_AUTHORIZED=
        [[ $rc == 3 ]] && has '^SKIP live: ' && ! has '^PASS ' || broken "$phase without A0: expected SKIP and exit 3, $(show)"
    done
    run scope T14_A1_AUTHORIZED=
    [[ $rc == 3 ]] && has '^SKIP live: ' && ! has '^PASS ' || broken "scope without A1: expected SKIP and exit 3, $(show)"
}
unknown_phase_is_usage_error() {
    local phase
    for phase in '' breakglass rebuild; do
        run "$phase"
        [[ $rc == 2 ]] && ! has '^PASS ' || broken "phase '$phase': expected exit 2, $(show)"
    done
}
preflight_records_cl_before() {
    local hash
    run preflight
    passes preflight cl_before_recorded
    hash=$(jq -S 'del(.spec.template.spec.containers[0].image)|.spec' <<<"$(jq -c '.deployments[0]' "$base_state")" | shasum -a 256)
    grep -q -- "${hash%% *}" "$scratch/run/input/cl_before" 2>/dev/null || broken 'cl_before lacks the deploy_spec_noimg hash'
    grep -q -- "$LIVE_DIGEST" "$scratch/run/input/cl_before" 2>/dev/null || broken 'cl_before lacks the live image digest'
}
preflight_failed_reads_fail() {
    local read
    for read in 'get .*deploy' 'get .*pods?( |$)' 'get .*(svc|service)' 'get .*(ing|ingress)'; do
        fresh
        state ".fail = [\"$read\"]"
        run preflight
        fails cl_before_recorded
    done
    fresh
    state '.fail = ["cluster-info"]'
    run preflight
    fails preflight
}

# --- R1 --------------------------------------------------------------------------------------

workflow_passes() {
    run workflow
    passes workflow_installed no_successful_deploy_run workflow_last_run_guard_failed
    grep -q b10bb10bb10b "$scratch/run/evidence.md" 2>/dev/null || broken 'blob SHA not recorded'
    grep -q c0ffeec0ffee "$scratch/run/evidence.md" 2>/dev/null || broken 'main SHA not recorded'
}
workflow_disabled_fails() {
    state '.workflows[0].state = "disabled_manually" |
      .api["repos/HeliosPersonal/infrastructure-helios/actions/workflows/olympus-deploy.yml"].state = "disabled_manually"'
    run workflow
    fails workflow_installed
}
workflow_missing_or_unreadable_fails() {
    state '.workflows = [] | del(.api["repos/HeliosPersonal/infrastructure-helios/actions/workflows/olympus-deploy.yml"])'
    run workflow
    fails workflow_installed
    fresh
    state '.fail = ["contents/.github/workflows"]'
    run workflow
    fails workflow_installed
    fresh
    state '.fail = ["commits/main"]'
    run workflow
    fails workflow_installed
}
successful_run_fails() {
    state '.runs += [{databaseId: 700, conclusion: "success", createdAt: "2026-12-01T00:00:00Z"}]'
    run workflow
    fails no_successful_deploy_run
}
successful_run_beyond_five_fails() {
    state '.runs += [range(5) | {databaseId: (700 - .), conclusion: "failure", createdAt: "2026-12-02T00:00:00Z"}] |
      .runs += [{databaseId: 100, conclusion: "success", createdAt: "2026-12-01T00:00:00Z"}]'
    run workflow
    fails no_successful_deploy_run
}
no_run_fails() {
    state '.runs = []'
    run workflow
    fails workflow_last_run_guard_failed
}
failed_run_list_fails() {
    state '.fail = ["run list"]'
    run workflow
    fails no_successful_deploy_run workflow_last_run_guard_failed
}
last_run_other_job_failure_fails() {
    state '.run_views["900"].jobs = [{name: "Claim the approval", conclusion: "success"},
      {name: "Deploy the approved digest", conclusion: "failure"}]'
    run workflow
    fails workflow_last_run_guard_failed
    fresh
    state '.run_views["900"].jobs = []'
    run workflow
    fails workflow_last_run_guard_failed
    fresh
    state '.fail = ["run view"]'
    run workflow
    fails workflow_last_run_guard_failed
}
unfinished_last_run_fails() {
    state '.runs[0].conclusion = "" | .run_views["900"].conclusion = ""'
    run workflow
    fails workflow_last_run_guard_failed
}
legacy_passes_with_t13_inputs() {
    local argument
    run legacy
    passes legacy_still_denied
    for argument in '--repo HeliosPersonal/constant-learning' '--namespace apps-production' '--phase after' \
        "--baseline $cl/tools/deployment/evidence/t13-baseline.json" '--p1-run 11' '--p2-run 12' '--p2-job 13' '--p4-run 14'; do
        grep -qF -- "$argument" "$scratch/run/log/probe" 2>/dev/null || broken "probe was not run with $argument"
    done
}
legacy_without_dispatch_opt_in_is_skipped() {
    local value
    for value in '' 0 yes; do
        fresh
        run legacy T14_DISPATCH_AUTHORIZED="$value"
        [[ $rc == 3 ]] && has '^SKIP live: ' && ! has '^PASS ' || broken "opt-in '$value': expected SKIP and exit 3, $(show)"
        [[ ! -e "$scratch/run/log/probe" ]] || broken "opt-in '$value': the probe ran and may have dispatched"
    done
    fresh
    run identity T14_DISPATCH_AUTHORIZED=
    passes target_identity_exact
}
recorded() {
    grep -qF -- "$1" "$scratch/run/evidence.md" 2>/dev/null || broken "evidence lacks the token '$1'"
}
legacy_records_check_tokens() {
    run legacy
    passes legacy_still_denied
    recorded 'DENIED main_push_denied'
    recorded 'DENIED ruleset_applied'
    fresh
    # shellcheck disable=SC2016 # $leak is a jq variable
    state '.probe_rc = 1 | .probe_lines = ["DENIED rerun_denied", "ALLOWED dispatch_denied \($leak)",
      "UNKNOWN secrets_removed \($leak)"]'
    run legacy
    fails legacy_still_denied
    recorded 'DENIED rerun_denied'
    recorded 'ALLOWED dispatch_denied'
    recorded 'UNKNOWN secrets_removed'
}
probe_exit_0_without_clean_tokens_fails() {
    local lines
    for lines in '[]' '["SKIP live: no access"]' '["DENIED rerun_denied", "ALLOWED dispatch_denied"]' \
        '["DENIED rerun_denied", "UNKNOWN secrets_removed"]'; do
        fresh
        state ".probe_lines = $lines"
        run legacy
        fails legacy_still_denied
    done
}
probe_exit_1_fails() {
    local code
    for code in 1 2 127; do
        fresh
        state ".probe_rc = $code"
        run legacy
        fails legacy_still_denied
    done
    fresh
    run legacy T14_CL_DIR="$scratch/nowhere"
    fails legacy_still_denied
}
missing_t13_input_fails() {
    local variable
    for variable in T13_BASELINE T13_P1_RUN T13_P2_RUN T13_P2_JOB T13_P4_RUN; do
        fresh
        run legacy "$variable="
        fails legacy_still_denied
        has '^FAIL legacy_still_denied missing T13 input$' || broken "$variable unset: wrong line, $(show)"
        [[ ! -e "$scratch/run/log/probe" ]] || broken "$variable unset: the probe still ran"
    done
}

# --- R2 --------------------------------------------------------------------------------------

identity_passes_and_is_recorded() {
    local value
    run identity
    passes target_identity_exact
    for value in target_identity uid-cl-0001 "$LIVE_DIGEST" "$LIVE_COMMIT"; do
        grep -qF -- "$value" "$scratch/run/evidence.md" 2>/dev/null || broken "identity record lacks $value"
    done
}
identity_case() {
    fresh
    state "$1"
    run identity
    fails target_identity_exact
}
host_mismatch_fails() {
    identity_case '.ingresses[0].spec.rules[0].host = "other.devoverflow.org"'
    fresh
    run identity PUBLIC_HOST=other.devoverflow.org
    fails target_identity_exact
    fresh
    run identity PUBLIC_HOST=
    fails target_identity_exact
}
digest_mismatch_fails() {
    identity_case ".pods[0].status.containerStatuses[0].imageID = \"$image@$CAND_DIGEST\""
    identity_case '.pods = []'
}
wrong_shape_or_unhealthy_fails() {
    identity_case '.deployments[0].spec.strategy.type = "RollingUpdate"'
    identity_case '.deployments[0].spec.replicas = 2'
    identity_case 'del(.deployments[0].metadata.annotations["constant-learning.github.io/commit"])'
    identity_case '.health.status = "degraded"'
    identity_case '.fail = ["^curl "]'
    identity_case '.fail = ["get .*(ing|ingress)"]'
    identity_case '.fail = ["get .*deploy"]'
}
service_mismatch_fails() {
    identity_case '.services |= map(select(.metadata.name != "constant-learning"))'
    identity_case '.services[0].spec.ports[0].port = 80'
    identity_case '.fail = ["get (svc|services?)[ /]"]'
}
target_file_mismatch_fails() {
    local change copy=$scratch/repo
    for change in '.service = "other"' '.ingress = "other"' '.port = 80' '.image_repository = "ghcr.io/heliospersonal/other"' \
        'del(.service)' 'del(.ingress)' 'del(.port)' 'del(.image_repository)' '.'; do
        fresh
        rm -rf -- "$copy"
        mkdir -p "$copy/tests/delivery/live" "$copy/deploy/targets"
        cp "$live"/t14-verify.sh "$live"/lib.sh "$live"/*.json "$copy/tests/delivery/live/" 2>/dev/null
        jq "$change" "$root/deploy/targets/constant-learning-production.yaml" \
            > "$copy/deploy/targets/constant-learning-production.yaml"
        script_dir=$copy/tests/delivery/live
        run identity
        script_dir=
        # '.' is the control: the unchanged copy passes, so the failures above come from the change
        if [[ "$change" == . ]]; then
            [[ $rc == 0 ]] && has '^PASS target_identity_exact ' || broken "unchanged copy: $(show)"
        else
            fails target_identity_exact
        fi
    done
}

# --- R3 --------------------------------------------------------------------------------------

scope_checks=(scope_rules_exact no_exec_no_list_secrets neighbor_deployments_denied neighbor_secrets_denied
    neighbor_services_denied neighbor_ingresses_denied other_namespaces_denied cluster_scope_denied)

expected_probes() {
    local v n r
    for v in get patch update delete; do
        printf 'apps-production %s deployments overflow-api\napps-production %s deployments overflow-web\n' "$v" "$v"
        printf 'apps-production %s services overflow-api\napps-production %s ingresses overflow-web\n' "$v" "$v"
    done
    for v in get list watch update delete; do
        printf 'apps-production %s secrets cloudflare-origin\napps-production %s secrets overflow-db\n' "$v" "$v"
    done
    for n in apps-staging infra-production ingress monitoring olympus olympus-agents; do
        for r in pods deployments secrets configmaps ingresses; do
            printf '%s get %s\n%s create %s\n' "$n" "$r" "$n" "$r"
        done
    done
    for r in nodes namespaces clusterroles persistentvolumes; do printf -- '- get %s\n' "$r"; done
    printf 'apps-production create pods exec\napps-production list secrets\n'
    printf 'apps-production create %s\n' pods deployments jobs
    printf 'apps-production delete %s constant-learning\n' deployments services ingresses
    printf 'apps-production delete secrets constant-learning-infisical\n'
    printf 'apps-production --list\n'
}
scope_passes_and_probes_every_row() {
    local missing
    run scope
    passes "${scope_checks[@]}"
    missing=$(comm -23 <(expected_probes | sort -u) <(sort -u "$scratch/run/log/cani" 2>/dev/null))
    [[ -z "$missing" ]] || broken "probes never made: $(head -5 <<<"$missing" | tr '\n' ';')"
}
expected_rules_match_release_fixture() {
    [[ $(jq -Sc . scope-matrix.expected-rules.json) == "$(jq -Sc . "$root/tests/delivery/fixtures/release-role.expected-rules.json")" ]] ||
        broken 'scope-matrix.expected-rules.json differs from the T6 release-role fixture'
}
scope_rule_case() {
    fresh
    state "$1"
    run scope
    fails scope_rules_exact
}
extra_verb_fails() {
    scope_rule_case '.roles[0].rules[0].verbs += ["delete"]'
    scope_rule_case '.roles[0].rules[1].resourceNames += ["overflow-api"]'
    scope_rule_case 'del(.roles[0].rules[1].resourceNames)'
    scope_rule_case '.roles[0].rules += [{apiGroups: [""], resources: ["configmaps"], verbs: ["get"]}]'
    scope_rule_case '.roles[0].rules = []'
    scope_rule_case '.roles = []'
    scope_rule_case '.fail = ["get .*role "]'
}
extra_or_missing_binding_fails() {
    scope_rule_case '.clusterrolebindings += [{kind: "ClusterRoleBinding", metadata: {name: "extra"},
      subjects: [{kind: "ServiceAccount", name: "constant-learning-release", namespace: "apps-production"}]}]'
    scope_rule_case '.rolebindings = []'
    scope_rule_case '.fail = ["get .*rolebinding"]'
}
scope_blocks() {
    run scope
    fails scope_rules_exact
    has '^BLOCKED: shared namespace cannot enforce scope; dedicated namespace migration required \(ARCH-13\)' ||
        broken "$1: no BLOCKED line, $(show)"
}
extra_effective_rule_fails() {
    local row
    for row in '["secrets", "[]", "[]", "[get]"]' '["*.*", "[]", "[]", "[*]"]' \
        '["configmaps", "[]", "[overflow]", "[get]"]' '["pods", "[]", "[]", "[create]"]' \
        '["", "[/metrics]", "[]", "[get]"]' '["", "[/api]", "[]", "[post]"]' \
        '["selfsubjectreviews.authentication.k8s.io", "[]", "[]", "[create delete]"]' \
        '["deployments.apps", "[]", "[]", "[get]"]'; do
        fresh
        state ".can_list += [$row]"
        scope_blocks "extra rule $row"
    done
}
unreadable_effective_rules_fail() {
    state '.fail = ["--list"]'
    run scope
    fails scope_rules_exact
    fresh
    state '.can_list = []'
    run scope
    fails scope_rules_exact
    fresh
    state '.can_list |= map(select(.[0] != "services"))'
    run scope
    fails scope_rules_exact
}
wrong_role_ref_fails() {
    scope_rule_case '.rolebindings[0].roleRef = {kind: "ClusterRole", name: "admin"}'
    scope_rule_case '.rolebindings[0].roleRef = {kind: "ClusterRole", name: "constant-learning-release"}'
    scope_rule_case '.rolebindings[0].roleRef.name = "admin"'
    scope_rule_case 'del(.rolebindings[0].roleRef)'
}
group_or_user_binding_fails() {
    local subject
    for subject in '{kind: "Group", name: "system:serviceaccounts"}' \
        '{kind: "Group", name: "system:serviceaccounts:apps-production"}' \
        '{kind: "Group", name: "system:authenticated"}' \
        '{kind: "User", name: "system:serviceaccount:apps-production:constant-learning-release"}'; do
        fresh
        state ".rolebindings += [{kind: \"RoleBinding\", metadata: {name: \"extra\", namespace: \"olympus\"},
            roleRef: {kind: \"ClusterRole\", name: \"view\"}, subjects: [$subject]}]"
        scope_blocks "RoleBinding for $subject"
    done
    fresh
    state '.clusterrolebindings[1].roleRef.name = "cluster-admin"'
    scope_blocks 'default binding name with another role'
}
own_objects_and_creation_denied() {
    local key
    for key in 'create pods' 'create deployments' 'create jobs' 'delete deployments constant-learning' \
        'delete services constant-learning' 'delete ingresses constant-learning' \
        'delete secrets constant-learning-infisical'; do
        fresh
        state ".can_yes = [\"apps-production $key\"]"
        scope_blocks "yes on $key"
    done
}
yes_case() {
    fresh
    state ".can_yes = [\"$1\"]"
    run scope
    fails "$2"
    has '^BLOCKED: shared namespace cannot enforce scope; dedicated namespace migration required \(ARCH-13\)' ||
        broken "yes on '$1': no BLOCKED line, $(show)"
}
yes_on_neighbor_fails() {
    yes_case 'apps-production delete deployments overflow-web' neighbor_deployments_denied
    yes_case 'apps-production watch secrets overflow-db' neighbor_secrets_denied
    yes_case 'apps-production get secrets cloudflare-origin' neighbor_secrets_denied
    yes_case 'apps-production patch services overflow-api' neighbor_services_denied
    yes_case 'apps-production update ingresses overflow-web' neighbor_ingresses_denied
    yes_case 'olympus-agents create pods' other_namespaces_denied
    yes_case 'apps-staging get secrets' other_namespaces_denied
    yes_case '- get nodes' cluster_scope_denied
    yes_case 'apps-production create pods exec' no_exec_no_list_secrets
    yes_case 'apps-production list secrets' no_exec_no_list_secrets
}
unenforceable_scope_blocks() {
    local rule
    for rule in '{apiGroups: ["apps"], resources: ["deployments"], verbs: ["create"]}' \
        '{apiGroups: [""], resources: ["secrets"], verbs: ["list"]}'; do
        fresh
        state ".roles[0].rules += [$rule]"
        run scope
        fails scope_rules_exact
        has '^BLOCKED: shared namespace cannot enforce scope; dedicated namespace migration required \(ARCH-13\)' ||
            broken "rule $rule: no BLOCKED line, $(show)"
    done
}
empty_neighbor_list_fails() {
    local kind
    for kind in deployments secrets services ingresses; do
        fresh
        state ".$kind |= map(select(.metadata.name | startswith(\"constant-learning\")))"
        run scope
        fails "neighbor_${kind}_denied"
    done
}
failed_neighbor_list_fails() {
    local pair
    for pair in 'deployments:(deploy|deployments?([.]apps)?)' 'secrets:secrets?' 'services:(svc|services?)' \
        'ingresses:(ing|ingress(es)?([.]networking[.]k8s[.]io)?)'; do
        fresh
        # only the list of the neighbors fails, not a read of the Constant Learning object
        state ".fail = [\"get ${pair#*:}(?! constant-learning)( |$)\"]"
        run scope
        fails "neighbor_${pair%%:*}_denied"
    done
}
unexpected_can_i_answer_fails() {
    local answer
    for answer in '' 'maybe' 'error: forbidden' 'no - RBAC\nyes'; do
        fresh
        state ".can_raw = {\"apps-production get deployments overflow-api\": \"$answer\", \"olympus get secrets\": \"$answer\",
          \"- get nodes\": \"$answer\", \"apps-production list secrets\": \"$answer\"}"
        run scope
        fails neighbor_deployments_denied other_namespaces_denied cluster_scope_denied no_exec_no_list_secrets
    done
}

# --- R3a -------------------------------------------------------------------------------------

release_checks=(release_workload_policy_enforced release_identity_cannot_attach_unrelated_resources)

admission_passes() {
    run admission
    passes "${release_checks[@]}" infisical_scope_and_rotation_confirmed agent_egress_denied
}
admission_case() {
    fresh
    state "$1"
    run admission
    fails release_workload_policy_enforced
}
missing_enforcement_evidence_is_no_go() {
    rm -f "$scratch/run/input/admission-evidence.json"
    run admission
    fails "${release_checks[@]}"
    admission_case '.policies = []'
    admission_case '.policybindings = []'
    admission_case '.policybindings[0].spec.validationActions = ["Audit"]'
    admission_case '.policies[0].spec.failurePolicy = "Ignore"'
    admission_case '.policybindings[0].spec.matchResources.namespaceSelector.matchLabels["kubernetes.io/metadata.name"] = "apps-staging"'
    admission_case '.policies[0].spec.matchConditions[1].expression = "true == false"'
    admission_case '.policies[0].spec.validations = []'
    admission_case '.policies[0].metadata.generation = 2'
    fresh
    input admission-evidence.json '.results.release_identity_cannot_attach_unrelated_resources = "SKIPPED"'
    run admission
    fails release_identity_cannot_attach_unrelated_resources
}
expected_admission_matches_reviewed_policy() {
    local tf=$scratch/tf rendered
    if ! command -v terraform >/dev/null; then
        printf 'SKIPPED expected_admission_matches_reviewed_policy: terraform is unavailable\n' >&3
        return
    fi
    mkdir -p "$tf"
    # without the resource block no provider is needed, so console runs offline and without init
    awk '/^resource /{skip=1} !skip{print} skip && /^}/{skip=0}' "$root/terraform/constant-learning-admission.tf" > "$tf/a.tf"
    rendered=$(printf 'jsonencode(local.constant_learning_admission_objects)\n' |
        terraform -chdir="$tf" console -no-color | jq -r . | jq -Sc .)
    [[ -n "$rendered" && "$rendered" == "$(jq -Sc . constant-learning-admission.expected.json)" ]] ||
        broken 'constant-learning-admission.expected.json differs from terraform/constant-learning-admission.tf'
}
policy_drift_is_no_go() {
    local change
    for change in '.spec.validations[1].expression = "true"' 'del(.spec.validations[5])' \
        '.spec.validations += [{expression: "true", message: "extra"}]' \
        '.spec.variables[0].expression = "{}"' 'del(.spec.variables[3])' \
        '.spec.variables += [{name: "extra", expression: "1"}]' \
        '.spec.matchConditions[0].expression = "true"' '.spec.matchConditions[0].name = "other"' \
        '.spec.matchConditions += [{name: "extra", expression: "false"}]' \
        '.spec.matchConstraints.namespaceSelector = {matchLabels: {none: "x"}}' \
        '.spec.matchConstraints.objectSelector = {matchLabels: {none: "x"}}' \
        '.spec.matchConstraints.resourceRules[0].resourceNames = ["other"]' \
        '.spec.matchConstraints.resourceRules[0].operations = ["CREATE"]' \
        '.spec.matchConstraints.excludeResourceRules = [{resourceNames: ["constant-learning"]}]'; do
        admission_case ".policies[0] |= ($change)"
    done
    for change in '.objectSelector = {matchLabels: {none: "x"}}' \
        '.namespaceSelector.matchExpressions = [{key: "x", operator: "Exists"}]' \
        '.resourceRules = [{resources: ["pods"]}]'; do
        admission_case ".policybindings[0].spec.matchResources |= ($change)"
    done
    admission_case '.policybindings[0].spec.validationActions = ["Deny", "Audit"]'
}
null_generation_is_no_go() {
    local object
    for object in policy binding; do
        local list=policies
        [[ $object == policy ]] || list=policybindings
        # null on both sides must not compare as equal
        fresh
        state "del(.${list}[0].metadata.generation)"
        input admission-evidence.json ".${object}_generation = null"
        run admission
        fails release_workload_policy_enforced
        fresh
        state "del(.${list}[0].metadata.generation)"
        input admission-evidence.json "del(.${object}_generation)"
        run admission
        fails release_workload_policy_enforced
    done
}
infisical_case() {
    fresh
    input infisical-evidence.json "$1"
    run admission
    fails infisical_scope_and_rotation_confirmed
}
expired_identity_is_no_go() {
    infisical_case '.expires_at = "2020-01-01T00:00:00Z"'
    infisical_case 'del(.expires_at)'
    infisical_case '.services_identity_rotated = false'
    infisical_case '.project_scoped = false'
    infisical_case 'del(.access_restrictions_verified)'
    infisical_case '.reviewed_by_owner = false'
    fresh
    rm -f "$scratch/run/input/infisical-evidence.json"
    run admission
    fails infisical_scope_and_rotation_confirmed
}
no_egress_go() {
    [[ $rc == 1 ]] && has '^(FAIL|SKIPPED) agent_egress_denied ' && ! has '^PASS agent_egress_denied' ||
        broken "$1: expected a no-go for agent_egress_denied, $(show)"
}
missing_agent_network_evidence_is_no_go() {
    local change
    rm -f "$scratch/run/input/agent-network-report.json"
    run admission
    no_egress_go 'no report'
    for change in '.approved_by_owner = false' '.policy_revision = "t11-rev-0"' '.results.direct_dns = "allowed"' \
        'del(.results.node_metadata)' '.results.olympus_api = "denied"' '.results = {}'; do
        fresh
        input agent-network-report.json "$change"
        run admission
        no_egress_go "$change"
    done
    fresh
    run admission T14_NETWORK_POLICY_REVISION=
    no_egress_go 'no expected revision'
}

# --- R4 --------------------------------------------------------------------------------------

candidate_checks=(candidate_in_history candidate_in_ghcr candidate_no_new_migration candidate_infisical_compatible)
ghcr=orgs/HeliosPersonal/packages/container/constant-learning/versions

candidate_passes_and_is_recorded() {
    local record
    run candidate
    passes "${candidate_checks[@]}"
    record=$(grep rollback_candidate "$scratch/run/evidence.md" 2>/dev/null)
    for value in "$CAND_DIGEST" "$CAND_COMMIT" 41 2026-12-10; do
        grep -qF -- "$value" <<<"$record" || broken "rollback_candidate record lacks $value: $record"
    done
}
migration_added_fails() {
    state ".deployments[0].metadata.annotations[\"constant-learning.github.io/commit\"] = \"$MIGRATED_COMMIT\""
    run candidate
    fails candidate_no_new_migration
}
# set the tags of the candidate's GHCR version
cand_tags() { state ".api[\"$ghcr\"] |= map(if .name == \"$CAND_DIGEST\" then .metadata.container.tags = $1 else . end)"; }
unknown_commit_fails() {
    local unknown
    unknown=$(printf '%040d' 9)
    state ".deployments[0].metadata.annotations[\"constant-learning.github.io/commit\"] = \"$unknown\""
    run candidate
    fails candidate_no_new_migration
    fresh
    cand_tags "[\"$unknown\"]"
    run candidate
    fails candidate_no_new_migration candidate_infisical_compatible
}
pre_infisical_candidate_fails() {
    cand_tags "[\"$OLD_COMMIT\"]"
    run candidate
    fails candidate_infisical_compatible
}
candidate_commit_comes_from_the_ghcr_tag() {
    local annotation='.spec.template.metadata.annotations["constant-learning.github.io/commit"]'
    # an annotation that names another commit is not trusted
    state ".replicasets[2]$annotation = \"$OLD_COMMIT\""
    run candidate
    passes "${candidate_checks[@]}"
    grep rollback_candidate "$scratch/run/evidence.md" 2>/dev/null | grep -qF -- "$CAND_COMMIT" ||
        broken 'the recorded commit is not the GHCR tag'
    fresh
    cand_tags "[\"$OLD_COMMIT\"]"
    run candidate
    fails candidate_infisical_compatible
}
untagged_or_ambiguous_candidate_fails() {
    local tags
    for tags in '[]' '["latest"]' '["1aa6fa3"]' '["candidate-1aa6fa3"]' "[\"x-candidate-$CAND_COMMIT\"]" \
        "[\"candidate-$CAND_COMMIT-x\"]" "[\"candidate-candidate-$CAND_COMMIT\"]" \
        "[\"$CAND_COMMIT\", \"$OLD_COMMIT\"]" "[\"candidate-$CAND_COMMIT\", \"$OLD_COMMIT\"]" \
        "[\"candidate-$CAND_COMMIT\", \"candidate-$OLD_COMMIT\"]"; do
        fresh
        cand_tags "$tags"
        run candidate
        fails candidate_no_new_migration candidate_infisical_compatible
    done
}
# candidate-build.yml tags candidate-<sha>; both forms of one SHA are one commit
candidate_prefixed_tag_is_the_same_commit() {
    local tags record
    for tags in "[\"candidate-$CAND_COMMIT\", \"latest\"]" "[\"$CAND_COMMIT\", \"candidate-$CAND_COMMIT\"]"; do
        fresh
        cand_tags "$tags"
        run candidate
        passes "${candidate_checks[@]}"
        record=$(grep rollback_candidate "$scratch/run/evidence.md" 2>/dev/null)
        grep -qF -- "commit=$CAND_COMMIT " <<<"$record" || broken "recorded commit is not the bare SHA: $record"
    done
    fresh
    cand_tags "[\"candidate-$OLD_COMMIT\"]"
    run candidate
    fails candidate_infisical_compatible
    fresh
    cand_tags "[\"candidate-$LIVE_COMMIT\"]"
    run candidate
    fails candidate_no_new_migration
}
equal_commits_with_different_digests_fail() {
    cand_tags "[\"$LIVE_COMMIT\"]"
    run candidate
    fails candidate_no_new_migration
}
missing_ghcr_fails() {
    state ".api[\"$ghcr\"] |= map(select(.name != \"$CAND_DIGEST\"))"
    run candidate
    fails candidate_in_ghcr
    fresh
    state ".api[\"$ghcr\"] = []"
    run candidate
    fails candidate_in_ghcr
    fresh
    state '.fail = ["packages/container"]'
    run candidate
    fails candidate_in_ghcr
}
no_candidate_fails() {
    state ".replicasets |= map(select(.spec.template.spec.containers[0].image | endswith(\"$LIVE_DIGEST\")))"
    run candidate
    fails "${candidate_checks[@]}"
    has 'rollback candidate: none, rollback blocked' || broken "no 'rollback blocked' line, $(show)"
    fresh
    state '.replicasets = []'
    run candidate
    fails "${candidate_checks[@]}"
    fresh
    state '.fail = ["get (rs|replicaset)"]'
    run candidate
    fails "${candidate_checks[@]}"
    fresh
    state '.replicasets[2].spec.template.spec.containers[0].image = "ghcr.io/heliospersonal/constant-learning:latest"
      | .replicasets |= map(select(.metadata.name != "constant-learning-1"))'
    run candidate
    fails candidate_in_history
}
unreadable_live_digest_fails() {
    state '.pods = []'
    run candidate
    fails candidate_in_history
}

# --- R5 and R6: owner-run; the script only judges the recorded results ------------------------

rollback_checks=(breakglass_rollback_timed breakglass_rollforward_timed breakglass_no_olympus_dependency)

rollback_within_15min_passes() {
    state '.context = "other"'
    run rollback-timing
    passes "${rollback_checks[@]}"
}
duration_over_15min_fails() {
    printf '1901\n' > "$scratch/run/input/T_healthy"
    run rollback-timing
    fails breakglass_rollback_timed
    fresh
    printf '2801\n' > "$scratch/run/input/T_forward_healthy"
    run rollback-timing
    fails breakglass_rollforward_timed
}
bad_or_missing_timestamp_fails() {
    local value
    for value in '' soon 999; do
        fresh
        printf '%s\n' "$value" > "$scratch/run/input/T_healthy"
        run rollback-timing
        fails breakglass_rollback_timed
    done
    fresh
    rm -f "$scratch/run/input/T_forward_healthy"
    run rollback-timing
    fails breakglass_rollforward_timed
}
olympus_dependency_not_confirmed_fails() {
    local change
    for change in '.owner_confirmed = false' '.olympus_api_replicas = 1' 'del(.olympus_api_replicas)'; do
        fresh
        input breakglass-olympus.json "$change"
        run rollback-timing
        fails breakglass_no_olympus_dependency
    done
    fresh
    rm -f "$scratch/run/input/breakglass-olympus.json"
    run rollback-timing
    fails breakglass_no_olympus_dependency
}
restore_within_60min_passes() {
    state '.context = "other"'
    run restore
    passes restore_timed rebuild_runbook_committed
}
restore_over_60min_fails() {
    printf '8601\n' > "$scratch/run/input/T1"
    run restore
    fails restore_timed
    fresh
    rm -f "$scratch/run/input/T0"
    run restore
    fails restore_timed
    fresh
    printf '4999\n' > "$scratch/run/input/T1"
    run restore
    fails restore_timed
}
restored_counts_mismatch_fails() {
    printf 'approval\t3\nartifact\t4\n' > "$scratch/run/input/counts_restored.tsv"
    run restore
    fails restore_timed
    fresh
    rm -f "$scratch/run/input/counts_restored.tsv"
    run restore
    fails restore_timed
    fresh
    rm -f "$scratch/run/input/counts_before.tsv"
    run restore
    fails restore_timed
    fresh
    : > "$scratch/run/input/counts_before.tsv"
    : > "$scratch/run/input/counts_restored.tsv"
    run restore
    fails restore_timed
}

# --- deliverables ----------------------------------------------------------------------------

runbooks_and_template_are_complete() {
    local file text
    file=$root/docs/runbooks/constant-learning-break-glass-rollback.md
    # shellcheck disable=SC2016
    for text in 'kubectl --context helios -n apps-production set image deployment/constant-learning "constant-learning=${PREVIOUS_IMAGE}"' \
        'rollout status deployment/constant-learning --timeout=8m' '/api/telegram/health' PUBLIC_HOST LIVE_DIGEST \
        '--replicas=0' '--replicas=1'; do
        grep -qF -- "$text" "$file" 2>/dev/null || broken "break-glass runbook lacks: $text"
    done
    file=$root/docs/runbooks/olympus-node-rebuild.md
    for text in 10.12.15.60 AZURE_TFSTATE_BACKEND 210 240 'a node loss can lose Olympus state'; do
        grep -qF -- "$text" "$file" 2>/dev/null || broken "node rebuild runbook lacks: $text"
    done
    file=$root/tests/delivery/evidence/t14-TEMPLATE.md
    for text in A0 A1 A2 A3 target_identity rollback_candidate T_start T_healthy T_forward_healthy T0 T1 NO-GO; do
        grep -qF -- "$text" "$file" 2>/dev/null || broken "evidence template lacks: $text"
    done
}

# The one-line guard of the rollback runbook that matches $1.
guard_line() { grep -E -- "$1" "$root/docs/runbooks/constant-learning-break-glass-rollback.md" | head -1; }
# Succeeds when the guard lets the shell continue with the given environment.
guard_continues() {
    local line=$1
    shift
    [[ $(env -i PATH="$PATH" "$@" bash -c "$line"$'\n''echo reached' 2>/dev/null) == *reached ]]
}
line_of() { grep -nE -- "$1" "$2" | head -1 | cut -d: -f1; }
rollback_runbook_guards_its_inputs() {
    local file=$root/docs/runbooks/constant-learning-break-glass-rollback.md line dir=$scratch/guard export_line preflight set_image
    export_line=$(line_of '^export T14_LIVE_AUTHORIZED=1' "$file")
    preflight=$(line_of 't14-verify\.sh preflight' "$file")
    set_image=$(line_of 'set image deployment' "$file")
    grep -qE '^export T14_INPUT_DIR=' "$file" || broken 'runbook does not export T14_INPUT_DIR'
    [[ -n "$export_line" && -n "$preflight" ]] && (( export_line < preflight )) ||
        broken 'runbook does not export T14_LIVE_AUTHORIZED=1 before preflight'

    line=$(guard_line '^(test|\[).*cl_before')
    mkdir -p "$dir"
    rm -f "$dir/cl_before"
    [[ -n "$line" ]] || { broken 'runbook has no one-line cl_before guard (starting with test or [)'; return; }
    ! guard_continues "$line" T14_INPUT_DIR="$dir" || broken "guard continues without cl_before: $line"
    printf 'generation=7\n' > "$dir/cl_before"
    guard_continues "$line" T14_INPUT_DIR="$dir" || broken "guard stops with cl_before present: $line"
    (( $(line_of '^(test|\[).*cl_before' "$file") < set_image )) || broken 'cl_before guard comes after set image'

    line=$(guard_line '^(test|\[).*(LIVE_DIGEST.*!=.*PREVIOUS_IMAGE|PREVIOUS_IMAGE.*!=.*LIVE_DIGEST)')
    [[ -n "$line" ]] || { broken 'runbook has no one-line guard that LIVE_DIGEST differs from PREVIOUS_IMAGE'; return; }
    guard_continues "$line" LIVE_DIGEST="$LIVE_DIGEST" PREVIOUS_IMAGE="$image@$CAND_DIGEST" ||
        broken "guard stops on different digests: $line"
    ! guard_continues "$line" LIVE_DIGEST="$LIVE_DIGEST" PREVIOUS_IMAGE="$image@$LIVE_DIGEST" ||
        broken "guard continues on equal digests: $line"
}
node_runbook_restore_is_executable() {
    local file=$root/docs/runbooks/olympus-node-rebuild.md text create restore bootstrap roles
    for text in '-var=olympus_control_plane_enabled=false' '-var=olympus_backup_suspended=true' set_id slot-0 slot-1 slot-2 \
        db_dump.sha256 artifacts.sha256; do
        grep -qF -- "$text" "$file" || broken "node rebuild runbook lacks: $text"
    done
    grep -qE 'slot-[^ ]*/manifest\.json' "$file" || broken 'runbook does not say how to read SET_ID from a slot manifest.json'
    # olympus-bootstrap.sql creates the olympus schema, which the dump creates too: restore first.
    roles=$(line_of 'CREATE ROLE|ensure_roles' "$file")
    create=$(line_of 'CREATE DATABASE production_olympus' "$file")
    restore=$(line_of 'restore\.sh' "$file")
    bootstrap=$(line_of 'olympus-bootstrap\.sql' "$file")
    [[ -n "$roles" && -n "$create" && -n "$restore" && -n "$bootstrap" ]] &&
        (( roles < restore && create < restore && restore < bootstrap )) ||
        broken 'order must be: roles (CREATE ROLE) and CREATE DATABASE production_olympus, restore.sh, olympus-bootstrap.sql'
    # the manifest holds only the hashes and sizes of the two encrypted files and the schema version
    ! grep -iE '(row counts?|artifact checksums?).*manifest' "$file" >/dev/null ||
        broken 'runbook compares row counts or artifact checksums with the manifest, which holds neither'
}
rollback_runbook_stops_on_empty_live_digest() {
    local file=$root/docs/runbooks/constant-learning-break-glass-rollback.md dir=$scratch/guard block
    # the guard part of the roll back step: its bash block up to the first kubectl command
    block=$(awk '/^```bash$/{inside=1; block=""; next}
        /^```$/{if (inside && block ~ /!=/ && block ~ /cl_before/) {printf "%s", block; exit} inside=0; next}
        inside{block=block $0 "\n"}' "$file" | sed '/^kubectl /,$d')
    [[ -n "$block" ]] || { broken 'no bash block with the guards'; return; }
    mkdir -p "$dir"
    printf 'generation=7\n' > "$dir/cl_before"
    local -a env_ok=(T14_INPUT_DIR="$dir" PUBLIC_HOST=host PREVIOUS_IMAGE="$image@$CAND_DIGEST")
    guard_continues "$block" "${env_ok[@]}" LIVE_DIGEST="$LIVE_DIGEST" || broken 'the guards stop on valid inputs'
    ! guard_continues "$block" "${env_ok[@]}" LIVE_DIGEST= || broken 'the guards continue with an empty LIVE_DIGEST'
    ! guard_continues "$block" "${env_ok[@]}" || broken 'the guards continue with LIVE_DIGEST unset'
    # shellcheck disable=SC2016 # literal text of the runbook
    grep -qF ': "${LIVE_DIGEST:?' <<<"$block" || broken 'the guards lack : "${LIVE_DIGEST:?}"'
}
rollback_runbook_warns_about_the_commit_column() {
    local file=$root/docs/runbooks/constant-learning-break-glass-rollback.md
    grep -iE 'commit column' "$file" | grep -iF 'set image' | grep -qiE 'wrong|stale|unreliable' ||
        broken 'no line says the commit column is wrong for ReplicaSets created by set image'
    grep -iE 'commit column' "$file" | grep -qF rollback_candidate ||
        broken 'that line does not send the reader to the recorded rollback_candidate line'
}
# lines of the runbook section "## <number>." that start a terraform <verb> command
terraform_lines() {
    awk -v number="$1" '/^## /{section=$2} number == "" || section == number "."' \
        "$root/docs/runbooks/olympus-node-rebuild.md" | grep -E "^[[:space:]]*terraform( -chdir=[^ ]+)? $2( |\$)"
}
node_runbook_applies_only_saved_plans() {
    local file=$root/docs/runbooks/olympus-node-rebuild.md line out last outs=' ' applies=0 removals=0
    while IFS= read -r line; do
        [[ -n "$line" ]] || continue
        out=$(grep -oE -- '-out=[^ ]+' <<<"$line" | head -1)
        out=${out#-out=}
        [[ -n "$out" ]] || { broken "plan without -out: $line"; continue; }
        outs+="${out//\"/} "
    done <<<"$(terraform_lines '' plan)"
    while IFS= read -r line; do
        [[ -n "$line" ]] || continue
        applies=$((applies + 1))
        last=${line##* }
        last=${last//\"/}
        [[ "$last" != -* && "$outs" == *" $last "* ]] || broken "apply of something other than a saved plan: $line"
        removals=$(grep -E '^[[:space:]]*rm ' "$file" | tr -d '"' | grep -cF -- "$last")
    done <<<"$(terraform_lines '' apply)"
    (( applies >= 2 )) || broken "expected a saved-plan apply for stage 1 and stage 2, found $applies"
    (( removals >= applies )) || broken 'each applied plan file must be deleted with rm'
    grep -qE 'mktemp|umask 077' "$file" || broken 'the plan file is not created private (mktemp or umask 077)'
    ! grep -qE 'terraform( -chdir=[^ ]+)? apply *(`|$)|-auto-approve' "$file" || broken 'the runbook has a bare apply'
    # shellcheck disable=SC2016 # literal text of the runbook
    ! grep -E '`terraform [^`]*(plan|apply)' "$file" | grep -vqE -- '-out=' ||
        broken 'an inline terraform plan or apply command is not the saved-plan form'
    for line in 3 5; do
        terraform_lines "$line" plan | grep -qF -- '-var=olympus_backup_suspended=true' ||
            broken "section $line: its terraform plan lacks -var=olympus_backup_suspended=true"
    done
    terraform_lines 3 plan | grep -qF -- '-var=olympus_control_plane_enabled=false' ||
        broken 'section 3: stage 1 plan lacks -var=olympus_control_plane_enabled=false'
}
template_names_new_inputs() {
    local text
    for text in T14_DISPATCH_AUTHORIZED counts_before.tsv counts_restored.tsv; do
        grep -qF -- "$text" "$root/tests/delivery/evidence/t14-TEMPLATE.md" || broken "evidence template lacks: $text"
    done
}

# --- run -------------------------------------------------------------------------------------

failures=0
for test in skip_without_helios_context skip_without_authorization unknown_phase_is_usage_error \
    preflight_records_cl_before preflight_failed_reads_fail \
    workflow_passes workflow_disabled_fails workflow_missing_or_unreadable_fails successful_run_fails \
    successful_run_beyond_five_fails no_run_fails failed_run_list_fails last_run_other_job_failure_fails \
    unfinished_last_run_fails legacy_passes_with_t13_inputs probe_exit_1_fails missing_t13_input_fails \
    legacy_without_dispatch_opt_in_is_skipped legacy_records_check_tokens probe_exit_0_without_clean_tokens_fails \
    service_mismatch_fails target_file_mismatch_fails \
    extra_effective_rule_fails unreadable_effective_rules_fail wrong_role_ref_fails group_or_user_binding_fails \
    own_objects_and_creation_denied \
    expected_admission_matches_reviewed_policy policy_drift_is_no_go null_generation_is_no_go \
    candidate_commit_comes_from_the_ghcr_tag untagged_or_ambiguous_candidate_fails \
    equal_commits_with_different_digests_fail restored_counts_mismatch_fails \
    rollback_runbook_guards_its_inputs node_runbook_restore_is_executable template_names_new_inputs \
    candidate_prefixed_tag_is_the_same_commit rollback_runbook_stops_on_empty_live_digest \
    rollback_runbook_warns_about_the_commit_column node_runbook_applies_only_saved_plans \
    identity_passes_and_is_recorded host_mismatch_fails digest_mismatch_fails wrong_shape_or_unhealthy_fails \
    scope_passes_and_probes_every_row expected_rules_match_release_fixture extra_verb_fails \
    extra_or_missing_binding_fails yes_on_neighbor_fails unenforceable_scope_blocks empty_neighbor_list_fails \
    failed_neighbor_list_fails unexpected_can_i_answer_fails \
    admission_passes missing_enforcement_evidence_is_no_go expired_identity_is_no_go \
    missing_agent_network_evidence_is_no_go \
    candidate_passes_and_is_recorded migration_added_fails unknown_commit_fails pre_infisical_candidate_fails \
    missing_ghcr_fails no_candidate_fails unreadable_live_digest_fails \
    rollback_within_15min_passes duration_over_15min_fails bad_or_missing_timestamp_fails \
    olympus_dependency_not_confirmed_fails restore_within_60min_passes restore_over_60min_fails \
    runbooks_and_template_are_complete; do
    case_failed=0
    rm -rf -- "$scratch/run"
    : > "$scratch/case.err"
    fresh
    exec 3>&2 2>> "$scratch/case.err"
    "$test"
    invariants
    exec 2>&3 3>&-
    if (( case_failed )); then
        failures=$((failures + 1))
        printf 'not ok %s\n' "$test"
        head -4 "$scratch/case.err"
    else
        printf 'ok %s\n' "$test"
    fi
done
if (( failures )); then printf '%s case(s) failed\n' "$failures" >&2; exit 1; fi
