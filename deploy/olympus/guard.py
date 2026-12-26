#!/usr/bin/env python3
"""Guard of the Olympus deploy route: claim the approval, deploy the approved digest, report.

Never prints a token, kubeconfig, response body, manifest or kubectl stderr.
"""
import base64
import binascii
import datetime
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

REASONS = (
    "invalid_input", "target_unknown", "kubeconfig_missing", "manifest_rejected", "approval_not_found",
    "target_mismatch", "digest_mismatch", "source_mismatch", "approval_revoked", "approval_consumed",
    "approval_expired", "candidate_superseded", "target_revision_stale", "operation_not_found",
    "operation_mismatch", "live_identity_mismatch", "olympus_unreachable", "unexpected_response",
    "kubectl_failed", "rollout_failed", "unhealthy", "digest_mismatch_after_rollout")

TARGET_NAME = "constant-learning-production"
TARGET_PATH = Path(__file__).resolve().parent.parent / "targets" / (TARGET_NAME + ".yaml")
TARGET_KEYS = (
    "schema", "target", "cluster_context", "namespace", "deployment", "container", "service", "ingress",
    "port", "image_repository", "public_host", "health_path", "source_repository", "overlay", "env_secret",
    "tls_secret", "strategy", "rollout_timeout", "health_attempts", "health_interval_seconds",
    "mutable_objects", "annotations", "release_identity", "scope", "olympus")
COMMANDS = ("validate", "render", "live", "claim", "apply", "rollout", "health", "report")
STATE_FILE = "olympus-deploy-state.json"
USER_AGENT = "olympus-deploy/1.0"
HOST_PLACEHOLDER = b"PUBLIC_HOST_REPLACED_BY_CICD"
SOURCE_IMAGE = "ghcr.io/GITHUB_USERNAME/constant-learning"
RENDER_MARKER = "olympus.dev/rendered"
KUSTOMIZATION_NAMES = ("kustomization.yaml", "kustomization.yml", "kustomization")
REFERENCE_KEYS = ("resources", "bases", "components")
SCALAR_KEYS = ("apiVersion", "kind", "namespace")
IMAGE_KEYS = ("name", "newName", "newTag", "digest")
ATTEMPTS = 3
RETRY_SECONDS = 5


