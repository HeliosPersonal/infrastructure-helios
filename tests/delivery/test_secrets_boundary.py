"""The GitHub App may push branches and start workflows. Neither may reach a secret or the cluster node."""
import glob
import os
import re
import shutil
import subprocess
import tempfile
import unittest

import yaml

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WORKFLOWS = sorted(glob.glob(os.path.join(REPO_ROOT, ".github", "workflows", "*.yml")))
HOOK = os.path.join(REPO_ROOT, "scripts", "runner", "job-started.sh")
REQUIRE_ENV = os.path.join(REPO_ROOT, "scripts", "require-terraform-env.sh")
SECRET = re.compile(r"\$\{\{[^}]*\bsecrets\b(?!\.GITHUB_TOKEN\b)")
ON_MAIN = "github.ref == 'refs/heads/main'"
# Olympus pins the OIDC claims of the deploy workflow, `environment` included, so its jobs cannot
# name an environment without a change of that pin. Its secret must not be a repository secret.
NO_ENVIRONMENT = {("olympus-deploy.yml", "guard"), ("olympus-deploy.yml", "deploy")}


def workflows():
    for path in WORKFLOWS:
        with open(path) as fh:
            workflow = yaml.safe_load(fh)
        # YAML 1.1 reads the key `on` as true.
        yield os.path.basename(path), workflow, workflow[True]


def privileged(job):
    return job.get("runs-on") != "ubuntu-latest" or bool(SECRET.search(yaml.safe_dump(job, width=10000)))


class Workflows(unittest.TestCase):

    def jobs(self):
        for file, workflow, on in workflows():
            for name, job in workflow["jobs"].items():
                yield file, name, workflow, on, job

    def test_no_secret_is_wired_for_a_whole_workflow(self):
        for file, workflow, _ in workflows():
            with self.subTest(file=file):
                self.assertNotRegex(yaml.safe_dump(workflow.get("env", {}), width=10000), SECRET)

    def test_privileged_jobs_are_not_started_by_a_pull_request(self):
        for file, name, _, on, job in self.jobs():
            if privileged(job):
                with self.subTest(file=file, job=name):
                    self.assertEqual(set(on) - {"push", "workflow_dispatch"}, set())
                    if "push" in on:
                        self.assertEqual(on["push"]["branches"], ["main"])

    def test_privileged_jobs_run_only_on_main(self):
        for file, name, workflow, _, job in self.jobs():
            if not privileged(job):
                continue
            with self.subTest(file=file, job=name):
                # A job without its own condition is skipped together with the job it needs.
                if "if" not in job:
                    job = workflow["jobs"][job["needs"]]
                condition = job.get("if", "")
                if "github.event_name == 'workflow_dispatch' && github.event.inputs.action" not in condition:
                    self.assertIn(ON_MAIN, condition)
                else:
                    self.assertTrue(condition.startswith(ON_MAIN + " &&"), condition)

    def test_jobs_with_secrets_use_a_main_only_environment(self):
        for file, name, _, _, job in self.jobs():
            if not SECRET.search(yaml.safe_dump(job, width=10000)) or (file, name) in NO_ENVIRONMENT:
                continue
            with self.subTest(file=file, job=name):
                environment = job.get("environment")
                if isinstance(environment, dict):
                    environment = environment.get("name")
                self.assertEqual(environment, "production-destroy" if name == "destroy" else "production")

    def test_jobs_that_plan_refuse_a_missing_value(self):
        # An unset secret is an empty string, and Terraform would plan to remove what depends on it.
        for file, name, command in (("deploy.yml", "plan", "protect-terraform-plan.sh plan"),
                                    ("deploy.yml", "destroy", "terraform destroy"),
                                    ("identity.yml", "plan", "protect-terraform-plan.sh plan"),
                                    ("olympus-release.yml", "apply", "terraform plan")):
            with self.subTest(file=file, job=name):
                job = dict((f, w) for f, w, _ in workflows())[file]["jobs"][name]
                runs = "\n".join(step.get("run", "") for step in job["steps"])
                self.assertIn("require-terraform-env.sh", runs)
                self.assertLess(runs.index("require-terraform-env.sh"), runs.index(command))


