"""Fixture renderer for project-scoped delivery permissions (standard library only)."""
import json

SCHEMA = "helios.delivery-target/v1"
REQUIRED_KEYS = (
    "schema", "fixtureOnly", "project", "environment", "cluster", "namespace", "workload", "secrets",
    "scope", "infisical", "identity", "approval", "fallback", "neighbors",
)
RBAC = "rbac.authorization.k8s.io"
LABELS = {"app.kubernetes.io/managed-by": "helios-delivery-fixture"}


def load_descriptor(path):
    with open(path) as fh:
        descriptor = json.load(fh)
    if descriptor.get("schema") != SCHEMA:
        raise ValueError("unsupported schema")
    if descriptor.get("fixtureOnly") is not True:
        raise ValueError("descriptor is not fixtureOnly")
    missing = [key for key in REQUIRED_KEYS if key not in descriptor]
    if missing:
        raise ValueError("missing keys: %s" % ", ".join(missing))
    return descriptor
