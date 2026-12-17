import json
import os
import re
import unittest

from test_openobserve_terraform import _attr, _blocks, _children, _scan, _top_blocks

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TF_DIR = os.path.join(REPO_ROOT, "terraform")
VARIABLES_PATH = os.path.join(TF_DIR, "variables.tf")
OPENOBSERVE_PATH = os.path.join(TF_DIR, "openobserve.tf")
INGRESS_PATH = os.path.join(TF_DIR, "openobserve_ingress.tf")
ENABLEMENT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "enablement.json")

INGRESS = ("kubernetes_ingress_v1", "openobserve")
POLICY = ("kubernetes_network_policy_v1", "openobserve")
FLAG = "openobserve_ingress_enabled"


def _read(path):
    if not os.path.isfile(path):
        raise AssertionError("%s does not exist" % os.path.relpath(path, REPO_ROOT))
    with open(path) as fh:
        return fh.read()


def _find(path, kind, labels):
    for block in _top_blocks(path):
        if block["type"] == kind and block["labels"] == labels:
            return block
    raise AssertionError("%s %s is not declared in %s"
                         % (kind, ".".join(labels), os.path.relpath(path, REPO_ROOT)))


def _variable(name):
    return _find(VARIABLES_PATH, "variable", (name,))


def _ingress():
    return _find(INGRESS_PATH, "resource", INGRESS)


def _policy():
    return _find(OPENOBSERVE_PATH, "resource", POLICY)


def _dynamic_ingress(policy):
    spec = _children(policy, "spec")
    assert len(spec) == 1, "policy must have exactly one spec block"
    return [d for d in _children(spec[0], "dynamic") if d["labels"] == ("ingress",)]


