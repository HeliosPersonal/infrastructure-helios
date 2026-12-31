"""Offline renderer of the Olympus object templates (constant-learning-poc T11). Stdlib only.

It mirrors ``local.olympus_vars`` in terraform/olympus.tf: strings are JSON escaped, numbers and
``k8s_api_peers_json`` are inserted as they are, and the elements of an ``*_env_json`` array are
appended to the ``env`` list of the template that names it (nothing for ``[]``).
"""
import glob
import json
import os
import re

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TEMPLATE_DIR = os.path.join(REPO_ROOT, "terraform", "olympus")
VARS_PATH = "tests/delivery/fixtures/olympus-vars.json"
PLACEHOLDER = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")

SECRET_REFS = {
    "olympus-secrets": {
        "database-url", "migrator-database-url", "oidc-client-secret", "cf-access-aud",
        "agent-token-key", "github-webhook-secret", "github-app-id", "github-app-private-key",
        "github-pins", "owner-claim-subject", "openobserve-auth",
    },
    "olympus-backup": {"database-url", "age-recipient", "azure-sas-url"},
    "olympus-telegram": {"bot-token", "owner-channel-key"},
}


def load_vars(vars_path=VARS_PATH):
    with open(os.path.join(REPO_ROOT, vars_path), encoding="utf-8") as fh:
        return json.load(fh)


def encode(name, value):
    if name.endswith("_env_json"):
        elements = json.dumps(json.loads(value))[1:-1]
        return "," + elements if elements else ""
    if name.endswith("_json") or not isinstance(value, str):
        return str(value)
    return json.dumps(value)[1:-1]


def render_file(path, variables):
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    return json.loads(PLACEHOLDER.sub(lambda m: encode(m.group(1), variables[m.group(1)]), text))


def template_paths():
    return sorted(glob.glob(os.path.join(TEMPLATE_DIR, "*.json.tftpl")))


def render_all(vars_path=VARS_PATH, overrides=None):
    variables = dict(load_vars(vars_path), **(overrides or {}))
    paths = template_paths()
    if not paths:
        raise AssertionError("no templates in %s" % TEMPLATE_DIR)
    return [render_file(path, variables) for path in paths]


def by_key(objects):
    keyed = {}
    for obj in objects:
        meta = obj["metadata"]
        key = "%s/%s/%s" % (obj["kind"], meta.get("namespace", ""), meta["name"])
        if key in keyed:
            raise AssertionError("duplicate object %s" % key)
        keyed[key] = obj
    return keyed
