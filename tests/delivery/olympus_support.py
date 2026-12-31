"""Shared helpers of the T11 tests."""
import json
import os
import re

import olympus_render as render

TF_DIR = os.path.join(render.REPO_ROOT, "terraform")
FIXTURES = os.path.join(render.REPO_ROOT, "tests", "delivery", "fixtures")


def objects(overrides=None):
    return render.by_key(render.render_all(overrides=overrides))


def telegram_on():
    env = [
        {"name": "OLYMPUS_TELEGRAM_BOT_USERNAME", "value": "example_olympus_bot"},
        {"name": "OLYMPUS_OWNER_CHANNEL_KEY",
         "valueFrom": {"secretKeyRef": {"name": "olympus-telegram", "key": "owner-channel-key"}}},
    ]
    return {"telegram_bot_username": "example_olympus_bot", "telegram_replicas": 1,
            "api_telegram_env_json": json.dumps(env)}


def observation_off():
    return {"openobserve_url": "", "orchestrator_openobserve_env_json": "[]"}


def read(*parts):
    with open(os.path.join(render.REPO_ROOT, *parts), encoding="utf-8") as fh:
        return fh.read()


def source(path):
    """A file of the pinned Olympus checkout. A missing checkout or file fails the test."""
    root = os.environ.get("OLYMPUS_SOURCE")
    if not root or not os.path.isabs(root):
        raise AssertionError("set OLYMPUS_SOURCE to the absolute path of the pinned Olympus checkout")
    with open(os.path.join(root, path), encoding="utf-8") as fh:
        return fh.read()


def fixture_object(name):
    return render.render_file(os.path.join(FIXTURES, name), render.load_vars())


def pod_spec(obj):
    if obj["kind"] == "Pod":
        return obj["spec"]
    if obj["kind"] == "CronJob":
        return obj["spec"]["jobTemplate"]["spec"]["template"]["spec"]
    return obj["spec"]["template"]["spec"]


def pod_labels(obj):
    if obj["kind"] == "CronJob":
        return obj["spec"]["jobTemplate"]["spec"]["template"]["metadata"]["labels"]
    return obj["spec"]["template"]["metadata"]["labels"]


def workloads(objs):
    return {k: v for k, v in objs.items() if v["kind"] in ("Deployment", "CronJob")}


def containers(spec):
    return spec.get("initContainers", []) + spec["containers"]


def env_of(container, objs, namespace="olympus"):
    """name -> ("value", text) or ("secret", "secret/key"); ConfigMap references are resolved."""
    resolved = {}
    for entry in container.get("env", []):
        name = entry["name"]
        if name in resolved:
            raise AssertionError("duplicate env %s" % name)
        ref = entry.get("valueFrom")
        if ref is None:
            resolved[name] = ("value", entry["value"])
        elif "configMapKeyRef" in ref:
            key = ref["configMapKeyRef"]
            data = objs["ConfigMap/%s/%s" % (namespace, key["name"])]["data"]
            resolved[name] = ("value", data[key["key"]])
        else:
            key = ref["secretKeyRef"]
            resolved[name] = ("secret", "%s/%s" % (key["name"], key["key"]))
    if container.get("envFrom"):
        raise AssertionError("envFrom hides the resolved names")
    return resolved


def secret_refs(node):
    found = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "secretKeyRef":
                found.append((value["name"], value["key"]))
            found.extend(secret_refs(value))
    elif isinstance(node, list):
        for value in node:
            found.extend(secret_refs(value))
    return found


def quantity(text):
    match = re.match(r"^(\d+)(m|Ki|Mi|Gi)?$", str(text))
    scale = {None: 1, "m": 0.001, "Ki": 2 ** 10, "Mi": 2 ** 20, "Gi": 2 ** 30}
    return int(match.group(1)) * scale[match.group(2)]


def tf_blocks(text, kind):
    """Top level blocks of one type: header -> body."""
    blocks = {}
    for match in re.finditer(r'(?m)^%s((?: "[^"]+")*) \{\n(.*?)^\}' % kind, text, re.S):
        blocks[" ".join(re.findall(r'"([^"]+)"', match.group(1)))] = match.group(2)
    return blocks
