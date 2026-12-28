"""Admission of agent Job pods in a real API server (constant-learning-poc T20).

Agent Jobs run on the existing node, so the policy asks only for their priority class.

The rendered olympus-agent-node policy is applied to a disposable kind cluster. Requirements and
skip behaviour are those of test_constant_learning_admission (CL_ADMISSION_NODE_IMAGE selects the
node image, DELIVERY_REQUIRE_KIND=1 turns a skip into a failure).
"""
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest

import olympus_support as s
import test_constant_learning_admission as kind_support

POLICY = "olympus-agent-node"
OUTSIDE = ["default", "olympus", "apps-production"]
AGENTS = "olympus-agents"
CREATED_NAMESPACES = ["olympus", "olympus-agents", "apps-production"]
EXISTS = [{"operator": "Exists"}]
EXISTS_NO_SCHEDULE = [{"operator": "Exists", "effect": "NoSchedule"}]
IMAGE = "registry.k8s.io/pause:3.10"


class AgentJobAdmissionTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        prefix, info = kind_support._kind_probe()
        if prefix:
            message = "%s: %s" % (prefix, info)
            if os.environ.get("DELIVERY_REQUIRE_KIND") == "1":
                raise AssertionError(message)
            raise unittest.SkipTest("SKIP " + message)
        cls.cluster = "oly-admission-%d" % os.getpid()
        cls.tmp = tempfile.mkdtemp(prefix="oly-admission-")
        cls.kubeconfig = os.path.join(cls.tmp, "admin.kubeconfig")
        try:
            kind_support._run(["kind", "create", "cluster", "--name", cls.cluster, "--kubeconfig", cls.kubeconfig,
                               "--image", info["image"], "--wait", "120s"], timeout=600, env=cls._env())
            cls._prepare()
        except BaseException:
            cls._cleanup()
            raise

    @classmethod
    def tearDownClass(cls):
        cls._cleanup()

    @classmethod
    def _cleanup(cls):
        try:
            subprocess.run(["kind", "delete", "cluster", "--name", cls.cluster, "--kubeconfig", cls.kubeconfig],
                           env=cls._env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)
        finally:
            shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def _env(cls):
        return dict(os.environ, KUBECONFIG=cls.kubeconfig)

    @classmethod
    def _kubectl(cls, args, obj=None):
        return subprocess.run(["kubectl", "--kubeconfig", cls.kubeconfig] + args, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=120, env=cls._env(),
                              input=None if obj is None else json.dumps(obj).encode("utf-8"))

    @classmethod
    def _ok(cls, args, obj=None):
        proc = cls._kubectl(args, obj)
        if proc.returncode != 0:
            raise AssertionError("kubectl %s failed: %s" % (" ".join(args), proc.stderr.decode("utf-8", "replace")))
        return proc.stdout.decode("utf-8")

    @staticmethod
    def _pod(name, namespace, **spec):
        return {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": name, "namespace": namespace},
                "spec": dict(spec, containers=[{"name": "pause", "image": IMAGE}])}

    @classmethod
    def _wait(cls, what, check):
        deadline = time.monotonic() + kind_support.ENFORCE_SECONDS
        while not check():
            if time.monotonic() > deadline:
                raise AssertionError("%s not reached within %d s" % (what, kind_support.ENFORCE_SECONDS))
            time.sleep(2)

    @classmethod
    def _prepare(cls):
        for namespace in CREATED_NAMESPACES:
            cls._ok(["create", "namespace", namespace])
        for namespace in OUTSIDE + [AGENTS]:
            cls._wait("default service account in " + namespace, lambda: cls._kubectl(
                ["-n", namespace, "get", "serviceaccount", "default"]).returncode == 0)
        cls._ok(["create", "priorityclass", "olympus-agent-job", "--value=-200"])
        cls._ok(["create", "priorityclass", "olympus-control-plane", "--value=-100"])
        cls.boundary = json.loads(s.source("tests/fixtures/agent-jobs/boundary.json"))
        # A running, scheduled pod that exists before the policy: it has spec.nodeName.
        cls._ok(["create", "-f", "-"], cls._pod("scheduled", "default"))
        cls._wait("scheduling", lambda: bool(cls._ok(
            ["-n", "default", "get", "pod", "scheduled", "-o", "jsonpath={.spec.nodeName}"])))
        cls.node = cls._ok(["get", "nodes", "-o", "jsonpath={.items[0].metadata.name}"])
        objects = s.objects()
        cls._ok(["apply", "-f", "-"], {"apiVersion": "v1", "kind": "List", "items": [
            objects["ValidatingAdmissionPolicy//" + POLICY],
            objects["ValidatingAdmissionPolicyBinding//" + POLICY]]})
        probe = cls._pod("probe", AGENTS)
        probe["metadata"]["labels"] = cls.boundary["pod_labels"]
        cls._wait("policy enforcement", lambda: POLICY in cls._kubectl(
            ["create", "--dry-run=server", "-f", "-"], probe).stderr.decode("utf-8", "replace"))

    def create(self, namespace, labels=None, **spec):
        pod = self._pod("candidate", namespace, **spec)
        if labels:
            pod["metadata"]["labels"] = labels
        return self._kubectl(["create", "--dry-run=server", "-f", "-"], pod)

    def assert_denied(self, proc):
        self.assertNotEqual(proc.returncode, 0, "the pod was admitted")
        self.assertIn(POLICY, proc.stderr.decode("utf-8", "replace"))

    def assert_admitted(self, proc):
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))

    def test_agent_job_without_placement_is_admitted(self):
        self.assert_admitted(self.create(
            AGENTS, self.boundary["pod_labels"], priorityClassName=self.boundary["priority_class"]))

    def test_agent_job_without_its_priority_class_is_denied(self):
        for spec in ({}, {"priorityClassName": "olympus-control-plane"},
                     {"nodeSelector": {"olympus/agents": "true"},
                      "tolerations": [{"key": "olympus/agents", "operator": "Equal", "value": "true",
                                       "effect": "NoSchedule"}]}):
            with self.subTest(spec=spec):
                self.assert_denied(self.create(AGENTS, self.boundary["pod_labels"], **spec))

    def test_labelling_a_pod_as_agent_job_without_its_priority_class_is_denied(self):
        self._ok(["create", "-f", "-"], self._pod("unlabelled", AGENTS))
        self.assert_denied(self._kubectl(["-n", AGENTS, "label", "pod", "unlabelled", "olympus/role=agent-job",
                                          "--dry-run=server"]))

    def test_ordinary_pods_are_not_restricted(self):
        keyed = [{"key": "olympus/agents", "operator": "Exists"}]
        for namespace in OUTSIDE + [AGENTS]:
            for spec in ({}, {"tolerations": EXISTS}, {"tolerations": EXISTS_NO_SCHEDULE},
                         {"tolerations": keyed}, {"nodeName": self.node}):
                with self.subTest(namespace=namespace, spec=spec):
                    self.assert_admitted(self.create(namespace, **spec))

    def test_other_pods_of_the_agent_namespace_are_not_restricted(self):
        for labels in ({"app": "olympus-egress-proxy"}, {"olympus/role": "other"}):
            with self.subTest(labels=labels):
                self.assert_admitted(self.create(AGENTS, labels, tolerations=EXISTS))

    def test_adding_a_keyless_toleration_on_update_is_admitted(self):
        self.assert_admitted(self._kubectl(
            ["-n", "default", "patch", "pod", "scheduled", "--type=json", "--dry-run=server",
             "-p", json.dumps([{"op": "add", "path": "/spec/tolerations/-", "value": EXISTS[0]}])]))

if __name__ == "__main__":
    unittest.main()
