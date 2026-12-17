import hashlib
import json
import os
import re
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(TESTS_DIR))
TEMPLATE_REL = os.path.join("terraform", "values", "alloy-fanout.alloy.tftpl")
TEMPLATE_PATH = os.path.join(REPO_ROOT, TEMPLATE_REL)
VALUES_REL = os.path.join("terraform", "values", "alloy-values.yaml")
TF_REL = os.path.join("terraform", "monitoring.tf")
MANIFEST_PATH = os.path.join(TESTS_DIR, "protected_files.json")

EXPECTED_VARIABLES = {
    "openobserve_url",
    "openobserve_org",
    "candidate_scope_regex",
    "retry_max_elapsed",
    "queue_size",
    "otlp_encoding",
}
DEFAULT_SCOPE_REGEX = "^(platform)$"
USER_ENV = "OPENOBSERVE_USER"
PASSWORD_ENV = "OPENOBSERVE_PASSWORD"
OTLP_URL = "${openobserve_url}/api/${openobserve_org}"
REMOTE_WRITE_URL = "${openobserve_url}/api/${openobserve_org}/prometheus/api/v1/write"
LOKI_PUSH_URL = "${openobserve_url}/api/${openobserve_org}/loki/api/v1/push"
SCOPE_KEY = "olympus.scope"


def _template():
    if not os.path.exists(TEMPLATE_PATH):
        raise AssertionError("%s does not exist yet (implementer adds it in step 2)" % TEMPLATE_REL)
    with open(TEMPLATE_PATH, encoding="utf-8") as fh:
        return fh.read()


def _mask(text, keep_strings=False):
    """Same-length copy with comments blanked and, unless keep_strings, string contents too."""
    chars = list(text)
    i, n = 0, len(text)
    while i < n:
        if text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            for k in range(i, j):
                chars[k] = " "
            i = j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            for k in range(i, j):
                if chars[k] != "\n":
                    chars[k] = " "
            i = j
        elif text[i] in "\"`":
            quote = text[i]
            j = i + 1
            while j < n and text[j] != quote:
                if quote == '"' and text[j] == "\\":
                    chars[j] = " "
                    if j + 1 < n and text[j + 1] != "\n":
                        chars[j + 1] = " "
                    j += 2
                    continue
                if text[j] != "\n" and not keep_strings:
                    chars[j] = " "
                j += 1
            i = j + 1
        else:
            i += 1
    return "".join(chars)


def _body_at(text, open_index):
    masked = _mask(text)
    depth = 0
    for i in range(open_index, len(text)):
        if masked[i] == "{":
            depth += 1
        elif masked[i] == "}":
            depth -= 1
            if depth == 0:
                return text[open_index + 1:i]
    raise AssertionError("unbalanced braces after offset %d" % open_index)


def _block(text, name_pattern):
    """Body of the one block whose header matches name_pattern (header regex, without the brace)."""
    found = list(re.finditer(r"(?<![\w.])" + name_pattern + r"\s*\{", _mask(text, keep_strings=True)))
    if len(found) != 1:
        raise AssertionError("expected exactly one block for %r, found %d" % (name_pattern, len(found)))
    return _body_at(text, found[0].end() - 1)


def _value(body, key):
    """Value of `key = ...` in body: string contents for quoted values, the bare token otherwise."""
    m = re.search(r"(?<![\w.])%s\s*=\s*" % re.escape(key), _mask(body))
    if not m:
        return None
    rest = body[m.end():]
    vm = re.match(r'"([^"]*)"|(\$\{[^}]*\})|([^\s,}\n]+)', rest)
    if vm.group(1) is not None:
        return vm.group(1)
    return vm.group(2) if vm.group(2) is not None else vm.group(3)


def _flat(text):
    return re.sub(r"\s+", "", text)


