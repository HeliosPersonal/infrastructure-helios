"""Agent node isolation in a real API server (constant-learning-poc T11 manifest review).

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
EXEMPT = ["kube-system", "monitoring"]
AGENTS = "olympus-agents"
CREATED_NAMESPACES = ["olympus", "olympus-agents", "apps-production", "monitoring"]
EXISTS = [{"operator": "Exists"}]
EXISTS_NO_SCHEDULE = [{"operator": "Exists", "effect": "NoSchedule"}]
KEYED = [{"key": "example.test/dedicated", "operator": "Exists"}]
IMAGE = "registry.k8s.io/pause:3.10"


class AgentNodeAdmissionTests(unittest.TestCase):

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
        for namespace in OUTSIDE + EXEMPT + [AGENTS]:
            cls._wait("default service account in " + namespace, lambda: cls._kubectl(
                ["-n", namespace, "get", "serviceaccount", "default"]).returncode == 0)
        cls._ok(["create", "priorityclass", "olympus-agent-job", "--value=-200"])
        # A running, scheduled pod that exists before the policy: it has spec.nodeName.
        cls._ok(["create", "-f", "-"], cls._pod("scheduled", "default"))
        cls._wait("scheduling", lambda: bool(cls._ok(
            ["-n", "default", "get", "pod", "scheduled", "-o", "jsonpath={.spec.nodeName}"])))
        cls.node = cls._ok(["get", "nodes", "-o", "jsonpath={.items[0].metadata.name}"])
        objects = s.objects()
        cls._ok(["apply", "-f", "-"], {"apiVersion": "v1", "kind": "List", "items": [
            objects["ValidatingAdmissionPolicy//" + POLICY],
            objects["ValidatingAdmissionPolicyBinding//" + POLICY]]})
        probe = cls._pod("probe", "default",
                         tolerations=[{"key": "olympus/agents", "operator": "Exists"}])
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

    def test_keyless_exists_toleration_is_denied_outside_system_namespaces(self):
        for namespace in OUTSIDE:
            for tolerations in (EXISTS, EXISTS_NO_SCHEDULE, KEYED + EXISTS):
                with self.subTest(namespace=namespace, tolerations=tolerations):
                    self.assert_denied(self.create(namespace, tolerations=tolerations))

    def test_node_name_on_create_is_denied_outside_system_namespaces(self):
        for namespace in OUTSIDE:
            with self.subTest(namespace=namespace):
                self.assert_denied(self.create(namespace, nodeName=self.node))

    def test_adding_a_keyless_toleration_on_update_is_denied(self):
        proc = self._kubectl(["-n", "default", "patch", "pod", "scheduled", "--type=json", "--dry-run=server",
                              "-p", json.dumps([{"op": "add", "path": "/spec/tolerations/-", "value": EXISTS[0]}])])
        self.assert_denied(proc)

    def test_ordinary_and_keyed_pods_stay_admitted(self):
        for namespace in OUTSIDE:
            for tolerations in ([], KEYED):
                with self.subTest(namespace=namespace, tolerations=tolerations):
                    self.assert_admitted(self.create(namespace, tolerations=tolerations))

    def test_scheduled_pod_can_still_be_updated(self):
        self.assert_admitted(self._kubectl(["-n", "default", "label", "pod", "scheduled", "touched=true",
                                            "--dry-run=server"]))

    def test_system_and_monitoring_daemonset_pods_stay_admitted(self):
        for namespace in EXEMPT:
            for spec in ({"tolerations": EXISTS}, {"tolerations": EXISTS_NO_SCHEDULE}, {"nodeName": self.node}):
                with self.subTest(namespace=namespace, spec=spec):
                    self.assert_admitted(self.create(namespace, **spec))

    def test_unlabelled_agent_namespace_pod_may_not_reach_the_agent_node_by_other_means(self):
        for labels in (None, {"app": "olympus-egress-proxy"}, {"olympus/role": "other"}):
            for spec in ({"tolerations": EXISTS}, {"tolerations": EXISTS_NO_SCHEDULE}, {"nodeName": self.node}):
                with self.subTest(labels=labels, spec=spec):
                    self.assert_denied(self.create(AGENTS, labels, **spec))

    def test_labelled_agent_job_and_ordinary_pods_stay_admitted_in_the_agent_namespace(self):
        boundary = json.loads(s.source("tests/fixtures/agent-jobs/boundary.json"))
        with self.subTest(pod="agent job"):
            self.assert_admitted(self.create(
                AGENTS, boundary["pod_labels"], nodeSelector=boundary["node_selector"],
                tolerations=[boundary["toleration"]], priorityClassName=boundary["priority_class"]))
        with self.subTest(pod="egress proxy"):
            self.assert_admitted(self.create(AGENTS, {"app": "olympus-egress-proxy"}))


if __name__ == "__main__":
    unittest.main()
