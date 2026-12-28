"""Constant Learning workload admission fixture (constant-learning-poc T19, AC-14, ARCH-49).

Static cases evaluate terraform/constant-learning-admission.tf with `terraform console` on a
temporary copy. Cluster cases need Docker, `kind` and the node image; without them they skip with
`SKIP kind-unavailable: <reason>` (or `docker-unavailable`). DELIVERY_REQUIRE_KIND=1 turns that
skip into a failure. A cluster named cl-admission-<pid> is created with a temporary kubeconfig and
deleted afterwards, also after a failure. The default kubeconfig is never read.
"""
import copy
import glob
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest

import olympus_support as s

REPO_ROOT = s.render.REPO_ROOT
HERE = os.path.dirname(os.path.abspath(__file__))
TF_PATH = os.path.join(REPO_ROOT, "terraform", "constant-learning-admission.tf")
FIXTURES = os.path.join(HERE, "fixtures", "constant-learning-admission")
FIXTURE_SOURCE = os.path.join(HERE, "fixtures", "constant-learning-k8s")
GUARD_PATH = os.path.join(REPO_ROOT, "deploy", "olympus", "guard.py")
TARGET_PATH = os.path.join(REPO_ROOT, "deploy", "targets", "constant-learning-production.yaml")
RELEASE_ROLE_PATH = os.path.join(REPO_ROOT, "deploy", "targets", "constant-learning-release-role.json")

POLICY = "constant-learning-release-workload"
NAMESPACE = "apps-production"
DEPLOYMENT = "constant-learning"
RELEASE_SA = "constant-learning-release"
IDENTITY = "system:serviceaccount:apps-production:constant-learning-release"
MESSAGE = "constant-learning release policy: %s is outside the release contract"
MESSAGE_PREFIX = "constant-learning release policy:"
APPROVAL_ID = "6f1c2d3e-4a5b-4c6d-8e7f-9a0b1c2d3e4f"
PROBE = "t19-probe"
TOKEN_SECONDS = 600
ENFORCE_SECONDS = 60
NODE_IMAGE = "kindest/node:v1.30.0"
VARIABLE = "constant_learning_admission_enabled"

R = ["constant-learning.github.io/commit", "olympus.dev/approval-id", "olympus.dev/operation-key"]
L = "constant-learning.github.io/run-number"
A = "kubectl.kubernetes.io/last-applied-configuration"

SPEC_FIELDS = ["minReadySeconds", "paused", "progressDeadlineSeconds", "replicas",
               "revisionHistoryLimit", "selector", "strategy"]
POD_SPEC_FIELDS = [
    "activeDeadlineSeconds", "affinity", "automountServiceAccountToken", "dnsConfig", "dnsPolicy",
    "enableServiceLinks", "ephemeralContainers", "hostAliases", "hostIPC", "hostNetwork", "hostPID",
    "hostUsers", "hostname", "imagePullSecrets", "initContainers", "nodeName", "nodeSelector", "os",
    "overhead", "preemptionPolicy", "priority", "priorityClassName", "readinessGates", "resourceClaims",
    "restartPolicy", "runtimeClassName", "schedulerName", "schedulingGates", "securityContext",
    "serviceAccount", "serviceAccountName", "setHostnameAsFQDN", "shareProcessNamespace", "subdomain",
    "terminationGracePeriodSeconds", "tolerations", "topologySpreadConstraints", "volumes",
    "hostnameOverride", "resources"]
CONTAINER_FIELDS = [
    "args", "command", "env", "envFrom", "imagePullPolicy", "lifecycle", "livenessProbe", "name",
    "ports", "readinessProbe", "resizePolicy", "resources", "restartPolicy", "securityContext",
    "startupProbe", "stdin", "stdinOnce", "terminationMessagePath", "terminationMessagePolicy", "tty",
    "volumeDevices", "volumeMounts", "workingDir", "restartPolicyRules"]
TEMPLATE_META_FIELDS = [
    "creationTimestamp", "deletionGracePeriodSeconds", "deletionTimestamp", "finalizers", "generateName",
    "generation", "labels", "managedFields", "name", "namespace", "ownerReferences", "resourceVersion",
    "selfLink", "uid"]
