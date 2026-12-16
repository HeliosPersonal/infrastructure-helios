import os
import unittest

import delivery_render

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DESCRIPTOR_PATH = os.path.join(REPO_ROOT, "terraform", "delivery", "constant-learning-production.json")

NAME = "constant-learning-deployer"
NS = "apps-production"
SUBJECT = {"kind": "ServiceAccount", "name": NAME, "namespace": NS}
POD = "constant-learning-7d9f8c6b5-abcde"
MANAGED_BY = {"app.kubernetes.io/managed-by": "helios-delivery-fixture"}
FORBIDDEN_VERBS = {"create", "delete", "deletecollection", "escalate", "bind", "impersonate", "*"}


def _load():
    return delivery_render.load_descriptor(DESCRIPTOR_PATH)


def _grants(manifests, kinds):
    """Flatten rules of the given kinds into (group, resource, name, verb) tuples."""
    out = set()
    for manifest in manifests:
        if manifest["kind"] not in kinds:
            continue
        for rule in manifest.get("rules", []):
            for group in rule.get("apiGroups", []):
                for resource in rule.get("resources", []):
                    for name in rule.get("resourceNames", [None]):
                        for verb in rule.get("verbs", []):
                            out.add((group, resource, name, verb))
    return out


def _expected_role_grants():
    grants = set()

    def add(group, resource, name, verbs):
        for verb in verbs:
            grants.add((group, resource, name, verb))

    add("apps", "deployments", "constant-learning", ["get", "list", "watch", "patch", "update"])
    add("apps", "deployments/status", "constant-learning", ["get"])
    add("", "services", "constant-learning", ["get", "patch", "update"])
    add("networking.k8s.io", "ingresses", "constant-learning", ["get", "patch", "update"])
    add("", "secrets", "constant-learning-infisical", ["get", "patch", "update"])
    add("", "secrets", "cloudflare-origin", ["get"])
    return grants


class RbacInPlaceTests(unittest.TestCase):

    def test_in_place_render_has_exact_object_list(self):
        manifests = delivery_render.render_rbac(_load(), "in-place")
        actual = sorted(
            (m["apiVersion"], m["kind"], m["metadata"]["name"], m["metadata"].get("namespace")) for m in manifests
        )
        expected = sorted([
            ("v1", "ServiceAccount", NAME, NS),
            ("rbac.authorization.k8s.io/v1", "Role", NAME, NS),
            ("rbac.authorization.k8s.io/v1", "RoleBinding", NAME, NS),
            ("rbac.authorization.k8s.io/v1", "ClusterRole", NAME + "-namespace", None),
            ("rbac.authorization.k8s.io/v1", "ClusterRoleBinding", NAME + "-namespace", None),
        ])
        self.assertEqual(actual, expected)

        for m in manifests:
            self.assertEqual(m["metadata"]["labels"], MANAGED_BY, m["kind"])

        expected_refs = {
            "RoleBinding": ("Role", NAME),
            "ClusterRoleBinding": ("ClusterRole", NAME + "-namespace"),
        }
        for m in manifests:
            if m["kind"] not in expected_refs:
                continue
            ref_kind, ref_name = expected_refs[m["kind"]]
            self.assertEqual(m["roleRef"], {
                "apiGroup": "rbac.authorization.k8s.io", "kind": ref_kind, "name": ref_name,
            }, m["kind"])
            self.assertEqual(m["subjects"], [SUBJECT], m["kind"])

    def test_role_rules_use_resource_names(self):
        manifests = delivery_render.render_rbac(_load(), "in-place")
        roles = [m for m in manifests if m["kind"] == "Role"]
        self.assertEqual(len(roles), 1)
        for rule in roles[0]["rules"]:
            self.assertTrue(rule.get("resourceNames"), "rule without resourceNames: %r" % (rule,))
        self.assertEqual(_grants(manifests, ("Role",)), _expected_role_grants())

    def test_no_create_delete_or_pods(self):
        manifests = delivery_render.render_rbac(_load(), "in-place")
        grants = _grants(manifests, ("Role", "ClusterRole"))
        verbs = {g[3] for g in grants}
        resources = {g[1] for g in grants}
        self.assertEqual(verbs & FORBIDDEN_VERBS, set())
        self.assertEqual({r for r in resources if r == "pods" or r.startswith("pods/") or r == "*"}, set())