def run(script, env):
    return subprocess.run(["bash", script], env=dict(env, PATH=os.environ["PATH"]),
                          capture_output=True, text=True)


class RequireEnv(unittest.TestCase):

    def test_passes_when_every_value_is_set(self):
        self.assertEqual(run(REQUIRE_ENV, {"ARM_CLIENT_ID": "a", "TF_VAR_pg_password": "b c"}).returncode, 0)

    def test_names_the_empty_value_and_prints_no_value(self):
        result = run(REQUIRE_ENV, {"ARM_CLIENT_ID": "hidden", "TF_VAR_pg_password": ""})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("TF_VAR_pg_password", result.stderr)
        self.assertNotIn("hidden", result.stdout + result.stderr)

    def test_refuses_when_nothing_is_wired(self):
        self.assertNotEqual(run(REQUIRE_ENV, {}).returncode, 0)


def job_env(repository="HeliosPersonal/infrastructure-helios", branch="main", event="push", workflow_branch=None):
    return {"GITHUB_REPOSITORY": repository, "GITHUB_REF": "refs/heads/" + branch, "GITHUB_EVENT_NAME": event,
            "GITHUB_WORKFLOW_REF": "%s/.github/workflows/deploy.yml@refs/heads/%s"
            % (repository, workflow_branch or branch)}


class RunnerHook(unittest.TestCase):

    def allowed(self, env):
        return run(HOOK, env).returncode == 0

    def test_allows_main_and_the_overflow_staging_branch(self):
        for env in (job_env(), job_env(event="workflow_dispatch"),
                    job_env("HeliosPersonal/constant-learning"),
                    job_env("HeliosPersonal/overflow"),
                    job_env("HeliosPersonal/overflow", "development")):
            with self.subTest(env=env):
                self.assertTrue(self.allowed(env))

    def test_refuses_everything_else(self):
        pull = dict(job_env(event="pull_request"), GITHUB_REF="refs/pull/1/merge")
        for env in (job_env(branch="olympus/x", event="workflow_dispatch"),
                    job_env(branch="development"),
                    job_env("HeliosPersonal/constant-learning", "development"),
                    job_env("HeliosPersonal/olympus"),
                    job_env("someone/infrastructure-helios"),
                    job_env(workflow_branch="olympus/x"),
                    job_env(event="pull_request"),
                    job_env(event="pull_request_target"),
                    pull,
                    dict(job_env(), GITHUB_REF="refs/tags/main"),
                    {}):
            with self.subTest(env=env):
                self.assertFalse(self.allowed(env))

    def test_a_refused_job_runs_no_further_step(self):
        # The runner runs `if: always()` steps after a failed hook, so the hook ends the job process.
        with tempfile.TemporaryDirectory() as directory:
            worker = os.path.join(directory, "Runner.Worker")
            os.symlink(shutil.which("bash"), worker)
            for env, survives in ((job_env(branch="olympus/x"), False), (job_env(), True)):
                with self.subTest(survives=survives):
                    result = subprocess.run([worker, "-c", 'bash "$0"; echo next-step', HOOK],
                                            env=dict(env, PATH=os.environ["PATH"]), capture_output=True, text=True)
                    self.assertEqual("next-step" in result.stdout, survives, result.stderr)


class Certificates(unittest.TestCase):

    def test_an_empty_certificate_stops_the_job(self):
        # An unset secret decodes to an empty file, which Terraform would put into the TLS secrets.
        for file, name in (("deploy.yml", "plan"), ("deploy.yml", "destroy"), ("olympus-release.yml", "apply")):
            with self.subTest(file=file, job=name):
                job = dict((f, w) for f, w, _ in workflows())[file]["jobs"][name]
                step = [s for s in job["steps"] if s.get("name") == "Restore Cloudflare Origin Certificates"][0]
                self.assertRegex(step["run"], r"test -s \S*origin\.crt")
                self.assertRegex(step["run"], r"test -s \S*origin\.key")


if __name__ == "__main__":
    unittest.main()