OBJECT_METADATA_FIELDS = ["labels", "ownerReferences", "finalizers"]

# Fields added after v1.30. An older API server has no schema property for them, so the coverage test
# accepts their absence and only those three. Everything else must match the schema exactly.
SCHEMA_OPTIONAL = {
    ("io.k8s.api.core.v1.PodSpec", "hostnameOverride"),
    ("io.k8s.api.core.v1.PodSpec", "resources"),
    ("io.k8s.api.core.v1.Container", "restartPolicyRules"),
}

EXPECTED_VARIABLES = ["newTemplateAnnotations", "oldTemplateAnnotations", "newAnnotations", "oldAnnotations"]
EXPECTED_VARIABLE_EXPRESSIONS = {
    "newTemplateAnnotations": "has(object.spec.template.metadata.annotations) ? object.spec.template.metadata.annotations : {}",
    "oldTemplateAnnotations": "has(oldObject.spec.template.metadata.annotations) ? oldObject.spec.template.metadata.annotations : {}",
    "newAnnotations": "has(object.metadata.annotations) ? object.metadata.annotations : {}",
    "oldAnnotations": "has(oldObject.metadata.annotations) ? oldObject.metadata.annotations : {}",
}


def expected_rules():
    rules = {"containers", "image", "template.metadata.annotations", "metadata.annotations"}
    rules |= {"spec." + f for f in SPEC_FIELDS}
    rules |= {"template.spec." + f for f in POD_SPEC_FIELDS}
    rules |= {"container." + f for f in CONTAINER_FIELDS}
    rules |= {"template.metadata." + f for f in TEMPLATE_META_FIELDS}
    rules |= {"metadata." + f for f in OBJECT_METADATA_FIELDS}
    return rules


def _normalize(expression):
    return " ".join(expression.replace('"', "'").split())


def _run(argv, timeout, env=None, input_bytes=None):
    proc = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
                          env=env, input=input_bytes)
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        raise AssertionError("%s exited %d: %s" % (argv[0], proc.returncode, detail[-1] if detail else ""))
    return proc.stdout.decode("utf-8", "replace")


def _tf_text():
    if not os.path.isfile(TF_PATH):
        raise AssertionError("terraform/constant-learning-admission.tf does not exist yet (T19 Step 2)")
    with open(TF_PATH, encoding="utf-8") as fh:
        return fh.read()


def _console(expression, enabled):
    """Evaluates a Terraform expression of the module as JSON. The file is copied to a temp dir."""
    text = _tf_text()
    with tempfile.TemporaryDirectory(prefix="cl-admission-tf-") as tmp:
        with open(os.path.join(tmp, "constant-learning-admission.tf"), "w", encoding="utf-8") as fh:
            fh.write(text)
        _run(["terraform", "-chdir=" + tmp, "init", "-backend=false", "-input=false", "-no-color"], timeout=300)
        argv = ["terraform", "-chdir=" + tmp, "console", "-no-color"]
        if enabled:
            argv += ["-var", VARIABLE + "=true"]
        out = _run(argv, timeout=120, input_bytes=("jsonencode(%s)\n" % expression).encode("utf-8"))
    return json.loads(json.loads(out.strip()))


