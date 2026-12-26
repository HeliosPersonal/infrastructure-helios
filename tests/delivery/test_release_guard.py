"""The guard claims the approval, deploys the approved digest and reports (constant-learning-poc T6, AC-06).

Offline: Olympus, the token endpoint, the health endpoint, the cluster, sleep and clock are fakes.
`kubectl kustomize` and `kubectl annotate --local` run locally with KUBECONFIG=/dev/null.
The fake kubectl receives the arguments that follow the `kubectl` binary name.
"""
import base64
import contextlib
import datetime
import importlib.util
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
GUARD_PATH = os.path.join(REPO_ROOT, "deploy", "olympus", "guard.py")
TARGET_PATH = os.path.join(REPO_ROOT, "deploy", "targets", "constant-learning-production.yaml")
FIXTURE = os.path.join(HERE, "fixtures", "constant-learning-k8s")
with open(os.path.join(HERE, "fixtures", "claim-responses.json")) as _fh:
    RESPONSES = json.load(_fh)

CLAIMED = RESPONSES["claimed"]
DIGEST = CLAIMED["image_digest"]
OLD_DIGEST = "sha256:" + "b" * 64
SHA = CLAIMED["source_sha"]
KEY = CLAIMED["operation_key"]
APPROVAL = "0f8b6c2e-1d34-4a5b-9c7e-2b1a0d9e8f71"
REPOSITORY = "ghcr.io/heliospersonal/constant-learning"
KUBECONFIG = "apiVersion: v1\nkind: Config\n# fake-kubeconfig-marker\n"
BASE = "https://olympus-hooks.devoverflow.org"
CLAIM_URL = BASE + "/api/v1/machine/release/claim"
REPORT_URL = BASE + "/api/v1/machine/release/report"
TOKEN_URL = "https://token.invalid/request?api-version=2"
HEALTH_URL = "https://constant-learning.devoverflow.org/api/telegram/health"
NOW = datetime.datetime(2026, 12, 26, 10, 30, 0, tzinfo=datetime.timezone.utc)


