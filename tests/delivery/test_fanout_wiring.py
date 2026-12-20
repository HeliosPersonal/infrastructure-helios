"""Wiring of the T6 fan-out into the live Alloy (platform-foundation/T8, amended by T9).

Static checks on Terraform and the Alloy values file, and real `terraform plan` runs in a scratch directory for the two validations.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(TESTS_DIR))
BASE_FIXTURE_KEY = "tests/delivery/fixtures/alloy-values.base.yaml"
VALUES_REL = "terraform/values/alloy-values.yaml"
VALUES_PATH = os.path.join(REPO_ROOT, VALUES_REL)
MONITORING_REL = "terraform/monitoring.tf"
MONITORING_PATH = os.path.join(REPO_ROOT, MONITORING_REL)
VARIABLES_PATH = os.path.join(REPO_ROOT, "terraform", "variables.tf")
MANIFEST_PATH = os.path.join(TESTS_DIR, "protected_files.json")
ENABLEMENT_PATH = os.path.join(TESTS_DIR, "enablement.json")

VAR = "openobserve_fanout_scopes"
NEW_VARS = ("fanout_config", "alloy_extra_env")
ALLOWLIST_RULE_ANY = re.compile(r'^\s*regex\s*=\s*"(overflow-webapp[^"]*)"\s*$', re.MULTILINE)
L1_ALLOWLIST = "overflow-webapp|constant-learning"

# T9: the locals that must remain, and the three that the retirement removes (Contract A item 2).
REMOVED_LOCALS = ("fanout_otlp_outputs", "fanout_scrape_receiver", "fanout_log_receiver")
FANOUT_TEMPLATE_VARS = {
    "openobserve_url": '"http://openobserve.monitoring.svc.cluster.local:5080"',
    "openobserve_org": '"default"',
    "candidate_scope_regex": '"^(${join("|", local.fanout_scopes)})$"',
    "retry_max_elapsed": '"60s"',
    "queue_size": '"1000"',
    "otlp_encoding": '"proto"',
}
EXTRA_ENV_LITERAL = (r'"\n  extraEnv:\n    - name: OPENOBSERVE_USER\n      valueFrom:\n        secretKeyRef:\n'
                     r'          name: openobserve-root\n          key: ZO_ROOT_USER_EMAIL\n'
                     r'    - name: OPENOBSERVE_PASSWORD\n      valueFrom:\n        secretKeyRef:\n'
                     r'          name: openobserve-root\n          key: ZO_ROOT_USER_PASSWORD"')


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

    def test_pod_log_app_allowlist_is_replaced_by_namespace_list(self):
        # monitoring coverage phase 1: no app-label allowlist, the namespace list decides
        text = _read(VALUES_PATH)
        self.assertEqual(ALLOWLIST_RULE_ANY.findall(text), [], "the pod-log app allowlist must be gone")
        self.assertNotIn(L1_ALLOWLIST, text)
        self.assertIn("apps-staging", text)
        self.assertIn("apps-production", text)

    def test_scope_validation_rejects_constant_learning(self):
        validations = _validations(_variable_block(VAR))
        self.assertEqual(len(validations), 2, "openobserve_fanout_scopes needs exactly two validation blocks")
        first = validations[0]
        listed = re.search(r"contains\(\s*\[([^\]]*)\]\s*,\s*s\s*\)", first)
        self.assertIsNotNone(listed, "first validation must test membership with contains([...], s)")
        ids = re.findall(r'"([^"]*)"', listed.group(1))
        self.assertEqual(sorted(ids), ["overflow-apps", "platform"])
        self.assertNotIn("constant-learning", ids)
        # real Terraform: constant-learning is not a scope id, the two admitted scopes pass
        scratch = TerraformScratch.build(self)
        code, out = TerraformScratch.plan(scratch, True, ["constant-learning"])
        self.assertNotEqual(code, 0, "constant-learning must be rejected: %s" % out)
        self.assertIn("accepts only platform and overflow-apps", out)
        self.assertNotIn("held", out, "constant-learning is no longer held; the message must not say so")
        code, out = TerraformScratch.plan(scratch, True, ["platform", "constant-learning"])
        self.assertNotEqual(code, 0, out)
        for scopes in (["platform"], ["overflow-apps"], ["platform", "overflow-apps"]):
            with self.subTest(scopes=scopes):
                code, out = TerraformScratch.plan(scratch, True, scopes)
                self.assertEqual(code, 0, out)

    def test_fanout_requires_openobserve_enabled(self):
        validations = _validations(_variable_block(VAR))
        self.assertEqual(len(validations), 2, "openobserve_fanout_scopes needs exactly two validation blocks")
        second = _collapse(validations[1])
        self.assertIn("var.openobserve_enabled", second)
        self.assertNotIn("== 0", second, "an empty scope list must no longer be admitted")
        scratch = TerraformScratch.build(self)
        # every signal depends on the T6 template: disabled OpenObserve or an empty list is rejected
        for enabled, scopes in ((False, ["platform"]), (False, []), (True, [])):
            with self.subTest(enabled=enabled, scopes=scopes):
                code, out = TerraformScratch.plan(scratch, enabled, scopes)
                self.assertNotEqual(code, 0, "enabled=%s scopes=%s must be rejected: %s" % (enabled, scopes, out))
        for scopes in (["platform"], ["overflow-apps"], ["platform", "overflow-apps"]):
            with self.subTest(enabled=True, scopes=scopes):
                code, out = TerraformScratch.plan(scratch, True, scopes)
                self.assertEqual(code, 0, out)

    def test_locals_match_contract(self):
        text = _read(MONITORING_PATH)
        match = re.search(r"(?m)^locals\s*\{\s*\n\s*fanout_scopes\b", text)
        self.assertIsNotNone(match, "monitoring.tf must hold the fan-out locals block (first key fanout_scopes)")
        end = re.search(r"(?m)^\}", text[match.start():])
        self.assertIsNotNone(end)
        block = text[match.start():match.start() + end.end()]
        keys = re.findall(r"(?m)^  (\w+)\s*=", block)
        for name in REMOVED_LOCALS:
            with self.subTest(removed=name):
                self.assertNotIn(name, keys, "local %s must be deleted" % name)
        for name in ("fanout_scopes", "fanout_config", "alloy_extra_env"):
            with self.subTest(kept=name):
                self.assertIn(name, keys)
        self.assertIn("var.openobserve_fanout_scopes", block)
        self.assertIn("alloy-fanout.alloy.tftpl", block)
        template_call = re.search(r'templatefile\("\$\{path\.module\}/values/alloy-fanout\.alloy\.tftpl",\s*\{(.*?)\n\s*\}\)',
                                  block, re.S)
        self.assertIsNotNone(template_call, "fanout_config must render the T6 template")
        passed = dict(re.findall(r"(?m)^\s*(\w+)\s*=\s*(.+?)\s*$", template_call.group(1)))
        self.assertEqual(passed, FANOUT_TEMPLATE_VARS)
        env = re.search(r"(?m)^\s*alloy_extra_env\s*=\s*(?:local\.fanout_on \? )?(\".*?\")(?: : \"\")?\s*$", block)
        self.assertIsNotNone(env, "alloy_extra_env must keep the OpenObserve credential env vars")
        self.assertEqual(env.group(1), EXTRA_ENV_LITERAL)
        # the templatefile call of helm_release.grafana_alloy passes exactly the two remaining variables
        call = re.search(r'templatefile\("\$\{path\.module\}/values/alloy-values\.yaml",\s*\{(.*?)\n\s*\}\)', text, re.S)
        self.assertIsNotNone(call, "templatefile call for alloy-values.yaml not found")
        assigned = dict(re.findall(r"(?m)^\s*(\w+)\s*=\s*(.+?)\s*$", call.group(1)))
        self.assertEqual(sorted(assigned), sorted(NEW_VARS))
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
        self.assertTrue(amended[MONITORING_REL]["reason"].startswith("fan-out locals and template variables"))
        self.assertEqual(amended[VALUES_REL]["reason"], "fan-out placeholders and constant-learning pod logs")
        self.assertNotIn(BASE_FIXTURE_KEY, manifest["sha256"], "the fixture is `frozen`, not in the sha256 map")
        self.assertIn(BASE_FIXTURE_KEY, manifest.get("frozen", {}))


if __name__ == "__main__":
    unittest.main()
