import json
import os
import re
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TF_DIR = os.path.join(REPO_ROOT, "terraform")
VARIABLES_PATH = os.path.join(TF_DIR, "variables.tf")
OPENOBSERVE_PATH = os.path.join(TF_DIR, "openobserve.tf")
ENABLEMENT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "enablement.json")

SECRET = ("kubernetes_secret_v1", "openobserve_root")
RELEASE = ("helm_release", "openobserve")
POLICY = ("kubernetes_network_policy_v1", "openobserve")
GATE_EXPRESSION = "var.openobserve_enabled ? 1 : 0"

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
    for block in _top_blocks(OPENOBSERVE_PATH):
        if block["type"] == "resource" and block["labels"] == key:
            return block
    raise AssertionError("resource %s.%s is not declared in terraform/openobserve.tf" % key)


class OpenObserveTerraformTests(unittest.TestCase):

    def test_variables_defaults_match_enablement_record(self):
        with open(ENABLEMENT_PATH) as fh:
            expected = json.load(fh)["openobserve_enabled"]
        self.assertIs(type(expected), bool, "enablement.json must record a JSON boolean")
        cases = [
            ("openobserve_enabled", "bool", "true" if expected else "false"),
            ("openobserve_root_user_email", "string", '""'),
            ("openobserve_root_user_password", "string", '""'),
        ]
        for name, vtype, default in cases:
            with self.subTest(variable=name):
                block = _variable(name)
                self.assertEqual(_attr(block, "type"), vtype)
                self.assertEqual(_attr(block, "default"), default)
        with self.subTest(variable="openobserve_root_user_password", check="sensitive"):
            self.assertEqual(_attr(_variable("openobserve_root_user_password"), "sensitive"), "true")

    def test_every_resource_is_gated_by_count(self):
        resources = [b for b in _top_blocks(OPENOBSERVE_PATH) if b["type"] == "resource"]
        self.assertEqual(sorted(b["labels"] for b in resources), sorted([SECRET, RELEASE, POLICY]),
                         "openobserve.tf must declare exactly the three OpenObserve resources")
        for block in resources:
            with self.subTest(resource=".".join(block["labels"])):
                self.assertEqual(_attr(block, "count"), GATE_EXPRESSION)

    def test_no_ingress_output_or_data_blocks(self):
        blocks = _top_blocks(OPENOBSERVE_PATH)
        kinds = [b["type"] for b in blocks]
        self.assertNotIn("output", kinds, "openobserve.tf must not declare an output")
        self.assertNotIn("data", kinds, "openobserve.tf must not declare a data source")
        ingress = [b["labels"] for b in blocks
                   if b["type"] == "resource" and b["labels"][0].startswith("kubernetes_ingress")]
        self.assertEqual(ingress, [], "openobserve.tf must not declare a kubernetes_ingress resource")

    def test_precondition_present(self):
        secret = _resource(SECRET)
        lifecycles = _children(secret, "lifecycle")
        self.assertEqual(len(lifecycles), 1, "the root secret needs exactly one lifecycle block")
        preconditions = _children(lifecycles[0], "precondition")
        self.assertEqual(len(preconditions), 1, "the lifecycle block needs exactly one precondition")
        pre = preconditions[0]

        condition = re.sub(r"\s+", "", _attr(pre, "condition") or "")
        email = r'(?:var\.openobserve_root_user_email!=""|length\(var\.openobserve_root_user_email\)>0)'
        # (?!\d) keeps the length bound exact: ">=16" must not match ">=160".
        password = r"length\(var\.openobserve_root_user_password\)>=16(?!\d)"
        self.assertNotIn("||", condition, "precondition must not use || (both conditions must hold)")
        self.assertRegex(condition, r"^(?:%s&&%s|%s&&%s)$" % (email, password, password, email),
                         "precondition must AND a non-empty root email with a password of at least 16 characters")

        message = _attr(pre, "error_message") or ""
        self.assertTrue(message.startswith('"') and message.endswith('"'),
                        "error_message must be a plain string literal")
        text = message[1:-1]
        self.assertIn("openobserve_root_user_email", text, "error_message must name the email variable")
        self.assertIn("openobserve_root_user_password", text, "error_message must name the password variable")
        self.assertNotIn("${", text, "error_message must not interpolate any value")

    def test_helm_release_pins_chart_and_waits(self):
        helm = _resource(RELEASE)
        expected = {
            "version": '"1.1.11"',
            "repository": '"https://charts.openobserve.ai"',
            "chart": '"openobserve-standalone"',
            "name": '"openobserve"',
            "namespace": '"monitoring"',
            "wait": "true",
            "timeout": "600",
            "depends_on": "[kubernetes_secret_v1.openobserve_root]",
            "values": '[file("${path.module}/values/openobserve-values.yaml")]',
        }
        for attr, value in sorted(expected.items()):
            with self.subTest(attribute=attr):
                self.assertEqual(_attr(helm, attr), value)

    def test_network_policy_limits_ingress_to_monitoring(self):
        policy = _resource(POLICY)

        metadata = _children(policy, "metadata")
        self.assertEqual(len(metadata), 1, "policy must have exactly one metadata block")
        self.assertRegex(metadata[0]["body"], r'(?m)^\s*name\s*=\s*"openobserve-ingress"\s*$')
        self.assertRegex(metadata[0]["body"], r'(?m)^\s*namespace\s*=\s*"monitoring"\s*$')

        specs = _children(policy, "spec")
        self.assertEqual(len(specs), 1, "policy must have exactly one spec block")
        spec = specs[0]
        self.assertEqual(_attr(spec, "policy_types"), '["Ingress"]')

        pod_selectors = _children(spec, "pod_selector")
        self.assertEqual(len(pod_selectors), 1, "policy must select the OpenObserve pod by label")
        self.assertRegex(pod_selectors[0]["body"],
                         r'"app\.kubernetes\.io/name"\s*=\s*"openobserve-standalone"')

        rules = _children(spec, "ingress")
        self.assertEqual(len(rules), 1, "policy must have exactly one ingress rule")
        froms = _children(rules[0], "from")
        self.assertEqual(len(froms), 1, "the ingress rule must have exactly one source")
        self.assertEqual(_children(froms[0], "ip_block"), [], "the ingress source must not be an IP block")
        self.assertEqual(_children(froms[0], "pod_selector"), [],
                         "the ingress source must be every pod in the namespace, not a pod selector")
        selectors = _children(froms[0], "namespace_selector")
        self.assertEqual(len(selectors), 1, "the ingress source must be a namespace selector")
        self.assertRegex(selectors[0]["body"],
                         r'"kubernetes\.io/metadata\.name"\s*=\s*"monitoring"')

        ports = _children(rules[0], "ports")
        self.assertEqual(sorted(_attr(p, "port").strip('"') for p in ports), ["5080", "5081"],
                         "ingress must allow exactly ports 5080 and 5081")
        for p in ports:
            with self.subTest(port=_attr(p, "port")):
                self.assertEqual(_attr(p, "protocol"), '"TCP"')


if __name__ == "__main__":
    unittest.main()
