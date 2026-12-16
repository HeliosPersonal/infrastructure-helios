import json
import os
import re
import unittest

import delivery_render

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DESCRIPTOR_PATH = os.path.join(REPO_ROOT, "terraform", "delivery", "constant-learning-production.json")
FIXTURE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "descriptor_missing_namespace.json")

EXPECTED = {
    "schema": "helios.delivery-target/v1",
    "fixtureOnly": True,
    "project": {"slug": "constant-learning", "repository": "HeliosPersonal/constant-learning"},
    "environment": {
        "id": "production",
        "githubEnvironment": "production",
        "workflowPath": ".github/workflows/ci-cd.yml",
        "ref": "refs/heads/main",
    },
    "cluster": "helios",
    "namespace": "apps-production",
    "workload": {
        "deployment": "constant-learning",
        "service": "constant-learning",
        "ingress": "constant-learning",
        "container": "constant-learning",
        "port": 8888,
        "host": "constant-learning.devoverflow.org",
    },
    "secrets": {"owned": ["constant-learning-infisical"], "sharedReadOnly": ["cloudflare-origin"]},
    "scope": {
        "inPlaceProvable": False,
        "reason": (
            "deploy.py lists pods by label and a Role cannot limit pod list to one app in a shared namespace. "
            "Live on 2026-12-16 apps-production has no namespace-scoped identity at all and the deploy runs "
            "as the k3s default cluster administrator"
        ),
    },
    "infisical": {"site": "https://eu.infisical.com", "environment": "production", "path": "/app"},
    "identity": {"kind": "ServiceAccount", "name": "constant-learning-deployer", "namespace": "apps-production"},
    "approval": {"required": True, "freshSeconds": 1800, "bindTo": ["target", "imageDigest", "sourceSha"]},
    "fallback": {"namespace": "constant-learning-production", "trigger": "namespace-scope-unprovable"},
    "neighbors": {
        "deployments": [
            "profile-svc", "stats-svc", "chat-svc", "estimation-svc", "notification-svc", "overflow-webapp", "searxng",
        ],
        "secrets": ["infisical-creds", "infisical-credentials", "ibkr-basic-auth", "ghcr-pull-secret", "searxng-secret"],
        "configmaps": ["overflow-infra-config", "app-config", "searxng-settings", "wisewizard-config"],
        "namespaces": ["apps-staging", "infra-production", "ingress", "monitoring"],
    },
}

SECRET_PATTERN = re.compile(r"(password|token|secret_value|BEGIN [A-Z ]*KEY)", re.IGNORECASE)
ALLOWED_NAMES = ("constant-learning-infisical", "cloudflare-origin")


def _strings(node):
    """Yield every object key and every string value in a decoded JSON tree."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield key
            for item in _strings(value):
                yield item
    elif isinstance(node, list):
        for value in node:
            for item in _strings(value):
                yield item
    elif isinstance(node, str):
        yield node


class DescriptorTests(unittest.TestCase):

    def test_descriptor_matches_contract_values(self):
        descriptor = delivery_render.load_descriptor(DESCRIPTOR_PATH)
        self.assertEqual(descriptor, EXPECTED)

    def test_missing_namespace_is_rejected(self):
        with open(FIXTURE_PATH) as fh:
            fixture = json.load(fh)
        # The fixture must be exactly the Contract descriptor without the namespace key.
        self.assertEqual(fixture, {k: v for k, v in EXPECTED.items() if k != "namespace"})
        with self.assertRaises(ValueError):
            delivery_render.load_descriptor(FIXTURE_PATH)

    def test_descriptor_is_secret_free(self):
        with open(DESCRIPTOR_PATH) as fh:
            descriptor = json.load(fh)
        for text in _strings(descriptor):
            residue = text
            for allowed in ALLOWED_NAMES:
                residue = residue.replace(allowed, "")
            match = SECRET_PATTERN.search(residue)
            self.assertIsNone(match, "secret-like text %r in %r" % (match and match.group(0), text))


if __name__ == "__main__":
    unittest.main()