class GuardError(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Inputs:
    target: str
    image_digest: str
    source_sha: str
    approval_id: str


def parse_inputs(env) -> Inputs:
    inp = Inputs(*(env.get("INPUT_" + name, "") for name in
                   ("TARGET", "IMAGE_DIGEST", "SOURCE_SHA", "APPROVAL_ID")))
    if not (inp.target
            and re.fullmatch(r"sha256:[0-9a-f]{64}", inp.image_digest)
            and re.fullmatch(r"[0-9a-f]{40}", inp.source_sha)
            and re.fullmatch(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", inp.approval_id)):
        raise GuardError("invalid_input")
    if inp.target != TARGET_NAME:
        raise GuardError("target_unknown")
    return inp


def load_target(path) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            target = json.load(fh)
    except (OSError, ValueError):
        raise GuardError("target_unknown")
    if (not isinstance(target, dict) or target.get("schema") != "olympus.release-target/v1"
            or any(key not in target for key in TARGET_KEYS)):
        raise GuardError("target_unknown")
    return target


# --- rendering ---------------------------------------------------------------

def _image(target, inp):
    return "%s@%s" % (target["image_repository"], inp.image_digest)


def _require(condition):
    if not condition:
        raise GuardError("manifest_rejected")


def _keys(value, allowed, required=()):
    _require(isinstance(value, dict) and set(required) <= set(value) <= set(allowed))


def _check_labels_and_annotations(metadata, target):
    if "labels" in metadata:
        _require(metadata["labels"] == {"app": target["deployment"]})
    if "annotations" in metadata:
        _keys(metadata["annotations"], target["annotations"].values())


def _check_service(spec, target):
    _keys(spec, ("selector", "ports", "type"), ("selector", "ports", "type"))
    _require(spec["selector"] == {"app": target["deployment"]} and spec["type"] == "ClusterIP")
    _require(isinstance(spec["ports"], list) and len(spec["ports"]) == 1)
    port = spec["ports"][0]
    _keys(port, ("protocol", "port", "targetPort"), ("port", "targetPort"))
    _require(port.get("protocol", "TCP") == "TCP")
    _require(port["port"] == target["port"] and port["targetPort"] == target["port"])


def _check_container(container, target, inp):
    probes = ("startupProbe", "readinessProbe", "livenessProbe")
    _keys(container, ("name", "image", "imagePullPolicy", "ports", "env", "envFrom", "resources") + probes,
          ("name", "image", "envFrom"))
    _require(container["name"] == target["container"] and container["image"] == _image(target, inp))
    _require(container.get("imagePullPolicy", "Always") in ("Always", "IfNotPresent", "Never"))
    _require(container["envFrom"] == [{"secretRef": {"name": target["env_secret"]}}])
    for port in container.get("ports", []):
        _require(port == {"containerPort": target["port"]})
    for entry in container.get("env", []):
        _keys(entry, ("name", "value"), ("name",))
        _require(all(isinstance(value, str) for value in entry.values()))
    resources = container.get("resources", {})
    _keys(resources, ("requests", "limits"))
    for quantities in resources.values():
        _keys(quantities, ("cpu", "memory", "ephemeral-storage"))
    for probe in (container[name] for name in probes if name in container):
        _keys(probe, ("httpGet", "initialDelaySeconds", "periodSeconds", "timeoutSeconds",
                      "failureThreshold", "successThreshold"), ("httpGet",))
        _keys(probe["httpGet"], ("path", "port"), ("path", "port"))


def _check_deployment(spec, target, inp):
    _keys(spec, ("progressDeadlineSeconds", "replicas", "revisionHistoryLimit", "selector", "strategy",
                 "template"), ("replicas", "selector", "strategy", "template"))
    for name in ("progressDeadlineSeconds", "revisionHistoryLimit"):
        _require(type(spec.get(name, 0)) is int)
    _require(type(spec["replicas"]) is int and spec["replicas"] == 1)
    _require(spec["strategy"] == {"type": "Recreate"})
    _require(spec["selector"] == {"matchLabels": {"app": target["deployment"]}})
    template = spec["template"]
    _keys(template, ("metadata", "spec"), ("metadata", "spec"))
    _keys(template["metadata"], ("labels", "annotations"))
    _check_labels_and_annotations(template["metadata"], target)
    _keys(template["spec"], ("containers",), ("containers",))
    containers = template["spec"]["containers"]
    _require(isinstance(containers, list) and len(containers) == 1)
    _check_container(containers[0], target, inp)


def _check_ingress(spec, target):
    host = target["public_host"]
    backend = {"service": {"name": target["service"], "port": {"number": target["port"]}}}
    _require(spec == {
        "ingressClassName": "nginx",
        "tls": [{"hosts": [host], "secretName": target["tls_secret"]}],
        "rules": [{"host": host, "http": {"paths": [{"path": "/", "pathType": "Prefix", "backend": backend}]}}],
    })


def check_manifests(objects: list, target, inp) -> None:
    """Allowlist: exactly the Service, Deployment and Ingress of the target, in the allowed shape."""
    expected = {("v1", "Service"): "service", ("apps/v1", "Deployment"): "deployment",
                ("networking.k8s.io/v1", "Ingress"): "ingress"}
    try:
        _require(len(objects) == len(expected))
        _require({(o["apiVersion"], o["kind"]) for o in objects} == set(expected))
        for obj in objects:
            top = ("apiVersion", "kind", "metadata", "spec")
            _keys(obj, top, top)
            key = expected[(obj["apiVersion"], obj["kind"])]
            metadata = obj["metadata"]
            _keys(metadata, ("name", "namespace", "labels", "annotations"), ("name", "namespace"))
            _require(metadata["name"] == target[key] and metadata["namespace"] == target["namespace"])
            _check_labels_and_annotations(metadata, target)
            if key == "service":
                _check_service(obj["spec"], target)
            elif key == "deployment":
                _check_deployment(obj["spec"], target, inp)
            else:
                _check_ingress(obj["spec"], target)
    except (KeyError, TypeError, AttributeError):
        raise GuardError("manifest_rejected")


def _parse_documents(text):
    """The concatenated JSON documents that `kubectl annotate -o json` prints."""
    decoder, objects, position = json.JSONDecoder(), [], 0
    while True:
        while position < len(text) and text[position].isspace():
            position += 1
        if position == len(text):
            return objects
        try:
            document, position = decoder.raw_decode(text, position)
        except ValueError:
            raise GuardError("manifest_rejected")
        _require(isinstance(document, dict))
        if document.get("kind") == "List":
            objects.extend(document.get("items") or [])
        else:
            objects.append(document)


def _check_reference(value, directory, root):
    """A file or directory of the source itself; kustomize must have nothing to fetch."""
    _require("//" not in value and not value.startswith("/") and not value.lower().startswith("github.com"))
    path = os.path.realpath(os.path.join(directory, value))
    _require(os.path.exists(path) and os.path.commonpath([path, os.path.realpath(root)]) == os.path.realpath(root))


def _check_kustomization(path, root):
    """Reads a small block-style subset of YAML (the guard has no parser) and refuses all the rest."""
    try:
        with open(path, encoding="utf-8-sig", newline="") as fh:
            text = fh.read().replace("\r\n", "\n")
    except (OSError, UnicodeError):
        raise GuardError("manifest_rejected")
    scalar = r"""(["']?)([A-Za-z0-9._/-]+)\%d"""
    current, seen = None, set()
    for line in text.split("\n"):
        _require(line.isprintable())
        line = re.sub(r"(^|\s)#.*$", "", line).rstrip()
        if not line:
            continue
        top = re.fullmatch(r"([A-Za-z]+):(?: +%s)?" % (scalar % 2), line)
        if top:
            current, value = top.group(1), top.group(3)
            _require(current not in seen)
            seen.add(current)
            if current in SCALAR_KEYS:
                _require(value)
            else:
                _require(current in REFERENCE_KEYS + ("patches", "images") and not value)
            continue
        if current in REFERENCE_KEYS:
            item = re.fullmatch(r" *- +%s" % (scalar % 1), line)
            _require(item)
            _check_reference(item.group(2), os.path.dirname(path), root)
        elif current == "patches":
            item = re.fullmatch(r" *- +path: +%s" % (scalar % 1), line)
            _require(item)
            _check_reference(item.group(2), os.path.dirname(path), root)
        else:
            item = re.fullmatch(r"(?: *- +| +)([A-Za-z]+): +%s" % (scalar % 2), line)
            _require(current == "images" and item and item.group(1) in IMAGE_KEYS)


def render(source_dir, target, inp, operation_key, workdir, kubectl) -> Path:
    """Renders the overlay of the source with the approved digest and checks the result."""
    source = os.path.join(source_dir, "k8s")
    _require(os.path.isdir(source) and not os.path.islink(source))
    for root, dirs, files in os.walk(source):
        _require(not any(os.path.islink(os.path.join(root, name)) for name in dirs + files))

    copy = os.path.join(tempfile.mkdtemp(dir=workdir), "k8s")
    shutil.copytree(source, copy)
    for root, _, files in os.walk(copy):
        for name in files:
            path = Path(root, name)
            path.write_bytes(path.read_bytes().replace(HOST_PLACEHOLDER, target["public_host"].encode()))
    for root, _, files in os.walk(copy):
        for name in files:
            if name.lower() in KUSTOMIZATION_NAMES:
                _check_kustomization(os.path.join(root, name), copy)

    overlay = os.path.join(copy, os.path.relpath(target["overlay"], "k8s"))
    values = {"commit": inp.source_sha, "approval": inp.approval_id, "operation": operation_key}
    lines = ["", "images:",
             "- name: " + json.dumps(SOURCE_IMAGE),
             "  newName: " + json.dumps(target["image_repository"]),
             "  digest: " + json.dumps(inp.image_digest),
             "commonAnnotations:"]
    lines += ["  %s: %s" % (json.dumps(target["annotations"][key]), json.dumps(value))
              for key, value in values.items()]
    try:
        with open(os.path.join(overlay, "kustomization.yaml"), "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    except OSError:
        raise GuardError("manifest_rejected")

    code, text = kubectl(["kustomize", overlay], _local_env())
    _require(code == 0)
    rendered = Path(tempfile.mkdtemp(dir=workdir), "rendered.yaml")
    rendered.write_text(text, encoding="utf-8")
    code, text = kubectl(["annotate", "--local", "-f", str(rendered), RENDER_MARKER + "=true", "-o", "json"],
                         _local_env())
    _require(code == 0)
    objects = _parse_documents(text)
    for obj in objects:
        metadata = obj.get("metadata") if isinstance(obj, dict) else None
        _require(isinstance(metadata, dict) and isinstance(metadata.get("annotations"), dict))
        metadata["annotations"].pop(RENDER_MARKER, None)
        if not metadata["annotations"]:
            del metadata["annotations"]
    check_manifests(objects, target, inp)
    return rendered


# --- cluster -----------------------------------------------------------------

def _clean_env(env):
    """The environment of kubectl: no credential of the job and no default kubeconfig."""
    hidden = ("KUBECONFIG", "CL_RELEASE_KUBECONFIG", "ACTIONS_ID_TOKEN_REQUEST_URL",
              "ACTIONS_ID_TOKEN_REQUEST_TOKEN")
    return {key: value for key, value in env.items() if key not in hidden}


def _local_env():
    return dict(_clean_env(os.environ), KUBECONFIG="/dev/null")


def _kubectl(args, env):
    try:
        done = subprocess.run(["kubectl"] + list(args), env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=600)
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""
    return done.returncode, done.stdout.decode("utf-8", "replace")


@contextmanager
def _cluster(env, target, kubectl):
    """Yields `call(*args) -> (code, stdout)` bound to the release kubeconfig; there is no fallback."""
    try:
        content = base64.b64decode("".join(env.get("CL_RELEASE_KUBECONFIG", "").split()), validate=True)
    except (binascii.Error, ValueError):
        content = b""
    if not content:
        raise GuardError("kubeconfig_missing")
    with tempfile.TemporaryDirectory() as directory:
        path = os.path.join(directory, "kubeconfig")
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as fh:
            fh.write(content)

        def call(*args):
            return kubectl(["--kubeconfig", path, "-n", target["namespace"]] + list(args), _clean_env(env))

        yield call


def _get_deployment(call, target):
    code, text = call("get", "deployment", target["deployment"], "-o", "json")
    if code != 0:
        raise GuardError("kubectl_failed")
    try:
        return json.loads(text)
    except ValueError:
        raise GuardError("kubectl_failed")


def live_digest(deployment: dict, target) -> Optional[str]:
    try:
        metadata = deployment["metadata"]
        if (metadata["namespace"], metadata["name"]) != (target["namespace"], target["deployment"]):
            raise GuardError("live_identity_mismatch")
        images = [c["image"] for c in deployment["spec"]["template"]["spec"]["containers"]
                  if c["name"] == target["container"]]
        if len(images) != 1:
            raise GuardError("live_identity_mismatch")
        return images[0].partition("@")[2] or None
    except (KeyError, TypeError, AttributeError):
        raise GuardError("live_identity_mismatch")


# --- Olympus -----------------------------------------------------------------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _http(method, url, headers, body):
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        try:
            with urllib.request.build_opener(_NoRedirect).open(request, timeout=30) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()
    except http.client.HTTPException:
        raise OSError("broken HTTP answer")


def _parse_object(payload) -> Optional[dict]:
    try:
        value = json.loads(payload.decode("utf-8"))
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _request(send, sleep, method, url, headers, body=None):
    """A network error or 5xx is tried again; returns (status, JSON object or None)."""
    for attempt in range(ATTEMPTS):
        if attempt:
            sleep(RETRY_SECONDS)
        try:
            status, payload = send(method, url, dict(headers, **{"User-Agent": USER_AGENT}), body)
        except OSError:
            continue
        if status < 500:
            return status, _parse_object(payload)
    raise GuardError("olympus_unreachable")


def _post(env, target, send, sleep, path_key, body):
    url = env.get("ACTIONS_ID_TOKEN_REQUEST_URL")
    bearer = env.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN")
    if not url or not bearer:
        raise GuardError("unexpected_response")
    olympus = target["olympus"]
    status, answer = _request(send, sleep, "GET", "%s&audience=%s" % (url, olympus["audience"]),
                              {"Authorization": "Bearer " + bearer})
    token = (answer or {}).get("value")
    if status != 200 or not isinstance(token, str) or not token:
        raise GuardError("unexpected_response")
    return _request(send, sleep, "POST", olympus["base_url"] + olympus[path_key],
                    {"Authorization": "Bearer " + token, "Content-Type": "application/json"},
                    json.dumps(body).encode())


def _raise_refusal(status, body):
    error = (body or {}).get("error")
    code = error.get("code") if isinstance(error, dict) else None
    if status in (404, 409) and isinstance(code, str) and code in REASONS:
        raise GuardError(code)
    raise GuardError("unexpected_response")


def _run_attempt(env):
    try:
        return int(env.get("GITHUB_RUN_ATTEMPT", ""))
    except ValueError:
        raise GuardError("invalid_input")


def claim_body(inp, live, run_id, attempt) -> dict:
    return {"schema_version": 1, "approval_id": inp.approval_id, "target": inp.target,
            "image_digest": inp.image_digest, "source_sha": inp.source_sha, "live_digest": live,
            "workflow_run_id": run_id, "workflow_run_attempt": attempt}


def interpret_claim(status: int, body: Optional[dict], target, inp) -> dict:
    if status != 200:
        _raise_refusal(status, body)
    expected = {"namespace": target["namespace"], "deployment": target["deployment"],
                "image": target["image_repository"], "image_digest": inp.image_digest,
                "source_sha": inp.source_sha, "target": inp.target}
    if (body is None or body.get("status") not in ("claimed", "already_claimed")
            or any(body.get(key) != value for key, value in expected.items())
            # written to GITHUB_OUTPUT, so one line of printable characters only
            or not re.fullmatch(r"[!-~]{1,200}", str(body.get("operation_key") or ""))):
        raise GuardError("unexpected_response")
    return body


def report_body(operation_key, run_id, attempt, state: dict) -> dict:
    succeeded = state.get("health") == "healthy" and not state.get("reason")
    return {"schema_version": 1, "operation_key": operation_key, "workflow_run_id": run_id,
            "workflow_run_attempt": attempt, "outcome": "succeeded" if succeeded else "failed",
            "observed_generation": state.get("generation") or 0, "observed_digest": state.get("digest"),
            "rollout_completed_at": state.get("rollout_completed_at"),
            "health": state.get("health") or "unhealthy",
            "reason": None if succeeded else state.get("reason") or "rollout_failed"}


# --- state shared by the steps of the deploy job -----------------------------

def _state_path(env):
    return os.path.join(env.get("RUNNER_TEMP") or tempfile.gettempdir(), STATE_FILE)


def _read_state(env) -> dict:
    try:
        with open(_state_path(env), encoding="utf-8") as fh:
            state = json.load(fh)
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def _write_state(env, **values):
    state = dict(_read_state(env), **values)
    with open(_state_path(env), "w", encoding="utf-8") as fh:
        json.dump(state, fh)


def _append(path, line):
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")


# --- commands ----------------------------------------------------------------

def _render_command(env, target, inp, operation_key, workdir, kubectl):
    source = env.get("CL_SOURCE_DIR")
    _require(source)
    return render(source, target, inp, operation_key, workdir, kubectl)


def _claim(env, target, kubectl, send, sleep):
    deploying = bool(env.get("OPERATION_KEY"))
    if deploying:
        # first step of the deploy job: nothing of an earlier run may be reported
        Path(_state_path(env)).write_text("{}", encoding="utf-8")
    inp = parse_inputs(env)
    attempt = _run_attempt(env)
    with _cluster(env, target, kubectl) as call:
        live = live_digest(_get_deployment(call, target), target)
    status, answer = _post(env, target, send, sleep, "claim_path",
                           claim_body(inp, live, env.get("GITHUB_RUN_ID", ""), attempt))
    key = interpret_claim(status, answer, target, inp)["operation_key"]
    if deploying and env["OPERATION_KEY"] != key:
        raise GuardError("operation_mismatch")
    # a digest goes to GITHUB_OUTPUT on one line, so nothing but printable characters
    if not re.fullmatch(r"[!-~]{0,200}", live or ""):
        raise GuardError("live_identity_mismatch")
    _append(env.get("GITHUB_OUTPUT"), "operation_key=" + key)
    _append(env.get("GITHUB_OUTPUT"), "live_digest=" + (live or ""))
    print("claim accepted")


def _apply(env, target, kubectl):
    inp = parse_inputs(env)
    if not env.get("OPERATION_KEY"):
        raise GuardError("operation_mismatch")
    with _cluster(env, target, kubectl) as call, tempfile.TemporaryDirectory() as workdir:
        rendered = _render_command(env, target, inp, env["OPERATION_KEY"], workdir, kubectl)
        # the target must still run what the claim saw; an empty value means it ran without a digest
        live = live_digest(_get_deployment(call, target), target) or ""
        if env.get("CLAIMED_LIVE_DIGEST") != live:
            raise GuardError("target_revision_stale")
        if call("apply", "-f", str(rendered))[0] != 0:
            raise GuardError("kubectl_failed")
    print("applied %s" % _image(target, inp))


def _rollout(env, target, kubectl):
    inp = parse_inputs(env)
    with _cluster(env, target, kubectl) as call:
        status = call("rollout", "status", "deployment/" + target["deployment"],
                      "--timeout=" + target["rollout_timeout"])[0]
        if status != 0:
            raise GuardError("rollout_failed")
        deployment = _get_deployment(call, target)
    digest = live_digest(deployment, target)
    generation = deployment["metadata"].get("generation")
    observed = (deployment.get("status") or {}).get("observedGeneration")
    _write_state(env, generation=observed, digest=digest)
    if generation is None or generation != observed:
        raise GuardError("rollout_failed")
    if digest != inp.image_digest:
        raise GuardError("digest_mismatch_after_rollout")
    print("rolled out, generation %d" % observed)


def _health(env, target, send, sleep, clock):
    url = "https://%s%s" % (target["public_host"], target["health_path"])
    for attempt in range(target["health_attempts"]):
        if attempt:
            sleep(target["health_interval_seconds"])
        try:
            status, payload = send("GET", url, {"User-Agent": USER_AGENT}, None)
        except OSError:
            continue
        if status == 200 and (_parse_object(payload) or {}).get("status") == "healthy":
            completed = clock().astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            _write_state(env, health="healthy", rollout_completed_at=completed)
            print("healthy")
            return
    _write_state(env, health="unhealthy")
    raise GuardError("unhealthy")


def _report(env, target, kubectl, send, sleep) -> int:
    state = _read_state(env)
    attempt = _run_attempt(env)
    with _cluster(env, target, kubectl) as call:
        if state.get("generation") is None or state.get("digest") is None:
            try:
                deployment = _get_deployment(call, target)
                digest = live_digest(deployment, target)
                generation = (deployment.get("status") or {}).get("observedGeneration")
                state = dict(state, generation=state.get("generation") or generation,
                             digest=state.get("digest") or digest)
            except GuardError:
                pass  # report what is known
    body = report_body(env.get("OPERATION_KEY", ""), env.get("GITHUB_RUN_ID", ""), attempt, state)
    line = "observed_generation=%d" % body["observed_generation"]
    print(line)
    _append(env.get("GITHUB_STEP_SUMMARY"), line)
    status, answer = _post(env, target, send, sleep, "report_path", body)
    if status != 200 or (answer or {}).get("status") not in ("confirmed", "failed", "duplicate"):
        _raise_refusal(status, answer)
    print("reported outcome=%s" % body["outcome"])
    return 0 if body["outcome"] == "succeeded" else 1


def _utc_now():
    return datetime.datetime.now(datetime.timezone.utc)


def run(argv, env, kubectl=_kubectl, http=_http, sleep=time.sleep, clock=_utc_now) -> int:
    if len(argv) != 1 or argv[0] not in COMMANDS:
        print("usage: guard.py " + "|".join(COMMANDS))
        return 2
    command = argv[0]
    try:
        target = load_target(TARGET_PATH)
        if command == "validate":
            parse_inputs(env)
            print("inputs are valid")
        elif command == "render":
            inp = parse_inputs(env)
            with tempfile.TemporaryDirectory() as workdir:
                _render_command(env, target, inp, "pending", workdir, kubectl)
            print("manifests are accepted")
        elif command == "live":
            with _cluster(env, target, kubectl) as call:
                print("live_digest=%s" % live_digest(_get_deployment(call, target), target))
        elif command == "claim":
            _claim(env, target, kubectl, http, sleep)
        elif command == "apply":
            _apply(env, target, kubectl)
        elif command == "rollout":
            _rollout(env, target, kubectl)
        elif command == "health":
            _health(env, target, http, sleep, clock)
        else:
            return _report(env, target, kubectl, http, sleep)
    except GuardError as error:
        # `report` only reads the state; the deploy job is the one with an operation key
        if command in ("claim", "apply", "rollout", "health") and env.get("OPERATION_KEY"):
            _write_state(env, reason=error.reason)
        print("GUARD DENY reason=%s" % error.reason)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:], dict(os.environ)))
