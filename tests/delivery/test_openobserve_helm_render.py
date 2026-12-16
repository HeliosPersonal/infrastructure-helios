import json
import os
import re
import unittest

from docker_gate import require_helm
from helm_render import render_openobserve, split_docs

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(TESTS_DIR))
VALUES_PATH = os.path.join(REPO_ROOT, "terraform", "values", "openobserve-values.yaml")
TF_PATH = os.path.join(REPO_ROOT, "terraform", "openobserve.tf")
PINS_PATH = os.path.join(TESTS_DIR, "pins.json")
CRITERIA_PATH = os.path.join(TESTS_DIR, "fixtures", "openobserve-criteria.json")

DEFAULT_CREDENTIAL_MARKERS = (
    "Complexpass#123",
    "root@example.com",
    "cm9vdEBleGFtcGxlLmNvbTpDb21wbGV4cGFzcyMxMjM=",
)

_RENDER_CACHE = {}


def _render():
    """Render once per run; callers have already passed require_helm."""
    if "text" not in _RENDER_CACHE:
        _RENDER_CACHE["text"] = render_openobserve(VALUES_PATH)
    return _RENDER_CACHE["text"]


def _doc(kind, name):
    matches = [d for d in split_docs(_render()) if d["kind"] == kind and d["name"] == name]
    if len(matches) != 1:
        raise AssertionError("expected one %s/%s in the render, found %d" % (kind, name, len(matches)))
    return matches[0]["text"]


def _json(path):
    with open(path) as fh:
        return json.load(fh)


def _pins():
    return _json(PINS_PATH)["openobserve"]


def _criteria():
    return _json(CRITERIA_PATH)["openobserve"]


def _tf_text():
    with open(TF_PATH) as fh:
        return fh.read()


def _tf_block(text, header):
    m = re.search(r'(?ms)^%s \{\n(.*?)^\}' % re.escape(header), text)
    if m is None:
        raise AssertionError("%s is not declared in terraform/openobserve.tf" % header)
    return m.group(1)


