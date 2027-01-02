import difflib
import json
import os
import re
import subprocess
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TF_DIR = os.path.join(REPO_ROOT, "terraform")
VARIABLES_PATH = os.path.join(TF_DIR, "variables.tf")
QUALIFY_PATH = os.path.join(TF_DIR, "openobserve_qualify.tf")
VALUES_PATH = os.path.join(TF_DIR, "values", "alloy-qualify-values.yaml")
DEPLOY_PATH = os.path.join(REPO_ROOT, ".github", "workflows", "deploy.yml")
SECRETS_DOC = os.path.join(REPO_ROOT, "docs", "GITHUB_SECRETS.md")
QUALIFICATION_DOC = os.path.join(REPO_ROOT, "docs", "OPENOBSERVE_QUALIFICATION.md")
DELIVERY_DIR = os.path.dirname(os.path.abspath(__file__))
ENABLEMENT_PATH = os.path.join(DELIVERY_DIR, "enablement.json")
PINS_PATH = os.path.join(DELIVERY_DIR, "pins.json")
BASE = "b43be33"
# Merge commit of T7 PR1: the reference for the variables.tf guard.
PINNED_VARIABLES_COMMIT = "fd684f5"
REVIEWED_OLLAMA_LIMIT_COMMIT = "bf2b0f5c69f15f2a8d4c2b02a72c2b7ccf4e8f58"
FLAGS = ("openobserve_enabled", "openobserve_qualify_enabled", "openobserve_heartbeat_enabled")

ALLOY = ("helm_release", "alloy_qualify")
DEPLOYMENT = ("kubernetes_deployment_v1", "qualify_heartbeat")
SECRET = ("kubernetes_secret_v1", "openobserve_heartbeat")
CRONJOB = ("kubernetes_cron_job_v1", "openobserve_heartbeat")
GATES = {
    ALLOY: "var.openobserve_qualify_enabled ? 1 : 0",
    DEPLOYMENT: "var.openobserve_qualify_enabled ? 1 : 0",
    SECRET: "var.openobserve_heartbeat_enabled ? 1 : 0",
    CRONJOB: "var.openobserve_heartbeat_enabled ? 1 : 0",
}
NEW_FILES = [QUALIFY_PATH, VALUES_PATH, SECRETS_DOC, QUALIFICATION_DOC]
SECRET_LIKE = re.compile(r"""(?i)(password|secret|token|api_key)\s*[:=]\s*["']?[A-Za-z0-9+/_-]{12,}""")
GRAFANA_CLOUD = re.compile(r'(?i)grafana_cloud|grafanacloud|tempo|loki\.write\s+"grafanacloud"')

HEADER = re.compile(r'([A-Za-z_][\w-]*)((?:[ \t]+"[^"\n]*")*)[ \t]*\{')
ATTRIBUTE = r'(?m)^[ \t]*%s[ \t]*=[ \t]*(.*?)[ \t]*$'


def _scan(text, mask_strings):
    """Blank comments; optionally replace string interiors with '_'.

    Output has the same length and newlines as the input, so offsets match
    between the raw copy (literal values intact) and the masked copy (braces
    and keywords inside strings invisible to the block parser).
    """
    out = list(text)
    n = len(text)
    i = 0
    while i < n:
        if text.startswith("/*", i):
            end = text.find("*/", i + 2)
            end = n if end < 0 else end + 2
            _blank(out, i, end)
            i = end
        elif text[i] == "#" or text.startswith("//", i):
            end = text.find("\n", i)
            end = n if end < 0 else end
            _blank(out, i, end)
            i = end
        elif text[i] == '"':
            i += 1
            while i < n and text[i] not in '"\n':
                step = 2 if text[i] == "\\" and i + 1 < n and text[i + 1] != "\n" else 1
                if mask_strings:
                    for k in range(i, min(i + step, n)):
                        out[k] = "_"
                i += step
            i += 1  # closing quote
        else:
            i += 1
    return "".join(out)


def _blank(out, start, end):
    for k in range(start, end):
        if out[k] != "\n":
            out[k] = " "