class RbacDenialTests(unittest.TestCase):

    def setUp(self):
        self.manifests = delivery_render.render_rbac(_load(), "in-place")

    def test_denied_on_each_neighbor_deployment(self):
        neighbors = ["profile-svc", "stats-svc", "chat-svc", "estimation-svc", "notification-svc",
                     "overflow-webapp", "searxng"]
        for neighbor in neighbors:
            for verb in ["get", "patch", "update", "delete"]:
                with self.subTest(neighbor=neighbor, verb=verb):
                    self.assertFalse(delivery_render.can(
                        self.manifests, SUBJECT, verb, "apps", "deployments", neighbor, NS))

    def test_cloudflare_origin_read_only(self):
        self.assertTrue(delivery_render.can(
            self.manifests, SUBJECT, "get", "", "secrets", "cloudflare-origin", NS))
        for verb in ["patch", "update", "delete"]:
            with self.subTest(verb=verb):
                self.assertFalse(delivery_render.can(
                    self.manifests, SUBJECT, verb, "", "secrets", "cloudflare-origin", NS))

    def test_other_secrets_and_configmaps_denied(self):
        descriptor = _load()
        secrets = set(["infisical-creds"]) | set(descriptor["neighbors"]["secrets"])
        configmaps = set(["overflow-infra-config"]) | set(descriptor["neighbors"]["configmaps"])
        targets = [("secrets", s) for s in sorted(secrets)] + [("configmaps", c) for c in sorted(configmaps)]
        for resource, name in targets:
            for verb in ["get", "patch"]:
                with self.subTest(resource=resource, name=name, verb=verb):
                    self.assertFalse(delivery_render.can(
                        self.manifests, SUBJECT, verb, "", resource, name, NS))

    def test_pods_denied_in_place(self):
        cases = [
            ("get", "pods"), ("list", "pods"), ("watch", "pods"), ("delete", "pods"),
            ("get", "pods/log"), ("get", "pods/exec"), ("create", "pods/exec"),
        ]
        for verb, resource in cases:
            with self.subTest(verb=verb, resource=resource):
                self.assertFalse(delivery_render.can(self.manifests, SUBJECT, verb, "", resource, POD, NS))

    def test_scope_not_provable_in_place(self):
        self.assertIs(delivery_render.scope_provable(_load()), False)

    def test_denied_in_other_namespaces(self):
        for ns in ["apps-staging", "infra-production", "ingress", "monitoring"]:
            for verb in ["get", "patch"]:
                with self.subTest(namespace=ns, verb=verb):
                    self.assertFalse(delivery_render.can(
                        self.manifests, SUBJECT, verb, "apps", "deployments", "constant-learning", ns))
            with self.subTest(namespace=ns, resource="secrets"):
                self.assertFalse(delivery_render.can(
                    self.manifests, SUBJECT, "get", "", "secrets", "constant-learning-infisical", ns))

    def test_denied_cluster_writes(self):
        self.assertFalse(delivery_render.can(self.manifests, SUBJECT, "patch", "", "namespaces", NS, ""))
        self.assertFalse(delivery_render.can(self.manifests, SUBJECT, "delete", "", "namespaces", NS, ""))
        self.assertFalse(delivery_render.can(
            self.manifests, SUBJECT, "create", "rbac.authorization.k8s.io", "clusterrolebindings", "x", ""))

    def test_allowed_on_own_objects(self):
        self.assertTrue(delivery_render.can(
            self.manifests, SUBJECT, "patch", "apps", "deployments", "constant-learning", NS))
        self.assertTrue(delivery_render.can(
            self.manifests, SUBJECT, "get", "apps", "deployments", "constant-learning", NS))
        self.assertTrue(delivery_render.can(self.manifests, SUBJECT, "get", "", "namespaces", NS, ""))

    def test_namespace_get_denied_for_other_namespaces(self):
        self.assertTrue(delivery_render.can(self.manifests, SUBJECT, "get", "", "namespaces", NS, ""))
        for ns in ["monitoring", "apps-staging", "infra-production", "ingress"]:
            with self.subTest(namespace=ns):
                self.assertFalse(delivery_render.can(self.manifests, SUBJECT, "get", "", "namespaces", ns, ""))

    def test_wrong_name_or_namespace_subject_denied(self):
        wrong_subjects = [
            {"kind": "ServiceAccount", "name": "other-deployer", "namespace": NS},
            {"kind": "ServiceAccount", "name": NAME, "namespace": "apps-staging"},
        ]
        for subject in wrong_subjects:
            with self.subTest(subject=subject):
                self.assertFalse(delivery_render.can(
                    self.manifests, subject, "get", "apps", "deployments", "constant-learning", NS))
        self.assertTrue(delivery_render.can(
            self.manifests, SUBJECT, "get", "apps", "deployments", "constant-learning", NS))


if __name__ == "__main__":
    unittest.main()
