"""The target file names the live Constant Learning objects and keeps their bindings (T6, AC-06)."""
import json
import os
import subprocess
import unittest

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
TARGET_PATH = os.path.join(REPO_ROOT, "deploy", "targets", "constant-learning-production.yaml")
FIXTURE = os.path.join(HERE, "fixtures", "constant-learning-k8s")

EXPECTED = {
    "schema": "olympus.release-target/v1", "target": "constant-learning-production", "cluster_context": "helios",
    "namespace": "apps-production", "deployment": "constant-learning", "container": "constant-learning",
    "service": "constant-learning", "ingress": "constant-learning", "port": 8888,
    "image_repository": "ghcr.io/heliospersonal/constant-learning",
    "public_host": "constant-learning.devoverflow.org", "health_path": "/api/telegram/health",
    "source_repository": "HeliosPersonal/constant-learning", "overlay": "k8s/overlays/production",
    "env_secret": "constant-learning-infisical", "tls_secret": "cloudflare-origin",
    "strategy": "Recreate", "rollout_timeout": "8m", "health_attempts": 12, "health_interval_seconds": 5,
    "mutable_objects": ["Deployment", "Service", "Ingress"],
    "annotations": {"commit": "constant-learning.github.io/commit", "approval": "olympus.dev/approval-id",
                    "operation": "olympus.dev/operation-key"},
    "release_identity": {"service_account": "constant-learning-release", "role": "constant-learning-release"},
    "scope": {"in_place_provable": False,
              "prerequisite": "dedicated namespace constant-learning-production or admission control (ARCH-13)",
              "reason": "patch on a Deployment can mount any Secret of the namespace"},
    "olympus": {"base_url": "https://olympus-hooks.devoverflow.org", "audience": "olympus",
                "claim_path": "/api/v1/machine/release/claim", "report_path": "/api/v1/machine/release/report"},
}


def _manifest(*parts):
    with open(os.path.join(FIXTURE, *parts), encoding="utf-8-sig") as fh:
        return yaml.safe_load(fh)


class ReleaseTargetTests(unittest.TestCase):

    def test_target_matches_fixture_manifests(self):
        self.assertTrue(os.path.isfile(TARGET_PATH),
                        "not implemented: deploy/targets/constant-learning-production.yaml is missing")
        with open(TARGET_PATH) as fh:
            target = json.load(fh)
        self.assertEqual(target, EXPECTED)

        deployment = _manifest("base", "deployment.yaml")
        service = _manifest("base", "service.yaml")
        ingress = _manifest("overlays", "production", "ingress.yaml")
        overlay = _manifest("overlays", "production", "kustomization.yaml")
        container = deployment["spec"]["template"]["spec"]["containers"][0]

        self.assertEqual(overlay["namespace"], target["namespace"])
        self.assertEqual(deployment["metadata"]["name"], target["deployment"])
        self.assertEqual(container["name"], target["container"])
        self.assertEqual(deployment["spec"]["strategy"]["type"], target["strategy"])
        self.assertEqual(container["ports"], [{"containerPort": target["port"]}])
        self.assertEqual(container["envFrom"], [{"secretRef": {"name": target["env_secret"]}}])
        self.assertEqual(container["readinessProbe"]["httpGet"]["path"], target["health_path"])
        self.assertEqual(service["metadata"]["name"], target["service"])
        self.assertEqual(service["spec"]["ports"][0]["port"], target["port"])
        self.assertEqual(ingress["metadata"]["name"], target["ingress"])
        self.assertEqual(ingress["spec"]["tls"][0]["secretName"], target["tls_secret"])

    def test_fixture_matches_constant_learning_checkout(self):
        checkout = os.environ.get("CONSTANT_LEARNING_CHECKOUT") or os.path.join(
            os.path.dirname(REPO_ROOT), "constant-learning")

        def git(*args):
            proc = subprocess.run(["git", "-C", checkout] + list(args), stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, timeout=30)
            if proc.returncode != 0:
                self.fail("git %s failed in %s: %s" % (args[0], checkout, proc.stderr.decode("utf-8", "replace")))
            return proc.stdout

        upstream = git("ls-tree", "-r", "--name-only", "origin/main", "k8s").decode().split()
        local = []
        for root, _, files in os.walk(FIXTURE):
            local += ["k8s/" + os.path.relpath(os.path.join(root, f), FIXTURE) for f in files]
        self.assertEqual(sorted(local), sorted(upstream))
        for path in upstream:
            with self.subTest(path=path):
                with open(os.path.join(FIXTURE, path[len("k8s/"):]), "rb") as fh:
                    self.assertEqual(fh.read(), git("show", "origin/main:" + path))


if __name__ == "__main__":
    unittest.main()
