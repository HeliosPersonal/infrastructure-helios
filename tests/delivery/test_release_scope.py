"""The release Role grants nothing beyond the three Constant Learning objects (constant-learning-poc T6, AC-06)."""
import json
import os
import unittest

import delivery_render

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
ROLE_PATH = os.path.join(REPO_ROOT, "deploy", "targets", "constant-learning-release-role.json")
TARGET_PATH = os.path.join(REPO_ROOT, "deploy", "targets", "constant-learning-production.yaml")
EXPECTED_PATH = os.path.join(HERE, "fixtures", "release-role.expected-rules.json")

NAME = "constant-learning-release"
APP = "constant-learning"
NS = "apps-production"
SUBJECT = {"kind": "ServiceAccount", "name": NAME, "namespace": NS}
RBAC = "rbac.authorization.k8s.io"
NETWORKING = "networking.k8s.io"
VERBS = ("get", "list", "watch", "patch", "update", "delete")
NEIGHBORS = ("profile-svc", "stats-svc", "chat-svc", "estimation-svc", "notification-svc",
             "overflow-webapp", "searxng")
SECRETS = ("constant-learning-infisical", "cloudflare-origin", "infisical-creds", "infisical-credentials",
           "ibkr-basic-auth", "ghcr-pull-secret", "searxng-secret")


def _json(path):
    if not os.path.isfile(path):
        raise AssertionError("not implemented: %s is missing" % os.path.relpath(path, REPO_ROOT))
    with open(path) as fh:
        return json.load(fh)


class ReleaseScopeTests(unittest.TestCase):

    def setUp(self):
        self.rules = _json(ROLE_PATH)
        self.manifests = [
            {"apiVersion": RBAC + "/v1", "kind": "Role", "metadata": {"name": NAME, "namespace": NS},
             "rules": self.rules},
            {"apiVersion": RBAC + "/v1", "kind": "RoleBinding", "metadata": {"name": NAME, "namespace": NS},
             "roleRef": {"apiGroup": RBAC, "kind": "Role", "name": NAME}, "subjects": [SUBJECT]},
        ]

    def can(self, verb, group, resource, name, namespace=NS):
        return delivery_render.can(self.manifests, SUBJECT, verb, group, resource, name, namespace)

    def assert_denied(self, verb, group, resource, name, namespace=NS):
        self.assertFalse(self.can(verb, group, resource, name, namespace),
                         "%s %s/%s %s in %s must be denied" % (verb, group, resource, name, namespace))

    def test_role_rules_equal_expected_fixture(self):
        self.assertEqual(self.rules, _json(EXPECTED_PATH))

    def test_denied_on_each_neighbor_deployment(self):
        for name in NEIGHBORS:
            for verb in VERBS:
                with self.subTest(name=name, verb=verb):
                    self.assert_denied(verb, "apps", "deployments", name)

    def test_all_secrets_denied(self):
        for name in SECRETS + (None,):
            for verb in VERBS + ("create",):
                with self.subTest(name=name, verb=verb):
                    self.assert_denied(verb, "", "secrets", name)

    def test_configmaps_denied(self):
        for name in (APP, "kube-root-ca.crt", None):
            for verb in VERBS + ("create",):
                with self.subTest(name=name, verb=verb):
                    self.assert_denied(verb, "", "configmaps", name)

    def test_other_services_and_ingresses_denied(self):
        for group, resource in (("", "services"), (NETWORKING, "ingresses")):
            for name in NEIGHBORS:
                for verb in VERBS:
                    with self.subTest(resource=resource, name=name, verb=verb):
                        self.assert_denied(verb, group, resource, name)

    def test_pods_and_exec_denied(self):
        for resource in ("pods", "pods/exec", "pods/log", "pods/attach", "pods/portforward"):
            for verb in VERBS + ("create",):
                with self.subTest(resource=resource, verb=verb):
                    self.assert_denied(verb, "", resource, APP)

    def test_create_delete_and_unnamed_list_denied(self):
        for group, resource in (("apps", "deployments"), ("", "services"), (NETWORKING, "ingresses")):
            for verb, name in (("create", None), ("create", APP), ("delete", APP), ("deletecollection", None),
                               ("list", None), ("watch", None)):
                with self.subTest(resource=resource, verb=verb, name=name):
                    self.assert_denied(verb, group, resource, name)

    def test_other_namespaces_denied(self):
        for namespace in ("apps-staging", "infra-production", "ingress", "monitoring", "olympus",
                          "olympus-agents", "kube-system"):
            for verb in VERBS:
                with self.subTest(namespace=namespace, verb=verb):
                    self.assert_denied(verb, "apps", "deployments", APP, namespace)

    def test_cluster_scope_denied(self):
        for group, resource in (("", "namespaces"), ("", "nodes"), (RBAC, "clusterroles"),
                                (RBAC, "clusterrolebindings")):
            for verb in VERBS + ("create",):
                with self.subTest(resource=resource, verb=verb):
                    self.assert_denied(verb, group, resource, APP, None)

    def test_own_objects_allowed(self):
        allowed = [("apps", "deployments", verb) for verb in ("get", "list", "watch", "patch", "update")]
        allowed += [(group, resource, verb)
                    for group, resource in (("", "services"), (NETWORKING, "ingresses"))
                    for verb in ("get", "patch", "update")]
        for group, resource, verb in allowed:
            with self.subTest(resource=resource, verb=verb):
                self.assertTrue(self.can(verb, group, resource, APP))

    def test_deployment_rule_grants_list(self):
        rules = [r for r in self.rules if r["resources"] == ["deployments"]]
        self.assertEqual(len(rules), 1)
        self.assertIn("list", rules[0]["verbs"])
        self.assertEqual(rules[0]["resourceNames"], [APP])

    def test_unprovable_scope_is_recorded(self):
        scope = _json(TARGET_PATH)["scope"]
        self.assertIs(scope["in_place_provable"], False)
        self.assertIn("dedicated namespace constant-learning-production", scope["prerequisite"])
        self.assertIn("Secret", scope["reason"])
        for rule in self.rules:
            self.assertTrue(rule.get("resourceNames"), rule)
            self.assertNotIn("secrets", rule["resources"])
            for verb in ("create", "deletecollection", "*"):
                self.assertNotIn(verb, rule["verbs"])


if __name__ == "__main__":
    unittest.main()
