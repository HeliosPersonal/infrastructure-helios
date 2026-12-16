import copy
import json
import os
import re
import unittest

import delivery_render

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DESCRIPTOR_PATH = os.path.join(REPO_ROOT, "terraform", "delivery", "constant-learning-production.json")

NAME = "constant-learning-deployer"
DEDICATED_NS = "constant-learning-production"
DEDICATED_SA = {"kind": "ServiceAccount", "name": NAME, "namespace": DEDICATED_NS}
APPS_PROD_SA = {"kind": "ServiceAccount", "name": NAME, "namespace": "apps-production"}
POD = "constant-learning-7d9f8c6b5-abcde"
MANAGED_BY = {"app.kubernetes.io/managed-by": "helios-delivery-fixture"}
DNS_LABEL = re.compile(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")


def _load():
    return delivery_render.load_descriptor(DESCRIPTOR_PATH)


class DedicatedNamespaceTests(unittest.TestCase):

    def test_dedicated_namespace_objects(self):
        manifests = delivery_render.render_rbac(_load(), "dedicated-namespace")
        actual = sorted(
            (m["apiVersion"], m["kind"], m["metadata"]["name"], m["metadata"].get("namespace")) for m in manifests
        )
        expected = sorted([
            ("v1", "Namespace", DEDICATED_NS, None),
            ("v1", "ServiceAccount", NAME, DEDICATED_NS),
            ("rbac.authorization.k8s.io/v1", "Role", NAME, DEDICATED_NS),
            ("rbac.authorization.k8s.io/v1", "RoleBinding", NAME, DEDICATED_NS),
        ])
        self.assertEqual(actual, expected)

        namespace = [m for m in manifests if m["kind"] == "Namespace"][0]
        self.assertEqual(namespace["metadata"]["labels"].get("olympus.dev/project"), "constant-learning")
        for m in manifests:
            self.assertEqual(m["metadata"]["labels"].get("app.kubernetes.io/managed-by"),
                             MANAGED_BY["app.kubernetes.io/managed-by"], m["kind"])

        binding = [m for m in manifests if m["kind"] == "RoleBinding"][0]
        self.assertEqual(binding["roleRef"], {
            "apiGroup": "rbac.authorization.k8s.io", "kind": "Role", "name": NAME,
        })
        self.assertEqual(binding["subjects"], [DEDICATED_SA])

    def test_dedicated_namespace_grants_pod_access(self):
        manifests = delivery_render.render_rbac(_load(), "dedicated-namespace")
        for group, resource in [("apps", "deployments"), ("", "services"), ("networking.k8s.io", "ingresses"),
                                ("", "secrets"), ("", "pods")]:
            for verb in ["get", "list", "watch", "create", "patch", "update"]:
                with self.subTest(resource=resource, verb=verb):
                    self.assertTrue(delivery_render.can(
                        manifests, DEDICATED_SA, verb, group, resource, POD, DEDICATED_NS))
        with self.subTest(resource="pods/log"):
            self.assertTrue(delivery_render.can(manifests, DEDICATED_SA, "get", "", "pods/log", POD, DEDICATED_NS))

    def test_dedicated_namespace_touches_nothing_in_apps_production(self):
        manifests = delivery_render.render_rbac(_load(), "dedicated-namespace")
        self.assertNotIn("apps-production", json.dumps(manifests, sort_keys=True))
        for m in manifests:
            self.assertNotEqual(m["metadata"].get("namespace"), "apps-production", m["kind"])
        self.assertFalse(delivery_render.can(manifests, APPS_PROD_SA, "get", "", "pods", POD, "apps-production"))
        self.assertFalse(delivery_render.can(
            manifests, APPS_PROD_SA, "patch", "apps", "deployments", "constant-learning", "apps-production"))
        self.assertFalse(delivery_render.can(manifests, DEDICATED_SA, "get", "", "pods", POD, "apps-production"))

    def test_dedicated_identity_denied_beyond_granted_verbs(self):
        manifests = delivery_render.render_rbac(_load(), "dedicated-namespace")
        denied = [
            ("delete", "", "pods", POD, DEDICATED_NS),
            ("create", "", "pods/exec", POD, DEDICATED_NS),
            ("create", "rbac.authorization.k8s.io", "clusterrolebindings", "x", ""),
        ]
        for verb, group, resource, name, ns in denied:
            with self.subTest(verb=verb, resource=resource, namespace=ns):
                self.assertFalse(delivery_render.can(manifests, DEDICATED_SA, verb, group, resource, name, ns))

    def test_dedicated_identity_denied_in_other_namespaces(self):
        manifests = delivery_render.render_rbac(_load(), "dedicated-namespace")
        for ns in ["apps-production", "apps-staging", "infra-production", "ingress", "monitoring"]:
            for verb, group, resource in [("get", "", "pods"), ("list", "apps", "deployments"),
                                          ("patch", "", "secrets")]:
                with self.subTest(namespace=ns, verb=verb, resource=resource):
                    self.assertFalse(delivery_render.can(
                        manifests, DEDICATED_SA, verb, group, resource, "constant-learning", ns))

    def test_descriptor_unchanged_by_render(self):
        descriptor = _load()
        before = copy.deepcopy(descriptor)
        delivery_render.render_rbac(descriptor, "in-place")
        delivery_render.render_rbac(descriptor, "dedicated-namespace")
        self.assertEqual(descriptor, before)
        with open(DESCRIPTOR_PATH) as fh:
            self.assertEqual(descriptor, json.load(fh))

    def test_dedicated_namespace_name_fits_dns_label(self):
        descriptor = _load()
        manifests = delivery_render.render_rbac(descriptor, "dedicated-namespace")
        namespaces = [m for m in manifests if m["kind"] == "Namespace"]
        self.assertEqual(len(namespaces), 1)
        name = namespaces[0]["metadata"]["name"]
        self.assertEqual(name, descriptor["fallback"]["namespace"])
        self.assertLessEqual(len(name), 63)
        self.assertIsNotNone(DNS_LABEL.fullmatch(name), name)


if __name__ == "__main__":
    unittest.main()