def _close_index(masked, open_index):
    depth = 0
    for k in range(open_index, len(masked)):
        if masked[k] == "{":
            depth += 1
        elif masked[k] == "}":
            depth -= 1
            if depth == 0:
                return k
    raise AssertionError("unbalanced braces in terraform file")


def _blocks(raw, masked):
    """Top-level blocks of an HCL text, as dicts with type, labels, body (raw) and inner (masked)."""
    found = []
    pos = 0
    while True:
        m = HEADER.search(masked, pos)
        if m is None:
            return found
        if masked.count("{", 0, m.start()) == masked.count("}", 0, m.start()):
            close = _close_index(masked, m.end() - 1)
            labels = re.findall(r'"([^"\n]*)"', raw[m.start(2):m.end(2)])
            found.append({
                "type": m.group(1),
                "labels": tuple(labels),
                "body": raw[m.end():close],
                "inner": masked[m.end():close],
            })
            pos = close + 1
        else:
            pos = m.end()


def _flat(raw, masked):
    """The same text with everything inside nested { } blanked, so attributes of one block are visible alone."""
    out_raw, out_masked = [], []
    depth = 0
    for r, m in zip(raw, masked):
        if m == "{":
            depth += 1
        if depth:
            out_raw.append("\n" if r == "\n" else " ")
            out_masked.append("\n" if m == "\n" else " ")
        else:
            out_raw.append(r)
            out_masked.append(m)
        if m == "}":
            depth -= 1
    return "".join(out_raw), "".join(out_masked)


def _attr(block, name):
    """Raw right-hand side of a top-level one-line attribute of a block, or None."""
    flat_raw, flat_masked = _flat(block["body"], block["inner"])
    m = re.search(ATTRIBUTE % re.escape(name), flat_masked)
    return None if m is None else flat_raw[m.start(1):m.end(1)]


def _children(block, kind):
    return [b for b in _blocks(block["body"], block["inner"]) if b["type"] == kind]


def _top_blocks(path):
    if not os.path.isfile(path):
        raise AssertionError("%s does not exist" % os.path.relpath(path, REPO_ROOT))
    with open(path) as fh:
        text = fh.read()
    return _blocks(_scan(text, False), _scan(text, True))


def _variable(name):
    for block in _top_blocks(VARIABLES_PATH):
        if block["type"] == "variable" and block["labels"] == (name,):
            return block
    raise AssertionError("variable %s is not declared in terraform/variables.tf" % name)


def _resource(key):
    for block in _top_blocks(QUALIFY_PATH):
        if block["type"] == "resource" and block["labels"] == key:
            return block
    raise AssertionError("resource %s.%s is not declared in terraform/openobserve_qualify.tf" % key)


def _read(path):
    if not os.path.isfile(path):
        raise AssertionError("%s does not exist" % os.path.relpath(path, REPO_ROOT))
    with open(path) as fh:
        return fh.read()


def _git(*args):
    return subprocess.run(("git",) + args, cwd=REPO_ROOT, check=True,
                          stdout=subprocess.PIPE, universal_newlines=True).stdout


def _norm(text):
    """Undo HCL string escapes for quotes and collapse whitespace, so a shell text compares by content."""
    text = text.replace('\\"', '"').replace("\\n", " ")
    return re.sub(r"\s+", " ", text).strip()


def _map(body, name):
    """Key/value pairs of a one-line-per-key map attribute such as limits = { cpu = "50m" }."""
    m = re.search(r"\b%s\s*=\s*\{([^}]*)\}" % name, body)
    if m is None:
        return None
    return dict(re.findall(r'(\w+)\s*=\s*"([^"]*)"', m.group(1)))


HEARTBEAT_LOOP = r"""while true; do
  T=$(date +%s)000000000
  curl -fsS --max-time 5 -X POST -H 'Content-Type: application/json' http://grafana-alloy-qualify.monitoring.svc.cluster.local:4318/v1/metrics -d "$(printf '{"resourceMetrics":[{"resource":{"attributes":[{"key":"service.name","value":{"stringValue":"qualify-heartbeat"}},{"key":"olympus.scope","value":{"stringValue":"platform"}}]},"scopeMetrics":[{"scope":{"name":"qualify"},"metrics":[{"name":"olympus_qualify_heartbeat","gauge":{"dataPoints":[{"asInt":"1","timeUnixNano":"%s"}]}}]}]}]}' "$T")" || true
  sleep 15
done"""
CRON_COMMAND = ('curl -fsS --max-time 10 --retry 5 --retry-delay 3 --retry-connrefused '
                'http://openobserve.monitoring.svc.cluster.local:5080/healthz '
                '&& curl -fsS --max-time 10 --retry 3 --retry-delay 3 "$HEARTBEAT_URL"')
