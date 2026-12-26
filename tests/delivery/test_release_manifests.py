"""Rendering the approved digest and the manifest allowlist (constant-learning-poc T6, AC-06).

Runs the real local kubectl for `kustomize` and `annotate --local` only, with KUBECONFIG=/dev/null.
"""
import copy
import importlib.util
import os
import shutil
import subprocess
import tempfile
import unittest

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
GUARD_PATH = os.path.join(REPO_ROOT, "deploy", "olympus", "guard.py")
TARGET_PATH = os.path.join(REPO_ROOT, "deploy", "targets", "constant-learning-production.yaml")
FIXTURE = os.path.join(HERE, "fixtures", "constant-learning-k8s")

DIGEST = "sha256:" + "a" * 64
SHA = "5" * 40
APPROVAL = "0f8b6c2e-1d34-4a5b-9c7e-2b1a0d9e8f71"
KEY = "release-op-0001"
IMAGE = "ghcr.io/heliospersonal/constant-learning@" + DIGEST
ANNOTATIONS = {"constant-learning.github.io/commit": SHA, "olympus.dev/approval-id": APPROVAL,
               "olympus.dev/operation-key": KEY}


def load_guard():
    if not os.path.isfile(GUARD_PATH):
        raise AssertionError("not implemented: deploy/olympus/guard.py is missing")
    spec = importlib.util.spec_from_file_location("olympus_guard", GUARD_PATH)
    module = importlib.util.module_from_spec(spec)
    import sys
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def local_kubectl(args, env):
    args = list(args[1:] if args and args[0] == "kubectl" else args)
    if args[0] != "kustomize" and not (args[0] == "annotate" and "--local" in args):
        raise AssertionError("render must not call kubectl %s" % args[0])
    proc = subprocess.run(["kubectl"] + args, env=dict(os.environ, KUBECONFIG="/dev/null"),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    return proc.returncode, proc.stdout.decode("utf-8")


def _by_kind(objects, kind):
    return [o for o in objects if o["kind"] == kind][0]


def _pod(objects):
    return _by_kind(objects, "Deployment")["spec"]["template"]["spec"]


def _container(objects):
    return _pod(objects)["containers"][0]


def _ingress(objects):
    return _by_kind(objects, "Ingress")


MUTATIONS = {
    "fourth object": lambda o: o.append({"apiVersion": "v1", "kind": "ConfigMap",
                                         "metadata": {"name": "constant-learning", "namespace": "apps-production"}}),
    "duplicate object": lambda o: o.append(copy.deepcopy(o[0])),
    "secret": lambda o: o.append({"apiVersion": "v1", "kind": "Secret", "data": {},
                                  "metadata": {"name": "constant-learning-infisical",
                                               "namespace": "apps-production"}}),
    "other namespace": lambda o: _by_kind(o, "Service")["metadata"].update(namespace="apps-staging"),
    "other name": lambda o: _by_kind(o, "Deployment")["metadata"].update(name="profile-svc"),
    "tag image": lambda o: _container(o).update(image="ghcr.io/heliospersonal/constant-learning:latest"),
    "other digest": lambda o: _container(o).update(image=IMAGE.replace("a" * 64, "b" * 64)),
    "second container": lambda o: _pod(o)["containers"].append({"name": "extra", "image": IMAGE}),
    "init container": lambda o: _pod(o).update(initContainers=[{"name": "init", "image": IMAGE}]),
    "volume": lambda o: _pod(o).update(volumes=[{"name": "s", "secret": {"secretName": "infisical-creds"}}]),
    "serviceAccountName": lambda o: _pod(o).update(serviceAccountName="default"),
    "other envFrom secret": lambda o: _container(o).update(envFrom=[{"secretRef": {"name": "infisical-creds"}}]),
    "valueFrom": lambda o: _container(o)["env"].append(
        {"name": "X", "valueFrom": {"secretKeyRef": {"name": "infisical-creds", "key": "x"}}}),
    "probe host": lambda o: _container(o)["livenessProbe"]["httpGet"].update(host="10.0.0.1"),
    "ingress annotation": lambda o: _ingress(o)["metadata"].setdefault("annotations", {}).update(
        {"nginx.ingress.kubernetes.io/server-snippet": "return 200;"}),
    "other host": lambda o: _ingress(o)["spec"]["rules"][0].update(host="overflow.devoverflow.org"),
    "other TLS secret": lambda o: _ingress(o)["spec"]["tls"][0].update(secretName="infisical-creds"),
    "other backend": lambda o: _ingress(o)["spec"]["rules"][0]["http"]["paths"][0]["backend"]["service"].update(
        name="profile-svc"),
    "LoadBalancer": lambda o: _by_kind(o, "Service")["spec"].update(type="LoadBalancer"),
}


class ReleaseManifestTests(unittest.TestCase):

    def setUp(self):
        self.guard = load_guard()
        self.target = self.guard.load_target(TARGET_PATH)
        self.inp = self.guard.Inputs(target="constant-learning-production", image_digest=DIGEST,
                                     source_sha=SHA, approval_id=APPROVAL)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = os.path.join(temp.name, "source")
        self.workdir = os.path.join(temp.name, "work")
        os.mkdir(self.workdir)
        shutil.copytree(FIXTURE, os.path.join(self.source, "k8s"))

    def render(self):
        path = self.guard.render(self.source, self.target, self.inp, KEY, self.workdir, local_kubectl)
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        return text, [o for o in yaml.safe_load_all(text) if o]

    def assert_rejected(self, call, *args):
        with self.assertRaises(self.guard.GuardError) as caught:
            call(*args)
        self.assertEqual(str(getattr(caught.exception, "reason", None)), "manifest_rejected")

    def test_fixture_overlay_renders_three_pinned_objects(self):
        text, objects = self.render()
        self.assertEqual(sorted((o["apiVersion"], o["kind"]) for o in objects), [
            ("apps/v1", "Deployment"), ("networking.k8s.io/v1", "Ingress"), ("v1", "Service")])
        for obj in objects:
            self.assertEqual(obj["metadata"]["name"], "constant-learning")
            self.assertEqual(obj["metadata"]["namespace"], "apps-production")
            self.assertEqual(obj["metadata"]["annotations"], ANNOTATIONS)
        self.assertEqual(_container(objects)["image"], IMAGE)
        self.assertEqual(_ingress(objects)["spec"]["rules"][0]["host"], "constant-learning.devoverflow.org")
        for left in ("REPLACED_BY", "GITHUB_USERNAME", "olympus.dev/rendered"):
            self.assertNotIn(left, text)
        with open(os.path.join(self.source, "k8s", "overlays", "production", "ingress.yaml"), "rb") as fh:
            self.assertIn(b"PUBLIC_HOST_REPLACED_BY_CICD", fh.read(), "render must work on a copy")
        self.assertIsNone(self.guard.check_manifests(objects, self.target, self.inp))

    def test_disallowed_content_is_rejected(self):
        _, objects = self.render()
        for label, mutate in MUTATIONS.items():
            with self.subTest(label):
                changed = copy.deepcopy(objects)
                mutate(changed)
                self.assert_rejected(self.guard.check_manifests, changed, self.target, self.inp)
        with self.subTest("secret added by the source overlay"):
            overlay = os.path.join(self.source, "k8s", "overlays", "production")
            with open(os.path.join(overlay, "extra.yaml"), "w") as fh:
                fh.write("apiVersion: v1\nkind: Secret\nmetadata:\n  name: extra\n")
            path = os.path.join(overlay, "kustomization.yaml")
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text.replace("  - ingress.yaml", "  - ingress.yaml\n  - extra.yaml"))
            self.assert_rejected(self.render)

    def test_remote_kustomization_is_rejected_before_kubectl(self):
        remote = ("https://example.invalid/deploy.yaml", "ssh://git@example.invalid/org/repo//k8s",
                  "git::https://example.invalid/org/repo//k8s?ref=main",
                  "git@github.com:org/repo.git//k8s", "github.com/org/repo//k8s?ref=v1")
        overlay = "overlays/production/kustomization.yaml"
        cases = [("resources", overlay, reference) for reference in remote]
        cases += [(key, overlay, remote[0]) for key in ("bases", "components")]
        cases += [("resources", "base/kustomization.yaml", remote[4]),
                  ("resources", "overlays/staging/kustomization.yaml", remote[0]),
                  ("resources", "extra/kustomization.yml", remote[0]),
                  ("resources", "extra/Kustomization", remote[4])]
        for key, name, reference in cases:
            with self.subTest(key=key, file=name, reference=reference):
                shutil.rmtree(self.source)
                shutil.copytree(FIXTURE, os.path.join(self.source, "k8s"))
                path = os.path.join(self.source, "k8s", name)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                text = ""
                if os.path.exists(path):
                    with open(path, encoding="utf-8-sig") as fh:
                        text = fh.read()
                document = yaml.safe_load(text) or {}
                document[key] = list(document.get(key) or []) + [reference]
                with open(path, "w", encoding="utf-8") as fh:
                    yaml.safe_dump(document, fh)
                calls = []

                def recording_kubectl(args, env):
                    calls.append(args)  # never runs: a remote reference must not be fetched
                    return 1, ""

                self.assert_rejected(self.guard.render, self.source, self.target, self.inp, KEY, self.workdir,
                                     recording_kubectl)
                self.assertEqual(calls, [], "kubectl must not run on a remote reference")

    def test_symlink_is_rejected(self):
        os.symlink(os.path.join(self.source, "k8s", "base", "service.yaml"),
                   os.path.join(self.source, "k8s", "base", "link.yaml"))
        self.assert_rejected(self.render)


if __name__ == "__main__":
    unittest.main()
