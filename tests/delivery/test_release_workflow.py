"""Shape of the protected deploy workflow (constant-learning-poc T6, AC-06)."""
import os
import re
import unittest

import yaml

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WORKFLOW_PATH = os.path.join(REPO_ROOT, ".github", "workflows", "olympus-deploy.yml")
INPUTS = ("target", "image_digest", "source_sha", "approval_id")
GROUP = "olympus-deploy-constant-learning-production"


class ReleaseWorkflowTests(unittest.TestCase):

    def setUp(self):
        self.assertTrue(os.path.isfile(WORKFLOW_PATH),
                        "not implemented: .github/workflows/olympus-deploy.yml is missing")
        with open(WORKFLOW_PATH) as fh:
            self.text = fh.read()
        self.workflow = yaml.safe_load(self.text)
        self.jobs = self.workflow["jobs"]

    def steps(self, job):
        return self.jobs[job]["steps"]

    def guard_steps(self, job):
        """(subcommand, step) for every guard.py call of a job, in order."""
        return [(command, step) for step in self.steps(job)
                for command in re.findall(r"guard\.py\s+([a-z]+)", step.get("run", ""))]

    def env_of(self, job, step):
        env = {}
        for scope in (self.workflow, self.jobs[job], step):
            env.update(scope.get("env") or {})
        return env

    def test_only_workflow_dispatch_with_four_inputs(self):
        on = self.workflow[True]  # YAML 1.1 reads the key `on` as true
        self.assertEqual(list(on), ["workflow_dispatch"])
        inputs = on["workflow_dispatch"]["inputs"]
        self.assertEqual(sorted(inputs), sorted(INPUTS))
        for name in INPUTS:
            self.assertEqual((inputs[name]["required"], inputs[name]["type"]), (True, "string"), name)

    def test_run_name_contains_approval_id(self):
        self.assertEqual(self.workflow["name"], "Olympus deploy")
        self.assertEqual(self.workflow["run-name"], "olympus-deploy ${{ inputs.target }} ${{ inputs.approval_id }}")

    def test_permissions_exact(self):
        self.assertEqual(self.workflow["permissions"], {"contents": "read", "id-token": "write"})
        for name, job in self.jobs.items():
            self.assertNotIn("permissions", job, name)

    def test_concurrency_group_is_serial(self):
        self.assertEqual(self.workflow["concurrency"], {"group": GROUP, "cancel-in-progress": False})

    def test_live_and_claim_are_in_the_concurrency_group(self):
        self.assertEqual(self.workflow["concurrency"]["group"], GROUP)
        for name, job in self.jobs.items():
            self.assertNotIn("concurrency", job, name)
        commands = [command for command, _ in self.guard_steps("guard")]
        self.assertIn("live", commands)
        self.assertLess(commands.index("live"), commands.index("claim"))

    def test_deploy_needs_guard(self):
        self.assertEqual(sorted(self.jobs), ["deploy", "guard"])
        self.assertIn(self.jobs["deploy"]["needs"], ("guard", ["guard"]))
        self.assertNotIn("if", self.jobs["deploy"])
        for name, minutes in (("guard", 10), ("deploy", 25)):
            self.assertEqual((self.jobs[name]["runs-on"], self.jobs[name]["timeout-minutes"]),
                             ("self-hosted", minutes), name)
        claim = dict(self.guard_steps("guard"))["claim"]
        self.assertEqual(self.jobs["guard"]["outputs"],
                         {name: "${{ steps.%s.outputs.%s }}" % (claim.get("id"), name)
                          for name in ("operation_key", "live_digest")})

    def test_step_order(self):
        self.assertEqual([c for c, _ in self.guard_steps("guard")], ["validate", "render", "live", "claim"])
        self.assertEqual([c for c, _ in self.guard_steps("deploy")],
                         ["claim", "apply", "rollout", "health", "report"])
        self.assertIn("guard.py claim", self.steps("guard")[-1].get("run", ""))
        for job in ("guard", "deploy"):
            steps = self.steps(job)
            checkouts = [i for i, s in enumerate(steps) if s.get("uses", "").startswith("actions/checkout@")]
            self.assertEqual(len(checkouts), 2, job)
            own, source = (steps[i]["with"] for i in checkouts)
            self.assertEqual(own["ref"], "${{ github.sha }}")
            self.assertNotIn("repository", own)
            self.assertEqual(
                {key: source[key] for key in ("repository", "ref", "path", "persist-credentials")},
                {"repository": "HeliosPersonal/constant-learning", "ref": "${{ inputs.source_sha }}",
                 "path": "source", "persist-credentials": False}, job)
            first = steps.index(self.guard_steps(job)[0][1])
            self.assertLess(checkouts[0], first, job)
        validate, render = (dict(self.guard_steps("guard"))[c] for c in ("validate", "render"))
        source_checkout = [s for s in self.steps("guard") if s.get("with", {}).get("path") == "source"][0]
        order = self.steps("guard").index
        self.assertTrue(order(validate) < order(source_checkout) < order(render))

    def test_apply_gets_the_claimed_live_digest(self):
        apply_step = dict(self.guard_steps("deploy"))["apply"]
        self.assertEqual(self.env_of("deploy", apply_step).get("CLAIMED_LIVE_DIGEST"),
                         "${{ needs.guard.outputs.live_digest }}")

    def test_report_step_always_runs(self):
        report = dict(self.guard_steps("deploy"))["report"]
        self.assertIn(report.get("if"), ("always()", "${{ always() }}"))

    def test_only_cl_release_kubeconfig_secret(self):
        self.assertEqual(set(re.findall(r"secrets\.([A-Za-z0-9_]+)", self.text)), {"CL_RELEASE_KUBECONFIG"})
        self.assertNotRegex(self.text, r"secrets\s*\[|secrets:\s*inherit")
        for job, needed in (("guard", ("live", "claim")), ("deploy", ("claim", "apply", "rollout", "report"))):
            steps = dict(self.guard_steps(job))
            for command in needed:
                with self.subTest(job=job, command=command):
                    self.assertEqual(self.env_of(job, steps[command]).get("CL_RELEASE_KUBECONFIG"),
                                     "${{ secrets.CL_RELEASE_KUBECONFIG }}")

    def test_inputs_not_interpolated_in_run(self):
        for job in ("guard", "deploy"):
            for step in self.steps(job):
                self.assertNotRegex(step.get("run", ""), r"\$\{\{[^}]*(inputs|needs|github\.event)")
            for command, step in self.guard_steps(job):
                with self.subTest(job=job, command=command):
                    env = self.env_of(job, step)
                    for name in INPUTS:
                        self.assertEqual(env.get("INPUT_" + name.upper()), "${{ inputs.%s }}" % name)
                    self.assertEqual(env.get("CL_SOURCE_DIR"), "${{ github.workspace }}/source")
                    if job == "deploy":
                        self.assertEqual(env.get("OPERATION_KEY"), "${{ needs.guard.outputs.operation_key }}")
                    else:
                        self.assertNotIn("OPERATION_KEY", env)

    def test_no_build_steps(self):
        for job in self.jobs:
            self.assertNotIn("uses", self.jobs[job], job)
            for step in self.steps(job):
                if "uses" in step:
                    self.assertRegex(step["uses"], r"^actions/checkout@")
                self.assertNotRegex(step.get("run", "").lower(),
                                    r"\b(docker|buildx|dotnet|terraform|helm)\b|build-push-action")


if __name__ == "__main__":
    unittest.main()