def load_guard():
    if not os.path.isfile(GUARD_PATH):
        raise AssertionError("not implemented: deploy/olympus/guard.py is missing")
    spec = importlib.util.spec_from_file_location("olympus_guard", GUARD_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def deployment(image, generation=7, observed=7):
    return {"apiVersion": "apps/v1", "kind": "Deployment",
            "metadata": {"name": "constant-learning", "namespace": "apps-production", "generation": generation},
            "spec": {"template": {"spec": {"containers": [{"name": "constant-learning", "image": image}]}}},
            "status": {"observedGeneration": observed}}


class Cluster:
    """Fake cluster kubectl. Local subcommands are passed to the real binary."""

    def __init__(self):
        self.deployment = deployment(REPOSITORY + "@" + OLD_DIGEST)
        self.after_apply = deployment(REPOSITORY + "@" + DIGEST, 8, 8)
        self.fail = set()
        self.calls = []
        self.kubeconfigs = []

    def __call__(self, args, env):
        args = list(args[1:] if args and args[0] == "kubectl" else args)
        if args[0] == "kustomize" or (args[0] == "annotate" and "--local" in args):
            self.calls.append(args)
            proc = subprocess.run(["kubectl"] + args, env=dict(os.environ, KUBECONFIG="/dev/null"),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
            return proc.returncode, proc.stdout.decode("utf-8")
        self.calls.append(args)
        if len(args) < 5 or args[0] != "--kubeconfig" or args[2:4] != ["-n", "apps-production"]:
            raise AssertionError("cluster call without explicit kubeconfig and namespace: %r" % args)
        with open(args[1]) as fh:
            self.kubeconfigs.append((args[1], stat.S_IMODE(os.stat(args[1]).st_mode), fh.read()))
        verb = args[4]
        if verb in self.fail:
            return 1, ""
        if verb == "get":
            return 0, json.dumps(self.deployment)
        if verb == "apply":
            self.deployment = self.after_apply
        return 0, ""

    def cluster_calls(self):
        return [c for c in self.calls if c[0] not in ("kustomize", "annotate")]


class Http:
    """Fake token endpoint, Olympus and public health endpoint.

    `claim`, `report` and `health` are answer queues; the last answer repeats. An answer is
    (status, body) where body is a dict or bytes, or an exception to raise.
    """

    def __init__(self):
        self.claim = [(200, CLAIMED)]
        self.report = [(200, {"status": "confirmed"})]
        self.health = [(200, {"status": "healthy"})]
        self.requests = []

    def __call__(self, method, url, headers, body):
        headers = {k.lower(): v for k, v in headers.items()}
        self.requests.append((method, url, headers, body))
        if url.startswith("https://token.invalid/"):
            return 200, json.dumps({"value": "fake-oidc-token"}).encode()
        queue = {CLAIM_URL: self.claim, REPORT_URL: self.report, HEALTH_URL: self.health}[url]
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(answer, BaseException):
            raise answer
        status, payload = answer
        return status, payload if isinstance(payload, bytes) else json.dumps(payload).encode()

    def sent(self, url):
        return [r for r in self.requests if r[1] == url]

    def body(self, url):
        return json.loads(self.sent(url)[-1][3].decode())


def refusal(code):
    return (RESPONSES["errors"][code], {"error": {"code": code}})


class GuardCase(unittest.TestCase):

    def setUp(self):
        self.guard = load_guard()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = temp.name
        source = os.path.join(self.temp, "source")
        shutil.copytree(FIXTURE, os.path.join(source, "k8s"))
        self.output = os.path.join(self.temp, "output")
        self.summary = os.path.join(self.temp, "summary")
        self.env = {
            "PATH": os.environ.get("PATH", ""),
            "INPUT_TARGET": "constant-learning-production", "INPUT_IMAGE_DIGEST": DIGEST,
            "INPUT_SOURCE_SHA": SHA, "INPUT_APPROVAL_ID": APPROVAL,
            "CL_RELEASE_KUBECONFIG": base64.b64encode(KUBECONFIG.encode()).decode(),
            "CL_SOURCE_DIR": source, "RUNNER_TEMP": self.temp,
            "CLAIMED_LIVE_DIGEST": OLD_DIGEST,
            "GITHUB_RUN_ID": "1234567", "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_OUTPUT": self.output, "GITHUB_STEP_SUMMARY": self.summary,
            "ACTIONS_ID_TOKEN_REQUEST_URL": TOKEN_URL, "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "fake-request-token",
        }
        self.cluster = Cluster()
        self.http = Http()
        self.sleeps = []
        self.printed = ""

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        if len(self.sleeps) > 100:
            raise AssertionError("unbounded waiting")

    def run_guard(self, command, **env):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = self.guard.run([command], dict(self.env, **env), kubectl=self.cluster, http=self.http,
                                  sleep=self.sleep, clock=lambda: NOW)
        self.printed = out.getvalue()
        return code

    def assert_ok(self, command, **env):
        code = self.run_guard(command, **env)
        self.assertEqual(code, 0, "%s: %s" % (command, self.printed))

    def assert_denied(self, reason, command="claim", **env):
        code = self.run_guard(command, **env)
        self.assertEqual(code, 1, self.printed)
        self.assertIn("GUARD DENY reason=%s" % reason, self.printed.splitlines())

    def read(self, path):
        if not os.path.exists(path):
            return ""
        with open(path) as fh:
            return fh.read()

    def state(self):
        return json.loads(self.read(os.path.join(self.temp, "olympus-deploy-state.json")))

    def deploy_until_report(self, expected_health=0):
        self.env["OPERATION_KEY"] = KEY
        for command in ("claim", "apply", "rollout"):
            self.assert_ok(command)
        self.assertEqual(self.run_guard("health"), expected_health, self.printed)


class ClaimTests(GuardCase):

    def test_claimed_response_is_accepted(self):
        self.assert_ok("claim")
        self.assertIn("operation_key=%s\n" % KEY, self.read(self.output))
        token = [r for r in self.http.requests if r[1].startswith("https://token.invalid/")]
        self.assertEqual([(r[0], r[1]) for r in token], [("GET", TOKEN_URL + "&audience=olympus")])
        self.assertEqual(token[0][2]["authorization"], "Bearer fake-request-token")
        method, _, headers, _ = self.http.sent(CLAIM_URL)[0]
        self.assertEqual(method, "POST")
        self.assertEqual(headers["authorization"], "Bearer fake-oidc-token")
        self.assertEqual(headers["user-agent"], "olympus-deploy/1.0")
        self.assertEqual(self.http.body(CLAIM_URL), {
            "schema_version": 1, "approval_id": APPROVAL, "target": "constant-learning-production",
            "image_digest": DIGEST, "source_sha": SHA, "live_digest": OLD_DIGEST,
            "workflow_run_id": "1234567", "workflow_run_attempt": 1})
        for secret in ("fake-oidc-token", "fake-request-token", "fake-kubeconfig-marker"):
            self.assertNotIn(secret, self.printed)
        path, mode, content = self.cluster.kubeconfigs[0]
        self.assertEqual((mode, content), (0o600, KUBECONFIG))
        self.assertFalse(os.path.exists(path), "the kubeconfig file must be removed on exit")

    def test_missing_approval_is_denied(self):
        self.http.claim = [refusal("approval_not_found")]
        self.assert_denied("approval_not_found")
        self.assertNotIn("operation_key=", self.read(self.output))

    def test_revoked_expired_superseded_are_denied(self):
        for code in ("approval_revoked", "approval_expired", "candidate_superseded"):
            with self.subTest(code=code):
                self.http.claim = [refusal(code)]
                self.assert_denied(code)
                self.assertNotIn("operation_key=", self.read(self.output))

    def test_consumed_approval_is_denied(self):
        self.http.claim = [refusal("approval_consumed")]
        self.assert_denied("approval_consumed")

    def test_rerun_of_deploy_job_is_denied(self):
        self.http.claim = [refusal("approval_consumed")]
        self.assert_denied("approval_consumed", OPERATION_KEY=KEY, GITHUB_RUN_ATTEMPT="2")
        self.assertEqual(self.http.body(CLAIM_URL)["workflow_run_attempt"], 2)
        self.assertEqual(self.state()["reason"], "approval_consumed")
        self.assertNotIn("apply", [c[4] for c in self.cluster.cluster_calls()])

    def test_same_run_and_attempt_is_already_claimed_ok(self):
        self.http.claim = [(200, dict(CLAIMED, status="already_claimed"))]
        self.assert_ok("claim", OPERATION_KEY=KEY)
        self.assertIn("operation_key=%s\n" % KEY, self.read(self.output))
        with self.subTest("another operation key"):
            self.assert_denied("operation_mismatch", OPERATION_KEY="release-op-other")

    def test_stale_target_revision_is_denied(self):
        self.http.claim = [refusal("target_revision_stale")]
        self.assert_denied("target_revision_stale")

    def test_wrong_digest_is_digest_mismatch(self):
        self.http.claim = [refusal("digest_mismatch")]
        self.assert_denied("digest_mismatch", INPUT_IMAGE_DIGEST="sha256:" + "c" * 64)
        self.assertEqual(self.http.body(CLAIM_URL)["image_digest"], "sha256:" + "c" * 64)

    def test_wrong_source_is_source_mismatch(self):
        self.http.claim = [refusal("source_mismatch")]
        self.assert_denied("source_mismatch", INPUT_SOURCE_SHA="6" * 40)
        self.assertEqual(self.http.body(CLAIM_URL)["source_sha"], "6" * 40)

    def test_unknown_response_fails_closed(self):
        answers = {
            "unknown status": (200, dict(CLAIMED, status="pending")),
            "not json": (200, b"<html>"),
            "empty": (200, b""),
            "created": (201, CLAIMED),
            "redirect": (302, b""),
            "unauthenticated": (401, {"error": {"code": "unauthenticated"}}),
            "forbidden": (403, {"error": {"code": "forbidden"}}),
            "unknown code": (409, {"error": {"code": "something_new"}}),
            "refusal without body": (409, b""),
        }
        for label, answer in answers.items():
            with self.subTest(label):
                self.http.claim = [answer]
                self.assert_denied("unexpected_response")
                self.assertNotIn("operation_key=", self.read(self.output))

    def test_mismatched_claim_answer_is_denied(self):
        for field, value in (("namespace", "apps-staging"), ("deployment", "profile-svc"),
                             ("image", "ghcr.io/other/image"), ("image_digest", OLD_DIGEST),
                             ("source_sha", "6" * 40), ("target", "other-target")):
            with self.subTest(field=field):
                self.http.claim = [(200, dict(CLAIMED, **{field: value}))]
                self.assert_denied("unexpected_response")

    def test_network_error_is_olympus_unreachable(self):
        for label, answer in (("network", OSError("unreachable")), ("server error", (503, b""))):
            with self.subTest(label):
                self.http.requests, self.sleeps = [], []
                self.http.claim = [answer]
                self.assert_denied("olympus_unreachable")
                self.assertEqual(len(self.http.sent(CLAIM_URL)), 3)
                self.assertEqual(self.sleeps, [5, 5])

    def test_claim_and_report_retry_transport_errors(self):
        self.http.claim = [OSError("reset"), (502, b""), (200, CLAIMED)]
        self.assert_ok("claim")
        self.assertEqual((len(self.http.sent(CLAIM_URL)), self.sleeps), (3, [5, 5]))
        self.deploy_until_report()
        self.sleeps = []
        self.http.report = [OSError("reset"), (500, b""), (200, {"status": "confirmed"})]
        self.assert_ok("report")
        self.assertEqual((len(self.http.sent(REPORT_URL)), self.sleeps), (3, [5, 5]))

    def test_missing_kubeconfig_never_falls_back(self):
        for label, value in (("empty", ""), ("not base64", "!!! not base64 !!!")):
            for command in ("live", "claim", "apply", "rollout", "report"):
                with self.subTest(kubeconfig=label, command=command):
                    self.assert_denied("kubeconfig_missing", command, CL_RELEASE_KUBECONFIG=value,
                                       OPERATION_KEY=KEY, KUBECONFIG="/nonexistent/admin")
        del self.env["CL_RELEASE_KUBECONFIG"]
        self.assert_denied("kubeconfig_missing", "live")
        self.assertEqual(self.cluster.cluster_calls(), [])
        self.assertEqual(self.http.sent(CLAIM_URL) + self.http.sent(REPORT_URL), [])


class LiveAndInputTests(GuardCase):

    def test_live_digest_is_read_from_deployment_json(self):
        target = self.guard.load_target(TARGET_PATH)
        self.assertEqual(self.guard.live_digest(deployment(REPOSITORY + "@" + OLD_DIGEST), target), OLD_DIGEST)
        self.assert_ok("live")
        self.assertIn(OLD_DIGEST, self.printed)
        self.assertEqual(self.cluster.cluster_calls()[0][4:], ["get", "deployment", "constant-learning", "-o", "json"])
        self.assertEqual(self.http.requests, [], "live only reads")

    def test_live_identity_mismatch_is_denied(self):
        for label, change in (("namespace", lambda d: d["metadata"].update(namespace="apps-staging")),
                              ("name", lambda d: d["metadata"].update(name="profile-svc")),
                              ("container", lambda d: d["spec"]["template"]["spec"]["containers"][0].update(
                                  name="other"))):
            with self.subTest(label):
                self.cluster.deployment = deployment(REPOSITORY + "@" + OLD_DIGEST)
                change(self.cluster.deployment)
                self.assert_denied("live_identity_mismatch", "live")
                self.assert_denied("live_identity_mismatch", "claim")
        self.assertEqual(self.http.sent(CLAIM_URL), [])

    def test_live_without_digest_sends_null(self):
        self.cluster.deployment = deployment(REPOSITORY + ":latest")
        self.assert_ok("claim")
        body = self.http.body(CLAIM_URL)
        self.assertIn("live_digest", body)
        self.assertIsNone(body["live_digest"])

    def test_invalid_inputs_are_rejected(self):
        self.assert_ok("validate")
        bad = [("INPUT_TARGET", ""), ("INPUT_IMAGE_DIGEST", ""), ("INPUT_SOURCE_SHA", ""), ("INPUT_APPROVAL_ID", ""),
               ("INPUT_IMAGE_DIGEST", "latest"), ("INPUT_IMAGE_DIGEST", "sha256:" + "A" * 64),
               ("INPUT_IMAGE_DIGEST", DIGEST + "\n"), ("INPUT_SOURCE_SHA", "main"), ("INPUT_SOURCE_SHA", "5" * 39),
               ("INPUT_APPROVAL_ID", "1234"), ("INPUT_APPROVAL_ID", APPROVAL + "; id")]
        for name, value in bad:
            with self.subTest(name=name, value=value):
                self.assert_denied("invalid_input", "validate", **{name: value})
        self.assert_denied("target_unknown", "validate", INPUT_TARGET="constant-learning-staging")
        with self.assertRaises(self.guard.GuardError):
            self.guard.parse_inputs({})
        self.assertEqual(self.run_guard("bogus"), 2)
        self.assertEqual(self.http.requests, [])


class DeployTests(GuardCase):

    def test_apply_command_is_exact(self):
        self.assert_ok("apply", OPERATION_KEY=KEY)
        calls = self.cluster.cluster_calls()
        applies = [c for c in calls if "apply" in c]
        self.assertEqual(len(applies), 1, calls)
        call = applies[0]
        self.assertEqual(len(call), 7, call)
        self.assertEqual(call[:1] + call[2:6], ["--kubeconfig", "-n", "apps-production", "apply", "-f"])

    def test_kubectl_verbs_allowlist(self):
        self.deploy_until_report()
        self.assert_ok("report")
        for call in self.cluster.calls:
            with self.subTest(call=call):
                if call[0] == "kustomize":
                    self.assertEqual(len(call), 2)
                elif call[0] == "annotate":
                    self.assertIn("--local", call)
                else:
                    rest = call[4:]
                    self.assertTrue(
                        rest == ["get", "deployment", "constant-learning", "-o", "json"]
                        or (rest[:2] == ["apply", "-f"] and len(rest) == 3)
                        or rest == ["rollout", "status", "deployment/constant-learning", "--timeout=8m"], rest)
        with self.subTest("a failing get or apply"):
            for verb, command in (("get", "live"), ("apply", "apply")):
                self.cluster.fail = {verb}
                self.cluster.deployment = deployment(REPOSITORY + "@" + OLD_DIGEST)
                self.assert_denied("kubectl_failed", command)

    def applied(self):
        return [c for c in self.cluster.cluster_calls() if "apply" in c]

    def test_claim_outputs_the_claimed_live_digest(self):
        del self.env["CLAIMED_LIVE_DIGEST"]
        self.assert_ok("claim")
        self.assertEqual(self.http.body(CLAIM_URL)["live_digest"], OLD_DIGEST)
        self.assertIn("live_digest=%s" % OLD_DIGEST, self.read(self.output).splitlines())
        with self.subTest("no live digest"):
            os.remove(self.output)
            self.cluster.deployment = deployment(REPOSITORY + ":latest")
            self.assert_ok("claim")
            self.assertIn("live_digest=", self.read(self.output).splitlines())

    def test_apply_refuses_a_changed_live_digest(self):
        for label, claimed, live in (
                ("another digest", OLD_DIGEST, REPOSITORY + "@sha256:" + "c" * 64),
                ("digest removed", OLD_DIGEST, REPOSITORY + ":latest"),
                ("digest appeared", "", REPOSITORY + "@" + OLD_DIGEST)):
            with self.subTest(label):
                self.cluster.deployment = deployment(live)
                self.assert_denied("target_revision_stale", "apply", OPERATION_KEY=KEY, CLAIMED_LIVE_DIGEST=claimed)
                self.assertEqual(self.applied(), [])
                self.assertEqual(self.state()["reason"], "target_revision_stale")

    def test_apply_accepts_an_unchanged_missing_digest(self):
        self.cluster.deployment = deployment(REPOSITORY + ":latest")
        self.assert_ok("apply", OPERATION_KEY=KEY, CLAIMED_LIVE_DIGEST="")
        self.assertEqual(len(self.applied()), 1)

    def test_apply_without_the_claimed_digest_applies_nothing(self):
        del self.env["CLAIMED_LIVE_DIGEST"]
        self.assertEqual(self.run_guard("apply", OPERATION_KEY=KEY), 1, self.printed)
        self.assertEqual(self.applied(), [])

    def test_report_contains_observed_generation_and_digest(self):
        self.deploy_until_report()
        self.assert_ok("report")
        self.assertEqual(self.http.body(REPORT_URL), {
            "schema_version": 1, "operation_key": KEY, "workflow_run_id": "1234567", "workflow_run_attempt": 1,
            "outcome": "succeeded", "observed_generation": 8, "observed_digest": DIGEST,
            "rollout_completed_at": self.http.body(REPORT_URL)["rollout_completed_at"],
            "health": "healthy", "reason": None})
        completed = self.http.body(REPORT_URL)["rollout_completed_at"].replace("Z", "+00:00")
        self.assertEqual(datetime.datetime.fromisoformat(completed), NOW)
        self.assertIn("observed_generation=8", self.printed)
        self.assertIn("observed_generation=8", self.read(self.summary))
        method, _, headers, _ = self.http.sent(REPORT_URL)[0]
        self.assertEqual((method, headers["authorization"], headers["user-agent"]),
                         ("POST", "Bearer fake-oidc-token", "olympus-deploy/1.0"))

    def test_duplicate_report_is_ok(self):
        self.deploy_until_report()
        self.http.report = [(200, {"status": "duplicate"})]
        self.assert_ok("report")
        with self.subTest("refused report"):
            self.http.report = [refusal("operation_mismatch")]
            self.assert_denied("operation_mismatch", "report")

    def test_rollout_requires_generation_observed(self):
        self.cluster.after_apply = deployment(REPOSITORY + "@" + DIGEST, 8, 7)
        self.env["OPERATION_KEY"] = KEY
        self.assert_ok("apply")
        self.assert_denied("rollout_failed", "rollout")
        self.assertEqual(self.state()["reason"], "rollout_failed")
        with self.subTest("rollout status fails"):
            self.cluster.fail = {"rollout"}
            self.assert_denied("rollout_failed", "rollout")

    def test_digest_mismatch_after_rollout_fails(self):
        self.cluster.after_apply = deployment(REPOSITORY + "@" + OLD_DIGEST, 8, 8)
        self.env["OPERATION_KEY"] = KEY
        self.assert_ok("apply")
        self.assert_denied("digest_mismatch_after_rollout", "rollout")
        self.assertEqual(self.run_guard("report"), 1, self.printed)
        body = self.http.body(REPORT_URL)
        self.assertEqual((body["outcome"], body["reason"]), ("failed", "digest_mismatch_after_rollout"))

    def test_unhealthy_reports_failure(self):
        self.http.health = [(200, {"status": "degraded"})]
        self.deploy_until_report(expected_health=1)
        self.assertIn("GUARD DENY reason=unhealthy", self.printed.splitlines())
        self.assertEqual(len(self.http.sent(HEALTH_URL)), 12)
        self.assertEqual(self.sleeps, [5] * 11)
        self.assertEqual(self.run_guard("report"), 1, self.printed)
        body = self.http.body(REPORT_URL)
        self.assertEqual((body["outcome"], body["health"], body["reason"], body["observed_generation"]),
                         ("failed", "unhealthy", "unhealthy", 8))
        self.assertIsNone(body["rollout_completed_at"])

    def test_report_without_state_is_failed(self):
        self.cluster.fail = {"get"}
        self.http.report = [(200, {"status": "failed"})]
        self.assertEqual(self.run_guard("report", OPERATION_KEY=KEY), 1, self.printed)
        self.assertEqual(self.http.body(REPORT_URL), {
            "schema_version": 1, "operation_key": KEY, "workflow_run_id": "1234567", "workflow_run_attempt": 1,
            "outcome": "failed", "observed_generation": 0, "observed_digest": None,
            "rollout_completed_at": None, "health": "unhealthy", "reason": "rollout_failed"})


if __name__ == "__main__":
    unittest.main()