def _load_guard():
    spec = importlib.util.spec_from_file_location("constant_learning_guard_t19", GUARD_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _json_patch_add(doc, ops):
    """RFC 6902 `add` only, which is all the negatives use."""
    for op in ops:
        assert op["op"] == "add", op
        parts = [p.replace("~1", "/").replace("~0", "~") for p in op["path"].split("/")[1:]]
        node = doc
        for key in parts[:-1]:
            node = node[int(key)] if isinstance(node, list) else node[key]
        last = parts[-1]
        if isinstance(node, list):
            if last == "-":
                node.append(op["value"])
            else:
                node.insert(int(last), op["value"])
        else:
            node[last] = op["value"]
    return doc


def _release_deployment(digest_char, operation_key):
    """The Deployment that guard.render produces for the release, with the markers removed."""
    guard = _load_guard()
    target = guard.load_target(TARGET_PATH)
    inp = guard.parse_inputs({
        "INPUT_TARGET": guard.TARGET_NAME,
        "INPUT_IMAGE_DIGEST": "sha256:" + digest_char * 64,
        "INPUT_SOURCE_SHA": "a" * 40,
        "INPUT_APPROVAL_ID": APPROVAL_ID})
    workdir = tempfile.mkdtemp(prefix="cl-admission-render-")
    try:
        source = os.path.join(workdir, "source")
        os.mkdir(source)
        shutil.copytree(FIXTURE_SOURCE, os.path.join(source, "k8s"))
        rendered = guard.render(source, target, inp, operation_key, workdir, guard._kubectl)
        code, text = guard._kubectl(["annotate", "--local", "-f", str(rendered), "-o", "json",
                                     PROBE + "=1"], guard._local_env())
        if code != 0:
            raise AssertionError("kubectl annotate --local failed")
        objects = guard._parse_documents(text)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    for obj in objects:
        annotations = obj["metadata"].get("annotations", {})
        annotations.pop(PROBE, None)
        if not annotations:
            obj["metadata"].pop("annotations", None)
    deployments = [o for o in objects if o.get("kind") == "Deployment"]
    if len(deployments) != 1:
        raise AssertionError("guard.render produced %d Deployments" % len(deployments))
    return deployments[0]


def _kind_probe():
    """(None, info) when kind, Docker and the node image are usable, else (prefix, reason)."""
    for prefix, argv in (("docker-unavailable", ["docker", "info"]), ("kind-unavailable", ["kind", "version"])):
        try:
            proc = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
        except FileNotFoundError:
            return prefix, "%s not found on PATH" % argv[0]
        except subprocess.TimeoutExpired:
            return prefix, "`%s` did not finish within 20 s" % " ".join(argv)
        if proc.returncode != 0:
            return prefix, "`%s` exited %d" % (" ".join(argv), proc.returncode)
        if prefix == "kind-unavailable":
            kind_version = proc.stdout.decode("utf-8", "replace").strip().splitlines()[0]
    image = os.environ.get("CL_ADMISSION_NODE_IMAGE") or NODE_IMAGE
    inspect = subprocess.run(["docker", "image", "inspect", "--format", "{{index .RepoDigests 0}}", image],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    if inspect.returncode != 0:
        return "kind-unavailable", "node image %s is not present locally (nothing is downloaded)" % image
    digest = re.search(r"sha256:[0-9a-f]{64}", inspect.stdout.decode("utf-8", "replace"))
    if not digest:
        return "kind-unavailable", "node image %s has no repository digest (RepoDigests empty)" % image
    return None, {"image": image, "node_image": "%s@%s" % (image, digest.group(0)),
                  "kind_version": kind_version}


GATED_FROM = (1, 34)
FEATURE_GATES = {"HostnameOverride": True, "ContainerRestartRules": True}


def _node_version(image):
    match = re.search(r"v(\d+)\.(\d+)\.\d+", image)
    if not match:
        raise AssertionError("node image %s has no vMAJOR.MINOR.PATCH tag" % image)
    return int(match.group(1)), int(match.group(2))


def _kind_config(image, path):
    """A kind config with the v1.34 alpha gates when the node supports them; v1.30 gets none."""
    if _node_version(image) < GATED_FROM:
        return None
    lines = ["kind: Cluster", "apiVersion: kind.x-k8s.io/v1alpha4", "featureGates:"]
    lines += ["  %s: %s" % (name, "true" if on else "false") for name, on in sorted(FEATURE_GATES.items())]
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return path


class StaticAdmissionTests(unittest.TestCase):

    def test_render_policy_disabled_by_default(self):
        self.text = _tf_text()
        variables = s.tf_blocks(self.text, "variable")
        self.assertEqual(set(variables), {VARIABLE}, "the module declares exactly one root variable")
        self.assertRegex(variables[VARIABLE], r"type\s*=\s*bool")
        self.assertRegex(variables[VARIABLE], r"default\s*=\s*false")
        self.assertNotRegex(self.text, r"(?m)^(terraform|provider|data|module)\b")
        self.assertEqual(_console("local.constant_learning_admission_manifests", enabled=False), {})
        resources = s.tf_blocks(self.text, "resource")
        self.assertEqual(list(resources), ["kubernetes_manifest constant_learning_admission"])
        body = resources["kubernetes_manifest constant_learning_admission"]
        self.assertRegex(body, r"for_each\s*=\s*local\.constant_learning_admission_manifests")
        self.assertRegex(body, r"manifest\s*=\s*each\.value")
        tfvars = glob.glob(os.path.join(REPO_ROOT, "terraform", "**", "*.tfvars*"), recursive=True)
        for path in tfvars:
            with open(path, encoding="utf-8", errors="replace") as fh:
                self.assertNotRegex(fh.read(), r"constant_learning_admission_enabled\"?\s*[:=]\s*true",
                                    os.path.relpath(path, REPO_ROOT))

    def test_render_policy_scope_and_enforcement(self):
        _tf_text()
        objects = _console("local.constant_learning_admission_objects", enabled=True)
        policy, binding = objects["policy"], objects["binding"]
        self.assertEqual(policy["apiVersion"], "admissionregistration.k8s.io/v1")
        self.assertEqual(policy["kind"], "ValidatingAdmissionPolicy")
        self.assertEqual(policy["metadata"]["name"], POLICY)
        spec = policy["spec"]
        self.assertEqual(spec["failurePolicy"], "Fail")
        self.assertEqual(spec["matchConstraints"]["resourceRules"], [{
            "apiGroups": ["apps"], "apiVersions": ["v1"], "resources": ["deployments"], "operations": ["UPDATE"]}])
        conditions = {c["name"]: _normalize(c["expression"]) for c in spec["matchConditions"]}
        self.assertEqual(conditions, {
            "request-name": "request.name == 'constant-learning'",
            "release-identity": "request.userInfo.username == '%s'" % IDENTITY})
        self.assertEqual([v["name"] for v in spec["variables"]], EXPECTED_VARIABLES)
        for variable in spec["variables"]:
            self.assertEqual(_normalize(variable["expression"]), _normalize(EXPECTED_VARIABLE_EXPRESSIONS[variable["name"]]))

        self.assertEqual(binding["apiVersion"], "admissionregistration.k8s.io/v1")
        self.assertEqual(binding["kind"], "ValidatingAdmissionPolicyBinding")
        self.assertEqual(binding["spec"]["policyName"], POLICY)
        self.assertEqual(binding["spec"]["validationActions"], ["Deny"])
        self.assertEqual(binding["spec"]["matchResources"]["namespaceSelector"]["matchLabels"],
                         {"kubernetes.io/metadata.name": NAMESPACE})

        validations = spec["validations"]
        messages = [v["message"] for v in validations]
        self.assertEqual(len(messages), len(set(messages)), "one validation per rule")
        self.assertEqual(set(messages), {MESSAGE % rule for rule in expected_rules()})
        by_message = {v["message"]: _normalize(v["expression"]) for v in validations}
        self.assertIn("'%s'" % IDENTITY, "".join(conditions.values()))
        self.assertIn("[0-9a-f]{64}$", by_message[MESSAGE % "image"])
        self.assertIn("ghcr\\.io/heliospersonal/constant-learning@sha256:", by_message[MESSAGE % "image"])
        self.assertIn("spec.template.metadata.__namespace__", by_message[MESSAGE % "template.metadata.namespace"])
        for rule in ("template.metadata.annotations", "metadata.annotations"):
            for name in R:
                self.assertIn("'%s'" % name, by_message[MESSAGE % rule])
        self.assertIn("'%s'" % L, by_message[MESSAGE % "template.metadata.annotations"])
        self.assertIn("'%s'" % A, by_message[MESSAGE % "metadata.annotations"])

    def test_compared_field_lists_match_contract(self):
        _tf_text()
        expected = {
            "constant_learning_pod_spec_fields": POD_SPEC_FIELDS,
            "constant_learning_container_fields": CONTAINER_FIELDS,
            "constant_learning_template_metadata_fields": TEMPLATE_META_FIELDS,
        }
        for local_name, fields in expected.items():
            with self.subTest(local=local_name):
                self.assertEqual(_console("local.%s" % local_name, enabled=False), sorted(fields))

    def test_fixtures_match_contract(self):
        with open(os.path.join(FIXTURES, "negatives.json"), encoding="utf-8") as fh:
            negatives = json.load(fh)
        self.assertEqual(len(negatives), 22)
        for case in negatives:
            self.assertTrue(case["rules"] and case["patch"], case["name"])
        with open(RELEASE_ROLE_PATH, encoding="utf-8") as fh:
            role_rules = json.load(fh)
        with open(os.path.join(FIXTURES, "cluster.json"), encoding="utf-8") as fh:
            items = json.load(fh)["items"]
        role = [i for i in items if i["kind"] == "Role" and i["metadata"]["name"] == RELEASE_SA][0]
        self.assertEqual(role["rules"], role_rules)
        with open(os.path.join(FIXTURES, "baseline.json"), encoding="utf-8") as fh:
            baseline = json.load(fh)["items"][0]
        self.assertEqual(baseline["metadata"]["annotations"]["constant-learning.github.io/run-number"], "7")


class AdmissionClusterTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        prefix, info = _kind_probe()
        if prefix:
            message = "%s: %s" % (prefix, info)
            if os.environ.get("DELIVERY_REQUIRE_KIND") == "1":
                raise AssertionError(message)
            raise unittest.SkipTest("SKIP " + message)
        cls.node_image = info["node_image"]
        cls.image = info["image"]
        cls.kind_version = info["kind_version"]
        cls.cluster = "cl-admission-%d" % os.getpid()
        cls.tmp = tempfile.mkdtemp(prefix="cl-admission-")
        cls.admin_kc = os.path.join(cls.tmp, "admin.kubeconfig")
        cls.release_kc = os.path.join(cls.tmp, "release.kubeconfig")
        cls.created = False
        try:
            cls.created = True
            create = ["kind", "create", "cluster", "--name", cls.cluster, "--kubeconfig", cls.admin_kc,
                      "--image", info["image"], "--wait", "120s"]
            config = _kind_config(info["image"], os.path.join(cls.tmp, "kind-config.yaml"))
            if config:
                create += ["--config", config]
            _run(create, timeout=600, env=cls._env(cls.admin_kc))
            cls._apply(cls.admin_kc, os.path.join(FIXTURES, "cluster.json"))
            cls._apply(cls.admin_kc, os.path.join(FIXTURES, "baseline.json"))
            cls._apply_policy()
            cls._release_identity()
        except BaseException:
            cls._cleanup()
            raise

    @classmethod
    def tearDownClass(cls):
        cls._cleanup()

    @classmethod
    def _cleanup(cls):
        try:
            if cls.created:
                subprocess.run(["kind", "delete", "cluster", "--name", cls.cluster, "--kubeconfig", cls.admin_kc],
                               env=cls._env(cls.admin_kc), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=300)
        finally:
            shutil.rmtree(cls.tmp, ignore_errors=True)

    @staticmethod
    def _env(kubeconfig):
        env = dict(os.environ)
        env["KUBECONFIG"] = kubeconfig
        return env

    @classmethod
    def _kubectl(cls, kubeconfig, args, timeout=180):
        return subprocess.run(["kubectl", "--kubeconfig", kubeconfig] + list(args), stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=timeout, env=cls._env(kubeconfig))

    @classmethod
    def _kubectl_ok(cls, kubeconfig, args):
        proc = cls._kubectl(kubeconfig, args)
        if proc.returncode != 0:
            raise AssertionError("kubectl %s failed: %s" % (" ".join(args), proc.stderr.decode("utf-8", "replace")))
        return proc

    @classmethod
    def _apply(cls, kubeconfig, path):
        cls._kubectl_ok(kubeconfig, ["apply", "-f", path])

    @classmethod
    def _apply_policy(cls):
        objects = _console("local.constant_learning_admission_objects", enabled=True)
        path = os.path.join(cls.tmp, "policy.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"apiVersion": "v1", "kind": "List", "items": [objects["policy"], objects["binding"]]}, fh)
        cls._apply(cls.admin_kc, path)

    @classmethod
    def _release_identity(cls):
        token = cls._kubectl_ok(cls.admin_kc, ["-n", NAMESPACE, "create", "token", RELEASE_SA,
                                               "--duration=%ds" % TOKEN_SECONDS]).stdout.decode("utf-8").strip()
        cls.release_token = token
        shutil.copy(cls.admin_kc, cls.release_kc)
        context = "kind-" + cls.cluster
        cls._kubectl_ok(cls.release_kc, ["config", "unset", "users." + context])
        cls._kubectl_ok(cls.release_kc, ["config", "set-credentials", RELEASE_SA, "--token", token])
        cls._kubectl_ok(cls.release_kc, ["config", "set-context", "release", "--cluster", context,
                                         "--user", RELEASE_SA, "--namespace", NAMESPACE])
        cls._kubectl_ok(cls.release_kc, ["config", "use-context", "release"])
        deadline = time.monotonic() + ENFORCE_SECONDS
        while True:
            proc = cls._kubectl(cls.release_kc, ["-n", NAMESPACE, "set", "env", "deployment/" + DEPLOYMENT,
                                                 "INJECTED=x", "--dry-run=server"])
            if proc.returncode != 0 and MESSAGE_PREFIX.encode() in proc.stderr:
                return
            if time.monotonic() > deadline:
                raise AssertionError("policy %s did not enforce within %d s" % (POLICY, ENFORCE_SECONDS))
            time.sleep(2)

    def _set_restart_policy(self, value):
        """Admin-only preparation of the live container: restartPolicy set, or removed when value is None."""
        path = "/spec/template/spec/containers/0/restartPolicy"
        ops = [{"op": "add", "path": path, "value": value}] if value else [{"op": "remove", "path": path}]
        self._kubectl_ok(self.admin_kc, ["-n", NAMESPACE, "patch", "deployment", DEPLOYMENT, "--type=json",
                                         "-p", json.dumps(ops)])

    def _release_apply(self, deployment):
        path = os.path.join(self.tmp, "deployment-%s.json" % hashlib.sha256(
            json.dumps(deployment, sort_keys=True).encode("utf-8")).hexdigest()[:12])
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(deployment, fh)
        return self._kubectl(self.release_kc, ["apply", "-f", path, "--dry-run=server"])

    def test_compared_fields_cover_the_api_schema(self):
        schema = json.loads(self._kubectl_ok(self.admin_kc, ["get", "--raw", "/openapi/v3/apis/apps/v1"])
                            .stdout.decode("utf-8"))["components"]["schemas"]
        expected = {
            "io.k8s.api.apps.v1.DeploymentSpec": set(SPEC_FIELDS) | {"template"},
            "io.k8s.api.core.v1.PodSpec": set(POD_SPEC_FIELDS) | {"containers"},
            "io.k8s.api.core.v1.Container": set(CONTAINER_FIELDS) | {"image"},
            "io.k8s.apimachinery.pkg.apis.meta.v1.ObjectMeta": set(TEMPLATE_META_FIELDS) | {"annotations"},
        }
        for name, properties in expected.items():
            with self.subTest(schema=name):
                actual = set(schema[name]["properties"])
                self.assertEqual(actual - properties, set(), "schema property not protected")
                missing = {(name, field) for field in properties - actual}
                self.assertLessEqual(missing, SCHEMA_OPTIONAL, "protected field missing from the schema")
        deadline = time.monotonic() + ENFORCE_SECONDS
        while True:
            policy = json.loads(self._kubectl_ok(self.admin_kc, ["get", "validatingadmissionpolicy", POLICY,
                                                                 "-o", "json"]).stdout.decode("utf-8"))
            status = policy.get("status") or {}
            if status.get("observedGeneration") == policy["metadata"].get("generation"):
                break
            if time.monotonic() > deadline:
                raise AssertionError("policy status.observedGeneration did not reach metadata.generation within %d s"
                                     % ENFORCE_SECONDS)
            time.sleep(2)
        warnings = (status.get("typeChecking") or {}).get("expressionWarnings") or []
        self.assertEqual(warnings, [], "CEL type checking reported expression warnings")

    def test_reviewed_release_update_is_allowed(self):
        for digest_char, operation in (("1", "op-first-release"), ("2", "op-second-release")):
            with self.subTest(digest=digest_char):
                deployment = _release_deployment(digest_char, operation)
                proc = self._release_apply(deployment)
                self.assertEqual(proc.returncode, 0, "reviewed release denied: %s" % proc.stderr.decode("utf-8", "replace"))

    def test_other_template_fields_are_denied(self):
        with open(os.path.join(FIXTURES, "negatives.json"), encoding="utf-8") as fh:
            negatives = json.load(fh)
        base = _release_deployment("1", "op-negative")
        schema = json.loads(self._kubectl_ok(self.admin_kc, ["get", "--raw", "/openapi/v3/apis/apps/v1"])
                            .stdout.decode("utf-8"))["components"]["schemas"]
        for case in negatives:
            with self.subTest(case=case["name"]):
                if "schema_field" in case:
                    schema_name, field = case["schema_field"]
                    if field not in schema[schema_name]["properties"]:
                        self.skipTest("SKIP api-field-absent: %s.%s is not in this server's schema" % (schema_name, field))
                deployment = _json_patch_add(copy.deepcopy(base), case["patch"])
                prepared = case.get("prepare_restart_policy")
                if prepared:
                    self._set_restart_policy(prepared)
                try:
                    proc = self._release_apply(deployment)
                finally:
                    if prepared:
                        self._set_restart_policy(None)
                stderr = proc.stderr.decode("utf-8", "replace")
                self.assertNotEqual(proc.returncode, 0, "%s was admitted" % case["name"])
                self.assertTrue(any(MESSAGE % rule in stderr for rule in case["rules"]),
                                "denial does not name one of %s: %s" % (case["rules"], stderr))

    def test_neighbor_is_outside_policy_scope(self):
        proc = self._kubectl(self.release_kc, ["-n", NAMESPACE, "patch", "deployment", "neighbor", "--type=merge",
                                               "-p", '{"metadata":{"labels":{"extra":"x"}}}', "--dry-run=server"])
        self.assertEqual(proc.returncode, 0, "release identity may not patch the neighbor: %s"
                         % proc.stderr.decode("utf-8", "replace"))
        proc = self._kubectl(self.admin_kc, ["-n", NAMESPACE, "set", "image", "deployment/" + DEPLOYMENT,
                                             DEPLOYMENT + "=ghcr.io/heliospersonal/constant-learning:latest",
                                             "--dry-run=server"])
        self.assertEqual(proc.returncode, 0, "admin update with a tag image was denied: %s"
                         % proc.stderr.decode("utf-8", "replace"))

    def test_result_record_names_revision_and_scope(self):
        manifests = _console("local.constant_learning_admission_manifests", enabled=True)
        revision = hashlib.sha256(json.dumps(manifests, sort_keys=True, separators=(",", ":"),
                                             ensure_ascii=False).encode("utf-8")).hexdigest()
        record = {
            "schema": "olympus.admission-evidence/v1",
            "release_identity": IDENTITY,
            "namespace": NAMESPACE,
            "deployment": DEPLOYMENT,
            "policy": POLICY,
            "policy_revision": revision,
            "node_image": self.node_image,
            "kind_version": self.kind_version,
        }
        line = "CL_ADMISSION_RECORD " + json.dumps(record, sort_keys=True, ensure_ascii=False)
        print(line)
        self.assertEqual(set(record), {"schema", "release_identity", "namespace", "deployment", "policy",
                                       "policy_revision", "node_image", "kind_version"})
        self.assertRegex(revision, r"^[0-9a-f]{64}$")
        self.assertRegex(record["node_image"], r"^%s@sha256:[0-9a-f]{64}$" % re.escape(self.image))
        self.assertTrue(record["kind_version"])
        lowered = line.lower()
        self.assertNotIn(self.release_token, line)
        self.assertNotIn("kubeconfig", lowered)
        self.assertNotIn("token", lowered)


if __name__ == "__main__":
    unittest.main()
