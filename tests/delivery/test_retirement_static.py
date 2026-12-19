"""Retirement of the Grafana Cloud export (platform-foundation/T9, AC-09).

Static checks on the rendered Alloy values and on the Terraform, workflow and documentation
files. The values file is rendered with the production fan-out: the T6 template with its six
variables and the OpenObserve credential env vars; after the retirement these two are the only
variables the values file takes.
"""
import hashlib
import json
import os
import re
import unittest

import tftpl

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(TESTS_DIR))
TERRAFORM_DIR = os.path.join(REPO_ROOT, "terraform")
VALUES_PATH = os.path.join(TERRAFORM_DIR, "values", "alloy-values.yaml")
FANOUT_TFTPL = os.path.join(TERRAFORM_DIR, "values", "alloy-fanout.alloy.tftpl")
MANIFEST_PATH = os.path.join(TESTS_DIR, "protected_files.json")
THIS_FILE = os.path.abspath(__file__)

BATCH_INPUT = "otelcol.processor.batch.candidate.input"
DROP_HEALTH_INPUT = "otelcol.processor.filter.drop_health_logs.input"
SCRAPE_RECEIVER = "prometheus.relabel.candidate_scrape.receiver"
LOG_RECEIVER = "loki.process.candidate_pod_logs.receiver"
SIX_SCRAPES = ("alloy", "cadvisor", "kube_state_metrics", "node_exporter", "nginx_ingress", "redis")
SCRAPE_JOBS = ("alloy", "cadvisor", "kube-state-metrics", "node-exporter", "nginx-ingress", "redis")
SCOPES = ["platform", "overflow-apps"]

EXTRA_ENV = (
    "\n  extraEnv:\n    - name: OPENOBSERVE_USER\n      valueFrom:\n        secretKeyRef:\n"
    "          name: openobserve-root\n          key: ZO_ROOT_USER_EMAIL\n"
    "    - name: OPENOBSERVE_PASSWORD\n      valueFrom:\n        secretKeyRef:\n"
    "          name: openobserve-root\n          key: ZO_ROOT_USER_PASSWORD")

GRAFANA_PATTERN = re.compile(r"(?i)grafanacloud|grafana_cloud|(?<![a-z])tempo(?![a-z])")
GRAFANA_VARIABLE = re.compile(r"(?i)grafana_cloud")

# Patterns are built from split strings so that this file never matches itself.
LOG_TOOL = "log" + "cli"
BACK_FILL = "back" + "fill"
VERBS = "(?:export|archive|dump|download|copy|migrate)"
SOURCES = "(?:" + "lo" + "ki|" + "gra" + "fana)"
EXPORT_PATTERNS = (
    re.compile(r"(?i)" + LOG_TOOL),
    re.compile(r"(?i)" + BACK_FILL),
    re.compile(r"(?i)" + VERBS + r"[\w\s-]{0,30}" + SOURCES + r"[\w\s-]{0,20}logs?"),
    re.compile(r"(?i)" + SOURCES + r"[\w\s-]{0,20}logs?[\w\s-]{0,20}(?:export|archive|dump)"),
)
SCANNED_DIRS = ("terraform", "tests", "scripts")
SKIPPED_DIR_NAMES = {".terraform", "__pycache__", ".git"}


def _read(path, mode="r"):
    with open(path, mode) as fh:
        return fh.read()


def _indent(spaces, text):
    return text.replace("\n", "\n" + " " * spaces)


def _render_production():
    """alloy-values.yaml with the production fan-out values; a variable mismatch is a failure."""
    fanout = tftpl.render(FANOUT_TFTPL, {
        "openobserve_url": "http://openobserve.monitoring.svc.cluster.local:5080",
        "openobserve_org": "default",
        "candidate_scope_regex": "^(%s)$" % "|".join(SCOPES),
        "retry_max_elapsed": "60s",
        "queue_size": "1000",
        "otlp_encoding": "proto",
    })
    variables = {
        "fanout_config": "\n\n      " + _indent(6, fanout),
        "alloy_extra_env": EXTRA_ENV,
    }
    try:
        return tftpl.render(VALUES_PATH, variables)
    except (ValueError, KeyError) as exc:
        raise AssertionError("terraform/values/alloy-values.yaml does not take exactly fanout_config and "
                             "alloy_extra_env (%s: %s)" % (type(exc).__name__, exc))


def _block(text, header):
    """Text of the component whose header line contains `header`, through its closing brace."""
    start = text.find(header)
    if start < 0:
        raise AssertionError("component %r not found in the rendered file" % header)
    brace = text.index("{", start)
    depth, i, n = 0, brace, len(text)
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
                return text[start:i + 1]
        i += 1
    raise AssertionError("unbalanced braces in %r" % header)


def _list_items(text, key):
    """Items of the single `key = [a, b]` list in text."""
    found = re.findall(r"(?m)^\s*%s\s*=\s*\[([^\]]*)\]" % re.escape(key), text)
    if len(found) != 1:
        raise AssertionError("expected exactly one %r list, found %d" % (key, len(found)))
    return [item.strip() for item in found[0].split(",") if item.strip()]


def _is_comment_free(text):
    return "\n".join(re.sub(r"^\s*//.*$", "", ln) for ln in text.splitlines())