class OpenObserveIngressTests(unittest.TestCase):

    def test_ingress_flag_default_matches_enablement_record(self):
        with open(ENABLEMENT_PATH) as fh:
            record = json.load(fh)
        self.assertIn(FLAG, record, "enablement.json must record %s" % FLAG)
        self.assertIs(type(record[FLAG]), bool, "enablement.json must record a JSON boolean")
        block = _variable(FLAG)
        self.assertEqual(_attr(block, "type"), "bool")
        self.assertEqual(_attr(block, "default"), "true" if record[FLAG] else "false")

    def test_ingress_is_gated_by_count_and_both_flags(self):
        block = _ingress()
        count = _attr(block, "count")
        self.assertEqual(count, "var.openobserve_ingress_enabled && var.openobserve_enabled ? 1 : 0")
        resources = [b for b in _top_blocks(INGRESS_PATH) if b["type"] == "resource"]
        self.assertEqual([b["labels"] for b in resources], [INGRESS],
                         "openobserve_ingress.tf must declare exactly the one ingress resource")

    def test_ingress_host_tls_and_backend(self):
        text = _read(INGRESS_PATH)
        top = _top_blocks(INGRESS_PATH)
        locals_blocks = [b for b in top if b["type"] == "locals"]
        self.assertEqual(len(locals_blocks), 1, "openobserve_ingress.tf needs one locals block")
        self.assertEqual(_attr(locals_blocks[0], "openobserve_host"), '"observe.${var.base_domain}"')

        ing = _ingress()
        metadata = _children(ing, "metadata")
        self.assertEqual(len(metadata), 1)
        self.assertRegex(metadata[0]["body"], r'(?m)^\s*name\s*=\s*"openobserve"\s*$')
        self.assertRegex(metadata[0]["body"], r'(?m)^\s*namespace\s*=\s*"monitoring"\s*$')
        for key, value in [("proxy-body-size", "8m"), ("proxy-read-timeout", "300"),
                           ("proxy-send-timeout", "300"), ("backend-protocol", "HTTP")]:
            with self.subTest(annotation=key):
                self.assertRegex(metadata[0]["body"],
                                 r'"nginx\.ingress\.kubernetes\.io/%s"\s*=\s*"%s"' % (key, value))

        depends = _attr(ing, "depends_on") or ""
        self.assertIn("helm_release.ingress_nginx", depends)
        self.assertIn("kubernetes_secret_v1.cloudflare_origin_monitoring", depends)

        lifecycles = _children(ing, "lifecycle")
        self.assertEqual(len(lifecycles), 1, "ingress needs exactly one lifecycle block")
        preconditions = _children(lifecycles[0], "precondition")
        self.assertEqual(len(preconditions), 1, "lifecycle needs exactly one precondition")
        self.assertIn("var.headlamp_enabled", _attr(preconditions[0], "condition") or "")
        message = _attr(preconditions[0], "error_message") or ""
        self.assertIn("headlamp_enabled", message, "error_message must name the variable")

        specs = _children(ing, "spec")
        self.assertEqual(len(specs), 1)
        spec = specs[0]
        self.assertEqual(_attr(spec, "ingress_class_name"), '"nginx"')
        tls = _children(spec, "tls")
        self.assertEqual(len(tls), 1, "exactly one tls block")
        self.assertEqual(_attr(tls[0], "secret_name"), '"cloudflare-origin"')
        self.assertIn("local.openobserve_host", tls[0]["body"])
        rules = _children(spec, "rule")
        self.assertEqual(len(rules), 1, "exactly one rule (no second host)")
        self.assertEqual(_attr(rules[0], "host"), "local.openobserve_host")
        http = _children(rules[0], "http")
        self.assertEqual(len(http), 1)
        paths = _children(http[0], "path")
        self.assertEqual(len(paths), 1, "exactly one path")
        self.assertEqual(_attr(paths[0], "path"), '"/"')
        self.assertEqual(_attr(paths[0], "path_type"), '"Prefix"')
        self.assertRegex(paths[0]["body"], r'name\s*=\s*"openobserve"')
        self.assertRegex(paths[0]["body"], r'number\s*=\s*5080\b')
        self.assertNotIn("5081", text)
        hosts = re.findall(r"observe\.", _scan(text, False))
        self.assertEqual(len(hosts), 1, "only one hostname may be declared")

    def test_network_policy_opens_only_5080_to_ingress_nginx_when_enabled(self):
        policy = _policy()
        dynamics = _dynamic_ingress(policy)
        self.assertEqual(len(dynamics), 1, "policy needs exactly one dynamic ingress block")
        dyn = dynamics[0]
        self.assertEqual(_attr(dyn, "for_each"), "var.openobserve_ingress_enabled ? [1] : []")
        contents = _children(dyn, "content")
        self.assertEqual(len(contents), 1)
        froms = _children(contents[0], "from")
        self.assertEqual(len(froms), 1, "one from item holding both selectors")
        ns = _children(froms[0], "namespace_selector")
        pods = _children(froms[0], "pod_selector")
        self.assertEqual(len(ns), 1)
        self.assertEqual(len(pods), 1)
        self.assertRegex(ns[0]["body"], r'"kubernetes\.io/metadata\.name"\s*=\s*"ingress"')
        self.assertRegex(pods[0]["body"], r'"app\.kubernetes\.io/name"\s*=\s*"ingress-nginx"')
        ports = _children(contents[0], "ports")
        self.assertEqual([_attr(p, "port").strip('"') for p in ports], ["5080"])
        self.assertEqual(_attr(ports[0], "protocol"), '"TCP"')

        spec = _children(policy, "spec")[0]
        base = _children(spec, "ingress")
        self.assertEqual(len(base), 1, "the base rule stays a single static ingress block")
        base_froms = _children(base[0], "from")
        self.assertEqual(len(base_froms), 1)
        self.assertRegex(base_froms[0]["body"], r'"kubernetes\.io/metadata\.name"\s*=\s*"monitoring"')
        self.assertEqual(sorted(_attr(p, "port").strip('"') for p in _children(base[0], "ports")),
                         ["5080", "5081"])

    def test_no_public_grpc_route(self):
        text = _read(INGRESS_PATH)
        self.assertNotIn("5081", text)
        self.assertNotIn("grpc", text.lower())
        dynamics = _dynamic_ingress(_policy())
        self.assertEqual(len(dynamics), 1)
        ports = _children(_children(dynamics[0], "content")[0], "ports")
        self.assertEqual([_attr(p, "port").strip('"') for p in ports], ["5080"])
        self.assertNotIn("5081", dynamics[0]["body"])


if __name__ == "__main__":
    unittest.main()