def _section(text, key):
    """Lines nested under the first `key:` line, found by indentation."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^(\s*)%s:\s*$" % re.escape(key), line)
        if m:
            base = len(m.group(1))
            body = []
            for line in lines[i + 1:]:
                if not line.strip():
                    continue
                indent = len(line) - len(line.lstrip(" "))
                if indent <= base:
                    break
                body.append(line)
            return "\n".join(body)
    raise AssertionError("no %s: section in the rendered StatefulSet" % key)


def _scalar(text, key):
    m = re.search(r"(?m)^\s*%s:\s*(\S+)\s*$" % re.escape(key), text)
    if m is None:
        raise AssertionError("no %s value in the rendered StatefulSet" % key)
    return m.group(1)


def _cpu_milli(value):
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(m?)", value)
    if m is None:
        raise AssertionError("unsupported cpu quantity %r" % value)
    number = float(m.group(1))
    return int(round(number if m.group(2) == "m" else number * 1000))


def _memory_mi(value):
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(Mi|Gi)", value)
    if m is None:
        raise AssertionError("unsupported memory quantity %r" % value)
    number = float(m.group(1))
    return int(round(number if m.group(2) == "Mi" else number * 1024))


class OpenObserveRenderTests(unittest.TestCase):

    def test_chart_and_image_are_pinned(self):
        require_helm(self)
        pins = _pins()
        statefulset = _doc("StatefulSet", "openobserve")

        image = re.search(r'(?m)^\s*image:\s*"([^"]+)"', statefulset)
        self.assertIsNotNone(image, "rendered StatefulSet has no container image")
        self.assertEqual(image.group(1), pins["image"])

        self.assertIn("helm.sh/chart: %s-%s" % (pins["chartName"], pins["chart"]), statefulset,
                      "rendered chart label must carry the pinned chart version")

        helm = _tf_block(_tf_text(), 'resource "helm_release" "openobserve"')
        self.assertRegex(helm, r'(?m)^\s*version\s*=\s*"%s"\s*$' % re.escape(pins["chart"]))
        self.assertRegex(helm, r'(?m)^\s*chart\s*=\s*"%s"\s*$' % re.escape(pins["chartName"]))

    def test_no_ingress_or_public_service(self):
        require_helm(self)
        docs = split_docs(_render())
        self.assertFalse("Ingress" in [d["kind"] for d in docs], "the render must not contain an Ingress")
        self.assertIsNone(re.search(r"(?m)^\s*type:\s*(LoadBalancer|NodePort|ExternalName)\b", _render()),
                          "the render must not expose a LoadBalancer, NodePort or ExternalName service")

        services = [d for d in docs if d["kind"] == "Service"]
        self.assertTrue(services, "the render must contain the OpenObserve Service")
        for svc in services:
            with self.subTest(service=svc["name"]):
                m = re.search(r"(?m)^  type:[ \t]*(\S+)", svc["text"])
                if m is not None:
                    self.assertEqual(m.group(1), "ClusterIP")
        main = [d for d in services if d["name"] == "openobserve"]
        self.assertEqual(len(main), 1)
        self.assertRegex(main[0]["text"], r"(?m)^  type:[ \t]*ClusterIP[ \t]*$",
                         "the openobserve Service must declare type ClusterIP explicitly")

    def test_no_default_credentials_in_render(self):
        require_helm(self)
        render = _render()
        # Boolean checks keep failure output short; assertNotIn would print the whole render.
        for index, marker in enumerate(DEFAULT_CREDENTIAL_MARKERS):
            with self.subTest(marker_index=index):
                self.assertFalse(marker in render, "chart default credential %d is still rendered" % index)
        self.assertIsNone(re.search(r"(?m)^\s*ZO_ROOT_USER_(EMAIL|PASSWORD)\s*:", render),
                          "root email and password must not be literal Secret or ConfigMap values")
        for m in re.finditer(r"(?m)^\s*ZO_TRACING_HEADER_VALUE:[ \t]*(.*)$", render):
            with self.subTest(line="ZO_TRACING_HEADER_VALUE"):
                self.assertEqual(m.group(1).strip(), '""',
                                 "the chart's default tracing credential must be neutralized")

    def test_root_credentials_come_from_existing_secret(self):
        require_helm(self)
        statefulset = _doc("StatefulSet", "openobserve")
        for key in ("ZO_ROOT_USER_EMAIL", "ZO_ROOT_USER_PASSWORD"):
            with self.subTest(key=key):
                pattern = (r"- name: %s\s*\n\s*valueFrom:\s*\n\s*secretKeyRef:\s*\n"
                           r"\s*name: openobserve-root\s*\n\s*key: %s\b") % (key, key)
                self.assertRegex(statefulset, pattern)
        secret_names = [d["name"] for d in split_docs(_render()) if d["kind"] == "Secret"]
        self.assertFalse("openobserve-root" in secret_names,
                         "the chart must not create the root Secret; Terraform owns it")

    def test_pvc_size_and_access_mode(self):
        require_helm(self)
        statefulset = _doc("StatefulSet", "openobserve")
        tail = statefulset[statefulset.index("volumeClaimTemplates:"):]
        expected_size = "%dGi" % _criteria()["pvcSizeGi"]

        storage = re.search(r'(?m)^\s*storage:\s*"?([0-9]+Gi)"?\s*$', tail)
        self.assertIsNotNone(storage, "the data claim has no storage request")
        self.assertEqual(storage.group(1), expected_size)

        access = re.search(r'accessModes:\s*\n\s*-\s*"?([A-Za-z]+)"?', tail)
        self.assertIsNotNone(access, "the data claim has no access mode")
        self.assertEqual(access.group(1), "ReadWriteOnce")

    def test_data_volume_is_a_claim_not_emptydir(self):
        require_helm(self)
        statefulset = _doc("StatefulSet", "openobserve")
        self.assertNotIn("emptyDir", statefulset, "the data volume must not be an emptyDir")
        self.assertRegex(statefulset, r"volumeClaimTemplates:[\s\S]*?\n\s*name:\s*data\b",
                         "the data volume must be a volumeClaimTemplates claim named data")
        self.assertRegex(statefulset, r"- name: data\s*\n\s*mountPath: /data\b",
                         "the claim must be mounted at /data")

    def test_network_policy_limits_ingress_to_monitoring(self):
        # Static text check: kubernetes_network_policy_v1 nests its fields in spec { }, and
        # test_openobserve_terraform.py already checks the structure. Only the namespace
        # selector and the two ports are asserted here.
        policy = _tf_block(_tf_text(), 'resource "kubernetes_network_policy_v1" "openobserve"')
        self.assertRegex(policy, r'"kubernetes\.io/metadata\.name"\s*=\s*"monitoring"')
        for port in ("5080", "5081"):
            with self.subTest(port=port):
                self.assertRegex(policy, r'port\s*=\s*"%s"' % port)

    def test_requests_and_limits_equal_criteria(self):
        require_helm(self)
        criteria = _criteria()
        statefulset = _doc("StatefulSet", "openobserve")
        resources = _section(statefulset, "resources")
        limits = _section(resources, "limits")
        requests = _section(resources, "requests")

        actual = {
            "cpuRequestMilli": _cpu_milli(_scalar(requests, "cpu")),
            "cpuLimitMilli": _cpu_milli(_scalar(limits, "cpu")),
            "memoryRequestMi": _memory_mi(_scalar(requests, "memory")),
            "memoryLimitMi": _memory_mi(_scalar(limits, "memory")),
        }
        for key, value in sorted(actual.items()):
            with self.subTest(criterion=key):
                self.assertEqual(value, criteria[key])


if __name__ == "__main__":
    unittest.main()
