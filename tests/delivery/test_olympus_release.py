"""Automatic Olympus release: only image digests may change without an approval."""
import json
import os
import re
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO_ROOT, "deploy", "olympus"))
import release  # noqa: E402

WORKFLOW = os.path.join(REPO_ROOT, ".github", "workflows", "olympus-release.yml")


def ref(name, fill):
    return f"ghcr.io/heliospersonal/{name}@sha256:{fill * 64}"


def manifest(fill):
    names = ("olympus-api", "olympus-orchestrator", "olympus-telegram", "olympus-backup",
             "olympus-agent", "olympus-agent-dotnet")
    return {"images": [{"name": name, "reference": ref(name, fill)} for name in names]}


def change(address, actions, before=None, after=None):
    return {"address": address, "change": {"actions": actions,
                                           "before": {"manifest": before}, "after": {"manifest": after}}}


def deployment(image, replicas=1):
    return {"spec": {"replicas": replicas, "containers": [{"image": image}]}}


API = 'kubernetes_manifest.olympus["40-api.json.tftpl"]'
OLD, NEW = ref("olympus-api", "a"), ref("olympus-api", "b")


class Bump(unittest.TestCase):

    def test_replaces_only_released_images(self):
        proxy = "docker.io/ubuntu/squid@sha256:" + "c" * 64
        text = json.dumps({"olympus_api_image": OLD, "olympus_agent_image": ref("olympus-agent-dotnet", "a"),
                           "olympus_proxy_image": proxy, "olympus_enabled": True}, indent=2)
        updated, targets = release.bump(text, manifest("b"))
        self.assertEqual(targets, {"olympus-api": NEW, "olympus-agent-dotnet": ref("olympus-agent-dotnet", "b")})
        self.assertEqual(json.loads(updated)["olympus_proxy_image"], proxy)
        self.assertEqual(json.loads(updated)["olympus_api_image"], NEW)

    def test_same_release_changes_nothing(self):
        text = json.dumps({"olympus_api_image": OLD})
        self.assertEqual(release.bump(text, manifest("a")), (text, {"olympus-api": OLD}))

    def test_refuses_a_foreign_registry(self):
        bad = {"images": [{"name": "olympus-api", "reference": "docker.io/x/olympus-api@sha256:" + "b" * 64}]}
        with self.assertRaises(release.Refused):
            release.bump(json.dumps({"olympus_api_image": OLD}), bad)


class Guard(unittest.TestCase):

    def run_guard(self, *changes):
        return release.guard({"resource_changes": list(changes)}, {"olympus-api": NEW})

    def test_allows_an_image_replacement_and_the_runner_files(self):
        self.assertEqual(self.run_guard(
            change(API, ["update"], deployment(OLD), deployment(NEW)),
            change("local_file.ollama_values[0]", ["create"]),
            change("helm_release.postgres", ["no-op"])), [API])

    def test_allows_a_state_that_is_ahead_of_the_tfvars(self):
        partly_applied = deployment(ref("olympus-api", "e"))
        self.assertEqual(self.run_guard(change(API, ["update"], partly_applied, deployment(NEW))), [API])

    def test_refuses_any_other_change(self):
        for bad in (
                change(API, ["update"], deployment(OLD), deployment(NEW, replicas=0)),
                change(API, ["update"], deployment(OLD), deployment(ref("olympus-api", "d"))),
                change(API, ["update"], deployment(ref("olympus-telegram", "a")), deployment(NEW)),
                {"address": API, "previous_address": "x", "change": {"actions": ["no-op"]}},
                {"address": API, "change": {"actions": ["update"],
                                            "before": {"manifest": deployment(OLD), "wait": None},
                                            "after": {"manifest": deployment(NEW), "wait": [{}]}}},
                change(API, ["delete", "create"], deployment(OLD), deployment(NEW)),
                change(API, ["delete"], deployment(OLD), None),
                change('kubernetes_manifest.other["x"]', ["update"], deployment(OLD), deployment(NEW)),
                change("helm_release.postgres", ["update"]),
                change("local_file.other", ["create"])):
            with self.subTest(bad=bad), self.assertRaises(release.Refused):
                self.run_guard(bad)


class Workflow(unittest.TestCase):

    def setUp(self):
        with open(WORKFLOW) as fh:
            self.text = fh.read()

    def test_has_no_approval_and_guards_before_apply(self):
        # `production` holds the secrets and is limited to main. It has no reviewers.
        self.assertEqual(re.findall(r"(?m)^ *environment:.*$", self.text), ["    environment: production"])
        self.assertIn("\n    environment: production\n", self.text.split("\n  apply:\n", 1)[1])
        self.assertNotIn("pull_request", self.text)
        self.assertLess(self.text.index("release.py guard"), self.text.index("terraform apply"))

    def test_is_started_from_outside_and_needs_no_cache(self):
        self.assertNotIn("schedule:", self.text)
        self.assertNotIn("actions/cache", self.text)

    def test_checks_migrations(self):
        self.assertIn("-- migrations", self.text)


class ReleaseEnvTests(unittest.TestCase):
    def test_records_the_release_with_the_deploy_key(self):
        with open(WORKFLOW) as workflow:
            apply = workflow.read().split("\n  apply:\n", 1)[1]
        self.assertIn("ssh-key: ${{ secrets.OLYMPUS_RELEASE_DEPLOY_KEY }}", apply)

    def test_release_commit_starts_no_workflow(self):
        # A deploy key push, unlike a job token push, would start a full infrastructure apply.
        with open(WORKFLOW) as workflow:
            self.assertIn('git commit -m "chore: release olympus ${REVISION:0:8} [skip ci]"', workflow.read())

    def test_release_plans_with_every_variable_deploy_sets(self):
        # A variable missing here plans its resources for deletion, and the guard refuses the release.
        def names(path):
            with open(path) as fh:
                return set(re.findall(r"^ +(TF_VAR_\w+): \$\{\{ secrets\.", fh.read(), re.M))

        deploy = os.path.join(os.path.dirname(WORKFLOW), "deploy.yml")
        self.assertEqual(names(deploy) - names(WORKFLOW), set())

if __name__ == "__main__":
    unittest.main()