class RetirementStaticTests(unittest.TestCase):

    def test_no_grafana_cloud_reference_in_alloy_values(self):
        rendered = _render_production()
        hits = sorted(set(m.group(0).lower() for m in GRAFANA_PATTERN.finditer(rendered)))
        self.assertEqual(hits, [], "the rendered alloy-values.yaml still names the retired export: %s" % hits)
        # the file itself, comments included, takes no retired placeholder
        raw = _read(VALUES_PATH)
        for placeholder in ("fanout_otlp_outputs", "fanout_scrape_receiver", "fanout_log_receiver"):
            with self.subTest(placeholder=placeholder):
                self.assertNotIn("${%s}" % placeholder, raw)

    def test_otlp_goes_ungated_to_openobserve(self):
        rendered = _render_production()
        receiver = _block(rendered, 'otelcol.receiver.otlp "default"')
        self.assertNotIn("candidate_gate", receiver, "no output of the OTLP receiver may name candidate_gate")
        self.assertEqual(_list_items(receiver, "metrics"), [BATCH_INPUT])
        self.assertEqual(_list_items(receiver, "traces"), [BATCH_INPUT])
        self.assertEqual(_list_items(receiver, "logs"), [DROP_HEALTH_INPUT])
        health = _block(rendered, 'otelcol.processor.filter "drop_health_logs"')
        self.assertEqual(_list_items(health, "logs"), [BATCH_INPUT])
        # the gate stays defined by the T6 template, but nothing sends to it
        self.assertEqual(rendered.count('otelcol.processor.filter "candidate_gate"'), 1)
        self.assertEqual(_is_comment_free(rendered).count("otelcol.processor.filter.candidate_gate.input"), 0,
                         "nothing may send to the candidate gate any more")

    def test_scrapes_and_pod_logs_forward_only_to_openobserve(self):
        rendered = _render_production()
        for name in SIX_SCRAPES:
            with self.subTest(scrape=name):
                block = _block(rendered, 'prometheus.scrape "%s"' % name)
                self.assertEqual(_list_items(block, "forward_to"), [SCRAPE_RECEIVER])
        pod_logs = _block(rendered, 'loki.process "pod_logs"')
        self.assertEqual(_list_items(pod_logs, "forward_to"), [LOG_RECEIVER])

    def test_pipelines_still_present(self):
        rendered = _render_production()
        for header in ('loki.source.kubernetes "pod_logs"', 'otelcol.receiver.otlp "default"',
                       'otelcol.processor.filter "drop_health_logs"', 'loki.process "pod_logs"',
                       'discovery.relabel "pod_logs"'):
            with self.subTest(component=header):
                self.assertEqual(rendered.count(header), 1)
        for name, job in zip(SIX_SCRAPES, SCRAPE_JOBS):
            with self.subTest(scrape=name):
                block = _block(rendered, 'prometheus.scrape "%s"' % name)
                self.assertIn('job_name        = "%s"' % job, block)
        self.assertIn("0.0.0.0:4317", rendered)
        self.assertIn("0.0.0.0:4318", rendered)
        # monitoring coverage phase 1: the app-label allowlist is replaced by a namespace list
        self.assertNotIn("overflow-webapp|constant-learning", rendered)
        self.assertEqual(rendered.count("loki.source.kubernetes_events"), 1)
        self.assertIn("kube-system", _block(rendered, 'discovery.relabel "pod_logs"'))

    def test_no_grafana_variable_left(self):
        paths = sorted(os.path.join(TERRAFORM_DIR, f) for f in os.listdir(TERRAFORM_DIR) if f.endswith(".tf"))
        paths += [
            os.path.join(REPO_ROOT, ".github", "workflows", "deploy.yml"),
            os.path.join(TERRAFORM_DIR, "terraform.tfvars.example"),
            os.path.join(REPO_ROOT, "docs", "GITHUB_SECRETS.md"),
        ]
        for path in paths:
            with self.subTest(path=os.path.relpath(path, REPO_ROOT)):
                lines = [(n, ln) for n, ln in enumerate(_read(path).splitlines(), 1)
                         if GRAFANA_VARIABLE.search(ln)]
                self.assertEqual(lines, [], "grafana_cloud is retired")

    def test_no_log_export_or_archive_artifacts(self):
        offenders = []
        for top in SCANNED_DIRS:
            for root, dirs, files in os.walk(os.path.join(REPO_ROOT, top)):
                dirs[:] = [d for d in dirs if d not in SKIPPED_DIR_NAMES]
                for name in files:
                    path = os.path.join(root, name)
                    if os.path.abspath(path) == THIS_FILE or name.endswith(".pyc"):
                        continue
                    rel = os.path.relpath(path, REPO_ROOT)
                    for pattern in EXPORT_PATTERNS:
                        if pattern.search(name):
                            offenders.append("%s (name)" % rel)
                            break
                    try:
                        text = _read(path)
                    except (UnicodeDecodeError, OSError):
                        continue
                    for pattern in EXPORT_PATTERNS:
                        match = pattern.search(text)
                        if match:
                            offenders.append("%s (text: %r)" % (rel, match.group(0)))
                            break
        self.assertEqual(offenders, [], "old logs are never copied or archived")

    def test_protected_files_unchanged(self):
        manifest = json.loads(_read(MANIFEST_PATH))
        amended = manifest.get("amended", {})
        for rel in ("terraform/monitoring.tf", "terraform/values/alloy-values.yaml",
                    ".github/workflows/deploy.yml"):
            with self.subTest(path=rel):
                self.assertIn(rel, amended, "%s needs an amended entry" % rel)
                digest = hashlib.sha256(_read(os.path.join(REPO_ROOT, rel), "rb")).hexdigest()
                self.assertEqual(digest, amended[rel]["sha256"],
                                 "%s differs from its amended hash" % rel)
                self.assertTrue(amended[rel].get("card") and amended[rel].get("reason"))


if __name__ == "__main__":
    unittest.main()