class AlloyFanoutStaticTests(unittest.TestCase):

    def test_template_variables_are_exactly_the_contract(self):
        text = _template()
        found = set(re.findall(r"(?<!\$)\$\{([A-Za-z_][A-Za-z0-9_]*)\}", text))
        self.assertEqual(found, EXPECTED_VARIABLES,
                         "template variables must be exactly the six in the contract")

    def test_gate_covers_all_three_signals(self):
        text = _template()
        gate = _block(text, r'otelcol\.processor\.filter\s+"candidate_gate"')
        self.assertEqual(_value(gate, "error_mode"), "ignore")
        for signal, key in (("traces", "span"), ("metrics", "datapoint"), ("logs", "log_record")):
            with self.subTest(signal=signal):
                block = _block(gate, signal)
                self.assertIsNotNone(re.search(r"(?<![\w.])%s\s*=" % key, _mask(block)),
                                     "%s block must hold %s conditions" % (signal, key))
                flat = _flat(block)
                self.assertIn('["%s"]' % SCOPE_KEY, flat)
                self.assertIn("==nil", flat, "unlabeled signals must be dropped")
                self.assertIn("!=nil", flat, "foreign signals must be dropped")
                self.assertIn("IsMatch(", flat)
                self.assertIn("${candidate_scope_regex}", flat)

    def test_scrape_and_pod_log_entry_points_exist(self):
        text = _template()
        relabel = _block(text, r'prometheus\.relabel\s+"candidate_scrape"')
        self.assertRegex(relabel, r'olympus_scope\s*=\s*"platform"')
        self.assertIn("prometheus.remote_write.openobserve.receiver", _flat(relabel))

        remote = _block(text, r'prometheus\.remote_write\s+"openobserve"')
        self.assertEqual(_value(remote, "url"), REMOTE_WRITE_URL)
        queue = _block(remote, r"queue_config")
        self.assertEqual(_value(queue, "capacity"), "2500")
        self.assertEqual(_value(queue, "max_shards"), "2")

        pod_logs = _block(text, r'loki\.process\s+"candidate_pod_logs"')
        self.assertIn("loki.write.openobserve.receiver", _flat(pod_logs))

        loki = _block(text, r'loki\.write\s+"openobserve"')
        self.assertEqual(_value(loki, "url"), LOKI_PUSH_URL)
        self.assertEqual(_value(loki, "max_backoff_retries"), "5")

    def test_pod_logs_stamped_overflow_apps_and_denied_by_default(self):
        text = _template()
        pod_logs = _block(text, r'loki\.process\s+"candidate_pod_logs"')
        masked = _mask(pod_logs)
        static_at = re.search(r"stage\.static_labels\s*\{", masked)
        match_at = re.search(r"stage\.match\s*\{", masked)
        self.assertIsNotNone(static_at, "stage.static_labels is required")
        self.assertIsNotNone(match_at, "stage.match is required")
        self.assertLess(static_at.start(), match_at.start(),
                        "stage.static_labels must run before stage.match")

        static_body = _block(pod_logs, r"stage\.static_labels")
        self.assertEqual(_value(static_body, "olympus_scope"), "overflow-apps")

        match_body = _block(pod_logs, r"stage\.match")
        self.assertEqual(_value(match_body, "action"), "drop")
        flat = _flat(match_body)
        self.assertIn("olympus_scope", flat)
        self.assertIn("!~", flat, "stage.match must drop entries whose scope does not match")
        self.assertIn("${candidate_scope_regex}", flat)

        # With the default regex, the stamped value is foreign and is denied.
        self.assertIsNone(re.search(DEFAULT_SCOPE_REGEX, "overflow-apps"))

    def test_retry_and_queue_settings_present(self):
        text = _template()
        exporter = _block(text, r'otelcol\.exporter\.otlphttp\s+"openobserve"')
        self.assertEqual(_value(exporter, "encoding"), "${otlp_encoding}")

        client = _block(exporter, r"client")
        self.assertEqual(_value(client, "endpoint"), OTLP_URL)
        self.assertEqual(_value(client, "auth"), "otelcol.auth.basic.openobserve.handler")
        self.assertEqual(_value(client, "timeout"), "5s")

        retry = _block(exporter, r"retry_on_failure")
        self.assertEqual(_value(retry, "enabled"), "true")
        self.assertEqual(_value(retry, "initial_interval"), "1s")
        self.assertEqual(_value(retry, "max_interval"), "5s")
        self.assertEqual(_value(retry, "max_elapsed_time"), "${retry_max_elapsed}")

        queue = _block(exporter, r"sending_queue")
        self.assertEqual(_value(queue, "enabled"), "true")
        self.assertEqual(_value(queue, "num_consumers"), "2")
        self.assertEqual(_value(queue, "queue_size"), "${queue_size}")

        batch = _block(text, r'otelcol\.processor\.batch\s+"candidate"')
        self.assertEqual(_value(batch, "timeout"), "1s")

    def test_credentials_only_via_sys_env(self):
        text = _template()
        names = set(re.findall(r'sys\.env\("([^"]*)"\)', text))
        self.assertEqual(names, {USER_ENV, PASSWORD_ENV})
        self.assertNotIn("Basic ", text, "no literal Authorization header in the template")

        masked = _mask(text)
        for m in re.finditer(r"(?<![\w.])(username|password)\s*=\s*", masked):
            rest = text[m.end():]
            self.assertTrue(rest.startswith('sys.env("'),
                            "%s must come from sys.env, found: %s" % (m.group(1), rest[:40]))

        basic = _block(text, r'otelcol\.auth\.basic\s+"openobserve"')
        self.assertRegex(basic, r'username\s*=\s*sys\.env\("%s"\)' % USER_ENV)
        self.assertRegex(basic, r'password\s*=\s*sys\.env\("%s"\)' % PASSWORD_ENV)

    def test_no_incumbent_reference_in_template(self):
        lowered = _template().lower()
        for word in ("grafana", "incumbent", '"pod_logs"'):
            self.assertNotIn(word, lowered)
        self.assertIsNone(re.search(r"\btempo\b", lowered))

    def test_alloy_values_unchanged(self):
        with open(MANIFEST_PATH, encoding="utf-8") as fh:
            manifest = json.load(fh)
        listed = manifest["sha256"]
        amended = manifest.get("amended", {})
        for rel in (VALUES_REL, TF_REL):
            with self.subTest(path=rel):
                self.assertIn(rel.replace(os.sep, "/"), listed,
                              "%s must be listed in protected_files.json" % rel)
                with open(os.path.join(REPO_ROOT, rel), "rb") as fh:
                    digest = hashlib.sha256(fh.read()).hexdigest()
                key = rel.replace(os.sep, "/")
                expected = amended[key]["sha256"] if key in amended else listed[key]
                self.assertEqual(digest, expected, "%s changed; it is protected" % rel)


if __name__ == "__main__":
    unittest.main()
