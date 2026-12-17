"""Wiring of the T6 fan-out into the live Alloy (platform-foundation/T8, wiring pull request).

Static checks on Terraform and the Alloy values file, a rendering check through the repo's
tftpl helper, and real `terraform plan` runs in a scratch directory for the two validations.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

import tftpl

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(TESTS_DIR))
FIXTURES = os.path.join(TESTS_DIR, "fixtures")
BASE_YAML = os.path.join(FIXTURES, "alloy-values.base.yaml")
BASE_SHA = os.path.join(FIXTURES, "alloy-values.base.sha")
BASE_FIXTURE_KEY = "tests/delivery/fixtures/alloy-values.base.yaml"
VALUES_REL = "terraform/values/alloy-values.yaml"
VALUES_PATH = os.path.join(REPO_ROOT, VALUES_REL)
MONITORING_REL = "terraform/monitoring.tf"
MONITORING_PATH = os.path.join(REPO_ROOT, MONITORING_REL)
VARIABLES_PATH = os.path.join(REPO_ROOT, "terraform", "variables.tf")
FANOUT_TFTPL = os.path.join(REPO_ROOT, "terraform", "values", "alloy-fanout.alloy.tftpl")
MANIFEST_PATH = os.path.join(TESTS_DIR, "protected_files.json")
ENABLEMENT_PATH = os.path.join(TESTS_DIR, "enablement.json")

VAR = "openobserve_fanout_scopes"
ORIGINAL_VARS = {
    "prometheus_url": "https://prom.example/api/prom",
    "prometheus_user": "111",
    "grafana_cloud_api_token": "token-placeholder",
    "loki_url": "https://loki.example/loki/api/v1/push",
    "loki_user": "222",
    "tempo_url": "tempo.example:443",
    "tempo_user": "333",
}
NEW_VARS = ("fanout_config", "fanout_otlp_outputs", "fanout_scrape_receiver",
            "fanout_log_receiver", "alloy_extra_env")
GATE_INPUT = "otelcol.processor.filter.candidate_gate.input"
SCRAPE_RECEIVER = "prometheus.relabel.candidate_scrape.receiver"
LOG_RECEIVER = "loki.process.candidate_pod_logs.receiver"
SIX_SCRAPES = ("alloy", "cadvisor", "kube_state_metrics", "node_exporter", "nginx_ingress", "redis")
ALLOWLIST_RULE = re.compile(r'^\s*regex\s*=\s*"overflow-webapp"\s*$', re.MULTILINE)
ALLOWLIST_RULE_ANY = re.compile(r'^\s*regex\s*=\s*"(overflow-webapp[^"]*)"\s*$', re.MULTILINE)
L1_ALLOWLIST = "overflow-webapp|constant-learning"

# The exact HCL of the locals block, Contract A item 2 (compared after collapsing whitespace).
EXPECTED_LOCALS = r'''locals {
  fanout_scopes          = var.openobserve_fanout_scopes
  fanout_on              = length(local.fanout_scopes) > 0
  fanout_config          = local.fanout_on ? "\n\n      ${indent(6, templatefile("${path.module}/values/alloy-fanout.alloy.tftpl", {
    openobserve_url       = "http://openobserve.monitoring.svc.cluster.local:5080"
    openobserve_org       = "default"
    candidate_scope_regex = "^(${join("|", local.fanout_scopes)})$"
    retry_max_elapsed     = "60s"
    queue_size            = "1000"
    otlp_encoding         = "proto"
  }))}" : ""
  fanout_otlp_outputs    = local.fanout_on ? ", otelcol.processor.filter.candidate_gate.input" : ""
  fanout_scrape_receiver = contains(local.fanout_scopes, "platform") ? ", prometheus.relabel.candidate_scrape.receiver" : ""
  fanout_log_receiver    = contains(local.fanout_scopes, "overflow-apps") ? ", loki.process.candidate_pod_logs.receiver" : ""
  alloy_extra_env        = local.fanout_on ? "\n  extraEnv:\n    - name: OPENOBSERVE_USER\n      valueFrom:\n        secretKeyRef:\n          name: openobserve-root\n          key: ZO_ROOT_USER_EMAIL\n    - name: OPENOBSERVE_PASSWORD\n      valueFrom:\n        secretKeyRef:\n          name: openobserve-root\n          key: ZO_ROOT_USER_PASSWORD" : ""
}'''

FIRST_CONDITION = 'condition     = alltrue([for s in var.openobserve_fanout_scopes : contains(["platform", "overflow-apps"], s)])'
SECOND_CONDITION = "var.openobserve_enabled || length(var.openobserve_fanout_scopes) == 0"


def _read(path, mode="r"):
    with open(path, mode) as fh:
        return fh.read()


def _collapse(text):
    return re.sub(r"\s+", " ", text).strip()


def _git(*args):
    proc = subprocess.run(["git", "-C", REPO_ROOT] + list(args),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        raise AssertionError("git %s failed (exit %d): %s" % (
            " ".join(args), proc.returncode, proc.stderr.decode("utf-8", "replace").strip()))
    return proc.stdout


def _match_brace(text, open_index):
    """Index of the `}` closing the `{` at open_index, skipping quoted strings."""
    depth = 0
    i, n = open_index, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            i += 1
            while i < n and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise AssertionError("unbalanced braces")


def _variable_block(name):
    text = _read(VARIABLES_PATH)
    match = re.search(r'(?m)^variable\s+"%s"\s*\{' % re.escape(name), text)
    if match is None:
        raise AssertionError('variable "%s" is not declared in terraform/variables.tf' % name)
    return text[match.start():_match_brace(text, match.end() - 1) + 1]


def _validations(block):
    found = []
    for match in re.finditer(r"(?m)^\s*validation\s*\{", block):
        found.append(block[match.start():_match_brace(block, match.end() - 1) + 1])
    return found


def _render_new(variables):
    """Render the committed alloy-values.yaml; a missing placeholder is an assertion failure."""
    try:
        return tftpl.render(VALUES_PATH, variables)
    except (ValueError, KeyError) as exc:
        raise AssertionError("terraform/values/alloy-values.yaml does not match the template "
                             "variables (%s: %s)" % (type(exc).__name__, exc))


def _indent(spaces, text):
    """Terraform indent(): every line after the first gets `spaces` spaces."""
    return text.replace("\n", "\n" + " " * spaces)


EXTRA_ENV = (
    "\n  extraEnv:\n    - name: OPENOBSERVE_USER\n      valueFrom:\n        secretKeyRef:\n"
    "          name: openobserve-root\n          key: ZO_ROOT_USER_EMAIL\n"
    "    - name: OPENOBSERVE_PASSWORD\n      valueFrom:\n        secretKeyRef:\n"
    "          name: openobserve-root\n          key: ZO_ROOT_USER_PASSWORD")


def _locals_for(scopes, with_config=True):
    """The five new template variables exactly as the locals block of the contract computes them."""
    on = len(scopes) > 0
    config = ""
    if on and with_config:
        fanout = tftpl.render(FANOUT_TFTPL, {
            "openobserve_url": "http://openobserve.monitoring.svc.cluster.local:5080",
            "openobserve_org": "default",
            "candidate_scope_regex": "^(%s)$" % "|".join(scopes),
            "retry_max_elapsed": "60s",
            "queue_size": "1000",
            "otlp_encoding": "proto",
        })
        config = "\n\n      " + _indent(6, fanout)
    return {
        "fanout_config": config,
        "fanout_otlp_outputs": ", " + GATE_INPUT if on else "",
        "fanout_scrape_receiver": ", " + SCRAPE_RECEIVER if "platform" in scopes else "",
        "fanout_log_receiver": ", " + LOG_RECEIVER if "overflow-apps" in scopes else "",
        "alloy_extra_env": EXTRA_ENV if on else "",
    }


def _render_scopes(scopes, with_config=False):
    variables = dict(ORIGINAL_VARS)
    variables.update(_locals_for(scopes, with_config))
    return _render_new(variables)


def _block_text(rendered, header):
    """Text from `header` to the first closing brace at the same indentation (6 spaces)."""
    start = rendered.find(header)
    if start < 0:
        raise AssertionError("block %r not found in the rendered file" % header)
    end = rendered.find("\n      }", start)
    return rendered[start:end + len("\n      }")]


def _forward_to_line(block):
    lines = [ln for ln in block.splitlines() if re.match(r"\s*forward_to\s*=", ln)]
    if len(lines) != 1:
        raise AssertionError("expected exactly one forward_to line, found %d" % len(lines))
    return lines[0]


class TerraformScratch(object):
    """A scratch Terraform root holding only the two variables under test (real validation)."""

    @classmethod
    def build(cls, testcase):
        if shutil.which("terraform") is None:
            raise AssertionError("terraform is required (>= 1.10) and was not found on PATH")
        text = _variable_block("openobserve_enabled") + "\n\n" + _variable_block(VAR) + "\n"
        tmp = tempfile.TemporaryDirectory(prefix="fanout-wiring-")
        testcase.addCleanup(tmp.cleanup)
        with open(os.path.join(tmp.name, "variables.tf"), "w") as fh:
            fh.write(text)
        cls._run(tmp.name, "init", "-backend=false", "-input=false", "-no-color")
        return tmp.name

    @staticmethod
    def _run(directory, *args):
        return subprocess.run(["terraform"] + list(args), cwd=directory, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, universal_newlines=True)

    @classmethod
    def plan(cls, directory, enabled, scopes):
        proc = cls._run(directory, "plan", "-input=false", "-no-color",
                        "-var", "openobserve_enabled=%s" % ("true" if enabled else "false"),
                        "-var", "%s=%s" % (VAR, json.dumps(scopes)))
        return proc.returncode, re.sub(r"[│\s]+", " ", proc.stdout)


class FanoutWiringTests(unittest.TestCase):

    def test_base_fixture_identity(self):
        sha = _read(BASE_SHA).strip()
        self.assertRegex(sha, r"^[0-9a-f]{40}$", "alloy-values.base.sha must hold one 40-hex SHA")
        self.assertEqual(len(_read(BASE_SHA).splitlines()), 1, "alloy-values.base.sha must be one line")
        base_bytes = _git("show", "%s:%s" % (sha, VALUES_REL))
        fixture = _read(BASE_YAML, "rb")
        self.assertEqual(fixture, base_bytes, "fixture differs from git show %s:%s" % (sha[:12], VALUES_REL))
        frozen = json.loads(_read(MANIFEST_PATH)).get("frozen", {})
        self.assertEqual(frozen.get(BASE_FIXTURE_KEY), hashlib.sha256(fixture).hexdigest(),
                         "protected_files.json `frozen` hash of the fixture is missing or wrong")

    def test_empty_scopes_render_identical_to_base(self):
        fixture = _read(BASE_YAML)
        self.assertEqual(len(ALLOWLIST_RULE.findall(fixture)), 1,
                         "the fixture must hold exactly one pod-log allowlist regex")
        # post-L1 baseline: the frozen fixture with the single allowlist regex substitution
        post_l1 = ALLOWLIST_RULE.sub(lambda m: m.group(0).replace('"overflow-webapp"', '"%s"' % L1_ALLOWLIST),
                                     fixture)
        self.assertNotEqual(post_l1, fixture)
        self.assertEqual(len(ALLOWLIST_RULE.findall(post_l1)), 0)
        with tempfile.TemporaryDirectory(prefix="post-l1-") as tmp:
            baseline_path = os.path.join(tmp, "alloy-values.post-l1.yaml")
            with open(baseline_path, "w") as fh:
                fh.write(post_l1)
            expected = tftpl.render(baseline_path, ORIGINAL_VARS)
        variables = dict(ORIGINAL_VARS)
        variables.update({name: "" for name in NEW_VARS})
        actual = _render_new(variables)
        self.assertEqual(actual, expected,
                         "an empty scope list must render the base Alloy configuration byte for byte")

    def test_nonempty_scopes_add_entry_points(self):
        base = _render_scopes([])
        both = _render_scopes(["platform", "overflow-apps"])
        self.assertNotEqual(both, base)
        # three receiver output lists feed the OTLP gate
        outputs = re.findall(r"(?m)^\s*(metrics|traces|logs)\s*=\s*\[otelcol\.processor\.batch\.default\.input([^\]]*)\]", both)
        self.assertEqual(sorted(k for k, _ in outputs), ["logs", "metrics", "traces"])
        for key, extra in outputs:
            with self.subTest(signal=key):
                self.assertEqual(extra, ", " + GATE_INPUT)
        self.assertEqual(both.count(GATE_INPUT), 3)
        # the fan-out configuration is injected once, inside the config block (indented 6 spaces)
        full = _render_scopes(["platform", "overflow-apps"], with_config=True)
        for component in ('otelcol.processor.filter "candidate_gate"', 'prometheus.relabel "candidate_scrape"',
                          'loki.process "candidate_pod_logs"', 'prometheus.remote_write "openobserve"',
                          'loki.write "openobserve"', 'otelcol.exporter.otlphttp "openobserve"'):
            with self.subTest(component=component):
                self.assertEqual(full.count(component), 1)
        self.assertIn("^(platform|overflow-apps)$", full)
        for line in full.splitlines():
            if "candidate" in line and ("otelcol." in line or "prometheus." in line or "loki." in line) \
                    and line.rstrip().endswith("{"):
                self.assertTrue(line.startswith("      "), "fan-out config must sit inside the config block: %r" % line)
        # the pod needs the OpenObserve credentials as env vars from Secret openobserve-root
        self.assertRegex(full, r"memory: 256Mi\n  extraEnv:\n    - name: OPENOBSERVE_USER\n")
        self.assertIn("name: openobserve-root", full)
        self.assertIn("key: ZO_ROOT_USER_EMAIL", full)
        self.assertIn("key: ZO_ROOT_USER_PASSWORD", full)
        self.assertNotIn("extraEnv", base)

    def test_platform_scope_wires_six_scrapes(self):
        rendered = _render_scopes(["platform"])
        self.assertEqual(rendered.count(SCRAPE_RECEIVER), len(SIX_SCRAPES))
        for name in SIX_SCRAPES:
            with self.subTest(scrape=name):
                line = _forward_to_line(_block_text(rendered, 'prometheus.scrape "%s" {' % name))
                self.assertTrue(re.search(r"\[prometheus\.remote_write\.grafanacloud\.receiver, %s\]" %
                                          re.escape(SCRAPE_RECEIVER), line), line)
        self.assertNotIn(LOG_RECEIVER, rendered)
        self.assertNotIn(SCRAPE_RECEIVER, _render_scopes(["overflow-apps"]))

    def test_overflow_scope_wires_pod_logs(self):
        rendered = _render_scopes(["overflow-apps"])
        self.assertEqual(rendered.count(LOG_RECEIVER), 1)
        line = _forward_to_line(_block_text(rendered, 'loki.process "pod_logs" {'))
        self.assertTrue(re.search(r"\[loki\.write\.grafanacloud\.receiver, %s\]" % re.escape(LOG_RECEIVER), line), line)
        self.assertNotIn(SCRAPE_RECEIVER, rendered)
        self.assertNotIn(LOG_RECEIVER, _render_scopes(["platform"]))

    def test_pod_log_allowlist_includes_constant_learning(self):
        matches = ALLOWLIST_RULE_ANY.findall(_read(VALUES_PATH))
        self.assertEqual(len(matches), 1, "exactly one pod-log allowlist regex must be present")
        self.assertEqual(matches[0], L1_ALLOWLIST)

    def test_scope_validation_rejects_constant_learning(self):
        validations = _validations(_variable_block(VAR))
        self.assertEqual(len(validations), 2, "openobserve_fanout_scopes needs exactly two validation blocks")
        first = validations[0]
        listed = re.search(r"contains\(\s*\[([^\]]*)\]\s*,\s*s\s*\)", first)
        self.assertIsNotNone(listed, "first validation must test membership with contains([...], s)")
        ids = re.findall(r'"([^"]*)"', listed.group(1))
        self.assertEqual(sorted(ids), ["overflow-apps", "platform"])
        self.assertNotIn("constant-learning", ids)
        # real Terraform: the held scope is rejected, the two admitted scopes pass
        scratch = TerraformScratch.build(self)
        code, out = TerraformScratch.plan(scratch, True, ["constant-learning"])
        self.assertNotEqual(code, 0, "constant-learning must be rejected: %s" % out)
        self.assertIn("accepts only platform and overflow-apps", out)
        code, out = TerraformScratch.plan(scratch, True, ["platform", "constant-learning"])
        self.assertNotEqual(code, 0, out)
        for scopes in (["platform"], ["overflow-apps"], ["platform", "overflow-apps"]):
            with self.subTest(scopes=scopes):
                code, out = TerraformScratch.plan(scratch, True, scopes)
                self.assertEqual(code, 0, out)

    def test_fanout_requires_openobserve_enabled(self):
        validations = _validations(_variable_block(VAR))
        self.assertEqual(len(validations), 2, "openobserve_fanout_scopes needs exactly two validation blocks")
        self.assertIn(SECOND_CONDITION, _collapse(validations[1]))
        scratch = TerraformScratch.build(self)
        code, out = TerraformScratch.plan(scratch, False, ["platform"])
        self.assertNotEqual(code, 0, "a scope with openobserve_enabled=false must be rejected: %s" % out)
        self.assertIn("must be empty unless openobserve_enabled is true", out)
        for enabled, scopes in ((False, []), (True, []), (True, ["platform"])):
            with self.subTest(enabled=enabled, scopes=scopes):
                code, out = TerraformScratch.plan(scratch, enabled, scopes)
                self.assertEqual(code, 0, out)

    def test_locals_match_contract(self):
        text = _read(MONITORING_PATH)
        match = re.search(r"(?m)^locals\s*\{\s*\n\s*fanout_scopes\b", text)
        self.assertIsNotNone(match, "monitoring.tf must hold the fan-out locals block (first key fanout_scopes)")
        end = re.search(r"(?m)^\}", text[match.start():])
        self.assertIsNotNone(end)
        block = text[match.start():match.start() + end.end()]
        self.assertEqual(_collapse(block), _collapse(EXPECTED_LOCALS))
        # the templatefile call of helm_release.grafana_alloy: seven original and five new variables
        call = re.search(r'templatefile\("\$\{path\.module\}/values/alloy-values\.yaml",\s*\{(.*?)\n\s*\}\)', text, re.S)
        self.assertIsNotNone(call, "templatefile call for alloy-values.yaml not found")
        assigned = dict(re.findall(r"(?m)^\s*(\w+)\s*=\s*(.+?)\s*$", call.group(1)))
        self.assertEqual(sorted(assigned), sorted(list(ORIGINAL_VARS) + list(NEW_VARS)))
        for name in NEW_VARS:
            with self.subTest(variable=name):
                self.assertEqual(assigned[name], "local.%s" % name)

    def test_enablement_record_matches_default(self):
        record = json.loads(_read(ENABLEMENT_PATH))
        self.assertIn(VAR, record, "enablement.json must record %s" % VAR)
        block = _variable_block(VAR)
        self.assertEqual(re.search(r"(?m)^\s*type\s*=\s*(.*?)\s*$", block).group(1), "list(string)")
        default = re.search(r"(?m)^\s*default\s*=\s*(\[[^\]\n]*\])\s*$", block)
        self.assertIsNotNone(default, "default of %s must be a one-line HCL list literal of strings" % VAR)
        literal = default.group(1)
        try:
            parsed = json.loads(literal)
        except ValueError:
            parsed = None
        self.assertTrue(isinstance(parsed, list) and all(isinstance(x, str) for x in parsed),
                        "cannot parse default of %s as a list of strings: %s" % (VAR, literal))
        self.assertEqual(record[VAR], parsed,
                         "enablement.json must equal the default of %s in variables.tf" % VAR)

    def test_protected_files_unchanged(self):
        manifest = json.loads(_read(MANIFEST_PATH))
        amended = manifest.get("amended", {})
        expected_cards = {
            MONITORING_REL: "platform-foundation/T8",
            VALUES_REL: "platform-foundation/T8",
        }
        for rel, card in sorted(expected_cards.items()):
            with self.subTest(path=rel):
                self.assertIn(rel, amended, "%s needs an amended entry for the wiring change" % rel)
                entry = amended[rel]
                self.assertEqual(entry.get("card"), card)
                self.assertTrue(entry.get("reason"))
                self.assertEqual(hashlib.sha256(_read(os.path.join(REPO_ROOT, rel), "rb")).hexdigest(),
                                 entry["sha256"], "%s differs from its amended hash" % rel)
                # the base hash map is never edited
                base_bytes = _git("show", "%s:%s" % (manifest["base"], rel))
                self.assertEqual(manifest["sha256"][rel], hashlib.sha256(base_bytes).hexdigest())
        self.assertEqual(amended[MONITORING_REL]["reason"], "fan-out locals and template variables")
        self.assertEqual(amended[VALUES_REL]["reason"], "fan-out placeholders and constant-learning pod logs")
        self.assertNotIn(BASE_FIXTURE_KEY, manifest["sha256"], "the fixture is `frozen`, not in the sha256 map")
        self.assertIn(BASE_FIXTURE_KEY, manifest.get("frozen", {}))


if __name__ == "__main__":
    unittest.main()