FANOUT_VARIABLES = {
    "openobserve_url": '"http://openobserve.monitoring.svc.cluster.local:5080"',
    "openobserve_org": '"default"',
    "candidate_scope_regex": '"^(platform)$"',
    "retry_max_elapsed": '"60s"',
    "queue_size": "1000",
    "otlp_encoding": '"proto"',
}
NEW_SECRETS = {
    "OPENOBSERVE_ROOT_USER_EMAIL": "TF_VAR_openobserve_root_user_email",
    "OPENOBSERVE_ROOT_USER_PASSWORD": "TF_VAR_openobserve_root_user_password",
    "OPENOBSERVE_HEARTBEAT_URL": "TF_VAR_openobserve_heartbeat_url",
}
HEADINGS = ["Scope", "Parity", "Private query scope", "Notifications",
            "External heartbeat", "Restore", "Holds", "Public access"]


class QualifyStaticTests(unittest.TestCase):

    def test_flag_defaults_match_enablement_record(self):
        with open(ENABLEMENT_PATH) as fh:
            record = json.load(fh)
        for key in ("openobserve_qualify_enabled", "openobserve_heartbeat_enabled"):
            with self.subTest(variable=key):
                self.assertIn(key, record, "enablement.json must record %s" % key)
                self.assertIs(type(record[key]), bool, "enablement.json must record a JSON boolean")
                block = _variable(key)
                self.assertEqual(_attr(block, "type"), "bool")
                self.assertEqual(_attr(block, "default"), "true" if record[key] else "false")
        with self.subTest(variable="openobserve_heartbeat_url"):
            block = _variable("openobserve_heartbeat_url")
            self.assertEqual(_attr(block, "type"), "string")
            self.assertEqual(_attr(block, "default"), '""')
            self.assertEqual(_attr(block, "sensitive"), "true")

    def test_every_qualify_resource_is_gated_by_count(self):
        resources = [b for b in _top_blocks(QUALIFY_PATH) if b["type"] == "resource"]
        self.assertEqual(sorted(b["labels"] for b in resources), sorted(GATES),
                         "openobserve_qualify.tf must declare exactly the four qualification resources")
        for block in resources:
            with self.subTest(resource=".".join(block["labels"])):
                self.assertEqual(_attr(block, "count"), GATES[block["labels"]])

    def test_deploy_env_wiring_is_secrets_only(self):
        def env_block(text, opening, indent):
            # The wiring under guard is the shared env block; test_protected_files pins the rest by hash.
            lines = text.splitlines()
            block = []
            for line in lines[lines.index(opening) + 1:]:
                if line and not line.startswith(indent):
                    break
                if line.strip():
                    block.append(line.strip())
            return block

        base = env_block(_git("show", "%s:.github/workflows/deploy.yml" % BASE), "env:", "  ")
        current = env_block(_read(DEPLOY_PATH), "    env: &terraform_env", "      ")
        added, removed = [], []
        for line in difflib.unified_diff(base, current, lineterm="", n=0):
            if line.startswith(("+++", "---", "@@")):
                continue
            (added if line.startswith("+") else removed).append(line[1:])
        expected = ["%s: ${{ secrets.%s }}" % (tf_var, secret) for secret, tf_var in NEW_SECRETS.items()]
        # The Infisical operator identity (terraform/infisical.tf).
        expected += ["TF_VAR_infisical_%s: ${{ secrets.INFISICAL_OPERATOR_%s }}" % (name, name.upper())
                     for name in ("client_id", "client_secret")]
        # T9 retires the seven Grafana Cloud env lines; nothing else may be lost or changed
        removed = [ln for ln in removed if not re.match(r"TF_VAR_grafana_cloud_\w+: \$\{\{ secrets\.GRAFANA_CLOUD_\w+ \}\}$", ln)]
        self.assertEqual(removed, [], "deploy.yml must not lose or change any base line")
        self.assertEqual(sorted(added), sorted(expected),
                         "the only added deploy.yml lines must be the listed secret env lines")
        self.assertNotRegex("\n".join(added), r"\bvars\.", "no flag may be wired to GitHub variables")

    def test_deploy_sets_no_terraform_variable_outside_the_env_block(self):
        lines = _read(DEPLOY_PATH).splitlines()
        # The shared env block is the only place with deeper `TF_VAR_...:` keys.
        outside = [ln.strip() for ln in lines if ("TF_VAR_" in ln or re.search(r"\s-var\b", ln))
                   and not re.match(r"      TF_VAR_\w+: ", ln)]
        kubeconfig = 'echo "TF_VAR_kubeconfig_path=$HOME/.kube/config" >> $GITHUB_ENV'
        self.assertEqual(set(outside), {kubeconfig})
        self.assertNotRegex(_read(os.path.join(REPO_ROOT, "scripts", "protect-terraform-plan.sh")),
                            r"TF_VAR_|\s-var\b")

    def test_qualify_values_use_fanout_and_no_grafana_cloud(self):
        tf = _read(QUALIFY_PATH)
        values = _read(VALUES_PATH)
        m = re.search(r'templatefile\(\s*"\$\{path\.module\}/values/alloy-fanout\.alloy\.tftpl"\s*,\s*\{(.*?)\}\s*\)',
                      tf, re.S)
        self.assertIsNotNone(m, "openobserve_qualify.tf must templatefile alloy-fanout.alloy.tftpl")
        passed = dict(re.findall(r"(?m)^\s*(\w+)\s*=\s*(.*?)\s*$", m.group(1)))
        self.assertEqual(sorted(passed), sorted(FANOUT_VARIABLES), "exactly the six T6 variables")
        for name, value in sorted(FANOUT_VARIABLES.items()):
            with self.subTest(variable=name):
                self.assertEqual(passed[name], value)
        self.assertRegex(tf, r'templatefile\(\s*"\$\{path\.module\}/values/alloy-qualify-values\.yaml"')
        self.assertRegex(tf, r"fanout_config\s*=\s*indent\(\s*6\s*,\s*templatefile\(")
        self.assertRegex(values, r"(?m)^ {6}\$\{fanout_config\}\s*$",
                         "the values file must carry ${fanout_config} at column 6")
        for label, text in (("openobserve_qualify.tf", tf), ("alloy-qualify-values.yaml", values)):
            with self.subTest(file=label):
                self.assertIsNone(GRAFANA_CLOUD.search(text), "%s must not mention Grafana Cloud" % label)

    def test_heartbeat_cronjob_command_and_schedule(self):
        cron = _resource(CRONJOB)["body"]
        flat = _norm(cron)
        self.assertRegex(flat, r'schedule\s*=\s*"\* \* \* \* \*"')
        self.assertRegex(flat, r'concurrency_policy\s*=\s*"Forbid"')
        self.assertRegex(flat, r"failed_jobs_history_limit\s*=\s*1\b")
        self.assertRegex(flat, r"successful_jobs_history_limit\s*=\s*1\b")
        self.assertIn('image = "curlimages/curl:8.11.1"', flat)
        self.assertIn(CRON_COMMAND, flat, "the CronJob must run the health check and then the ping")
        self.assertRegex(flat, r'name\s*=\s*"HEARTBEAT_URL"')
        self.assertRegex(flat, r'secret_key_ref\s*\{\s*name\s*=\s*"openobserve-heartbeat"\s*key\s*=\s*"url"')
        secret = _resource(SECRET)
        self.assertRegex(_norm(secret["body"]), r'name\s*=\s*"openobserve-heartbeat"')
        self.assertRegex(_norm(secret["body"]), r"\burl\s*=\s*var\.openobserve_heartbeat_url\b")
        pres = [p for lc in _children(secret, "lifecycle") for p in _children(lc, "precondition")]
        self.assertEqual(len(pres), 1, "the heartbeat secret needs one precondition")
        condition = _attr(pres[0], "condition") or ""
        self.assertIn("var.openobserve_heartbeat_url", condition)
        self.assertIn("https://", condition, "the precondition must require an https:// URL")

    def test_no_secret_values_committed(self):
        for path in NEW_FILES:
            with self.subTest(file=os.path.relpath(path, REPO_ROOT)):
                self.assertIsNone(SECRET_LIKE.search(_read(path)))

    def test_qualify_heartbeat_deployment_matches_contract(self):
        block = _resource(DEPLOYMENT)
        body = _norm(block["body"])
        self.assertRegex(body, r'name\s*=\s*"qualify-heartbeat"')
        self.assertRegex(body, r'namespace\s*=\s*"monitoring"')
        self.assertRegex(body, r'\breplicas\s*=\s*"?1"?')
        self.assertIn('image = "curlimages/curl:8.11.1"', body)
        self.assertEqual(_map(body, "requests"), {"cpu": "10m", "memory": "16Mi"})
        self.assertEqual(_map(body, "limits"), {"cpu": "50m", "memory": "32Mi"})
        self.assertRegex(body, r'command\s*=\s*\["/bin/sh",\s*"-c"\]')
        self.assertIn(_norm(HEARTBEAT_LOOP), body, "args must carry the exact heartbeat loop")

    def test_qualify_release_pins(self):
        release = _resource(ALLOY)
        with open(PINS_PATH) as fh:
            pin = json.load(fh)["alloy"]["chart"]
        expected = {
            "name": '"grafana-alloy-qualify"',
            "namespace": '"monitoring"',
            "repository": '"https://grafana.github.io/helm-charts"',
            "chart": '"alloy"',
            "version": '"%s"' % pin,
            "wait": "true",
            "wait_for_jobs": "true",
            "timeout": "600",
        }
        self.assertEqual(pin, "1.16.0")
        for attr, value in sorted(expected.items()):
            with self.subTest(attribute=attr):
                self.assertEqual(_attr(release, attr), value)
        values = _read(VALUES_PATH)
        for env, key in (("OPENOBSERVE_USER", "ZO_ROOT_USER_EMAIL"), ("OPENOBSERVE_PASSWORD", "ZO_ROOT_USER_PASSWORD")):
            with self.subTest(env=env):
                m = re.search(r'name:\s*"?%s"?\s*\n(.*?)(?=\n\s*-\s*name:|\Z)' % env, values, re.S)
                self.assertIsNotNone(m, "extraEnv must define %s" % env)
                self.assertRegex(m.group(1), r'name:\s*"?openobserve-root"?')
                self.assertRegex(m.group(1), r'key:\s*"?%s"?' % key)
        self.assertRegex(values, r'name:\s*"?otlp-http"?\s*\n\s*port:\s*4318\b')
        self.assertIn("0.0.0.0:4318", values)
        self.assertIsNone(GRAFANA_CLOUD.search(values), "no Grafana Cloud exporter")

    def test_qualify_requires_openobserve_enabled(self):
        release = _resource(ALLOY)
        lifecycles = _children(release, "lifecycle")
        self.assertEqual(len(lifecycles), 1, "alloy_qualify needs exactly one lifecycle block")
        preconditions = _children(lifecycles[0], "precondition")
        self.assertEqual(len(preconditions), 1, "the lifecycle block needs exactly one precondition")
        pre = preconditions[0]
        self.assertIn("var.openobserve_enabled", _attr(pre, "condition") or "")
        message = _attr(pre, "error_message") or ""
        self.assertTrue(message.startswith('"') and message.endswith('"'),
                        "error_message must be a plain string literal")
        text = message[1:-1]
        self.assertIn("openobserve_qualify_enabled", text)
        self.assertIn("openobserve_enabled", text)
        self.assertNotIn("${", text, "error_message must not interpolate any value")

    def test_variables_tf_changes_are_flag_flips_or_appends(self):
        # Keep the original prefix, including the exact owner-approved Ollama amendment.
        flag = re.compile(r'(variable\s+"(?:%s)"\s*\{[^}]*?\bdefault\s*=\s*)(?:true|false)'
                          % "|".join(FLAGS))
        pinned_text = _git("show", "%s:terraform/variables.tf" % PINNED_VARIABLES_COMMIT)
        self.assertEqual(len(flag.findall(pinned_text)), 3)
        ollama = re.compile(r'variable "ollama_cpu_limit" \{.*?\n\}', re.S)
        amended_text = _git("show", "%s:terraform/variables.tf" % REVIEWED_OLLAMA_LIMIT_COMMIT)
        amended_block = ollama.search(amended_text)
        self.assertIsNotNone(amended_block, "reviewed Ollama CPU limit must exist")
        pinned_text, replacements = ollama.subn(lambda _: amended_block.group(0), pinned_text)
        self.assertEqual(replacements, 1, "original Ollama CPU limit must exist exactly once")
        # T9 deletes the seven grafana_cloud_* variables.
        stripped = re.sub(r'variable\s+"grafana_cloud_\w+"\s*\{[^}]*\}\n\n?', "", pinned_text)
        pinned = flag.sub(r"\1FLAG", stripped)
        full_pinned = flag.sub(r"\1FLAG", pinned_text)
        current = flag.sub(r"\1FLAG", _read(VARIABLES_PATH))
        self.assertTrue(current.startswith(pinned) or current.startswith(full_pinned),
                        "variables.tf must keep its reviewed prefix except for the three flag defaults")

    def test_qualification_record_headings(self):
        text = _read(QUALIFICATION_DOC)
        headings = re.findall(r"(?m)^##[ \t]+(.*?)[ \t]*$", text)
        self.assertEqual(headings, HEADINGS)
        self.assertIsNone(SECRET_LIKE.search(text), "the record must hold no secret value")
        self.assertIsNone(re.search(
            r"(?i)https?://\S*([0-9a-f]{8}-[0-9a-f]{4}-|token=|key=|secret|/[A-Za-z0-9_-]{24,})", text),
            "the record must hold no URL that carries a token")

    def test_qualification_alloy_is_retired(self):
        # Retired 2026-12-19: the flag is off by default, the code stays dormant behind count.
        with open(ENABLEMENT_PATH) as fh:
            record = json.load(fh)
        self.assertIs(record.get("openobserve_qualify_enabled"), False,
                      "enablement.json must record openobserve_qualify_enabled as false")
        for key in ("openobserve_enabled", "openobserve_heartbeat_enabled", "openobserve_ingress_enabled"):
            with self.subTest(flag=key):
                self.assertIs(record.get(key), True, "%s must stay true" % key)
        block = _variable("openobserve_qualify_enabled")
        self.assertEqual(_attr(block, "default"), "false")
        self.assertEqual(_attr(_variable("openobserve_heartbeat_enabled"), "default"), "true")
        for resource in (ALLOY, DEPLOYMENT):
            with self.subTest(resource=".".join(resource)):
                blocks = [b for b in _top_blocks(QUALIFY_PATH)
                          if b["type"] == "resource" and b["labels"] == resource]
                self.assertEqual(len(blocks), 1)
                self.assertEqual(_attr(blocks[0], "count"), "var.openobserve_qualify_enabled ? 1 : 0")
        text = _read(QUALIFICATION_DOC)
        self.assertRegex(text, r"(?im)^.*qualification Alloy.*retired.*2026-12-19.*$",
                         "the record must say the qualification Alloy was retired on 2026-12-19")
        line = re.search(r"(?im)^.*retired.*2026-12-19.*$", text).group(0).lower()
        for part in ("flag", "destroy", "unchanged"):
            self.assertIn(part, line, "the retirement line must mention %s" % part)

    def test_github_secrets_doc_lists_new_secrets(self):
        text = _read(SECRETS_DOC)
        for name in NEW_SECRETS:
            with self.subTest(secret=name):
                lines = [l for l in text.splitlines() if name in l]
                self.assertTrue(lines, "%s must be listed" % name)
                for line in lines:
                    self.assertNotRegex(line, r"https?://", "names only, no values")
                    self.assertNotRegex(line, r"%s\s*[:=]\s*\S{8,}" % name)
        self.assertIsNone(SECRET_LIKE.search(text))


if __name__ == "__main__":
    unittest.main()
