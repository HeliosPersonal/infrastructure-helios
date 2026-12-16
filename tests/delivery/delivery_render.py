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


def _meta(name, namespace=None, extra_labels=None):
    labels = dict(LABELS)
    if extra_labels:
        labels.update(extra_labels)
    meta = {"name": name, "labels": labels}
    if namespace is not None:
        meta["namespace"] = namespace
    return meta


def _rule(group, resource, names, verbs):
    rule = {"apiGroups": [group], "resources": [resource], "verbs": list(verbs)}
    if names is not None:
        rule["resourceNames"] = list(names)
    return rule


def _binding(kind, role_kind, name, namespace, subject_namespace):
    return {
        "apiVersion": RBAC + "/v1",
        "kind": kind,
        "metadata": _meta(name, namespace),
        "roleRef": {"apiGroup": RBAC, "kind": role_kind, "name": name},
        "subjects": [{"kind": "ServiceAccount", "name": "constant-learning-deployer",
                      "namespace": subject_namespace}],
    }


def render_rbac(descriptor, mode="in-place"):
    identity = descriptor["identity"]
    sa_name = identity["name"]
    workload = descriptor["workload"]
    owned = descriptor["secrets"]["owned"]
    shared = descriptor["secrets"]["sharedReadOnly"]

    if mode == "in-place":
        namespace = descriptor["namespace"]
        dep = [workload["deployment"]]
        rules = [
            _rule("apps", "deployments", dep, ["get", "list", "watch", "patch", "update"]),
            _rule("apps", "deployments/status", dep, ["get"]),
            _rule("", "services", [workload["service"]], ["get", "patch", "update"]),
            _rule("networking.k8s.io", "ingresses", [workload["ingress"]], ["get", "patch", "update"]),
            _rule("", "secrets", owned, ["get", "patch", "update"]),
            _rule("", "secrets", shared, ["get"]),
        ]
        cluster_name = sa_name + "-namespace"
        return [
            {"apiVersion": "v1", "kind": "ServiceAccount", "metadata": _meta(sa_name, namespace)},
            {"apiVersion": RBAC + "/v1", "kind": "Role", "metadata": _meta(sa_name, namespace), "rules": rules},
            _binding("RoleBinding", "Role", sa_name, namespace, namespace),
            {"apiVersion": RBAC + "/v1", "kind": "ClusterRole", "metadata": _meta(cluster_name),
             "rules": [_rule("", "namespaces", [namespace], ["get"])]},
            _binding("ClusterRoleBinding", "ClusterRole", cluster_name, None, namespace),
        ]

    if mode == "dedicated-namespace":
        namespace = descriptor["fallback"]["namespace"]
        verbs = ["get", "list", "watch", "create", "patch", "update"]
        rules = [
            _rule("apps", "deployments", None, verbs),
            _rule("", "services", None, verbs),
            _rule("networking.k8s.io", "ingresses", None, verbs),
            _rule("", "secrets", None, verbs),
            _rule("", "pods", None, verbs),
            _rule("", "pods/log", None, ["get"]),
        ]
        return [
            {"apiVersion": "v1", "kind": "Namespace",
             "metadata": _meta(namespace, None, {"olympus.dev/project": descriptor["project"]["slug"]})},
            {"apiVersion": "v1", "kind": "ServiceAccount", "metadata": _meta(sa_name, namespace)},
            {"apiVersion": RBAC + "/v1", "kind": "Role", "metadata": _meta(sa_name, namespace), "rules": rules},
            _binding("RoleBinding", "Role", sa_name, namespace, namespace),
        ]

    raise ValueError("unknown mode: %s" % mode)


def scope_provable(descriptor):
    return descriptor["scope"]["inPlaceProvable"]


def _rule_matches(rule, verb, group, resource, name):
    if verb not in rule.get("verbs", []):
        return False
    if group not in rule.get("apiGroups", []):
        return False
    if resource not in rule.get("resources", []):
        return False
    names = rule.get("resourceNames")
    return not names or name in names


def can(manifests, subject, verb, group, resource, name, namespace):
    by_key = {(m["kind"], m["metadata"]["name"], m["metadata"].get("namespace")): m for m in manifests}
    for binding in manifests:
        kind = binding["kind"]
        if kind not in ("RoleBinding", "ClusterRoleBinding"):
            continue
        if subject not in binding.get("subjects", []):
            continue
        binding_ns = binding["metadata"].get("namespace")
        if kind == "RoleBinding" and binding_ns != namespace:
            continue
        ref = binding["roleRef"]
        if ref["kind"] == "Role":
            role = by_key.get(("Role", ref["name"], binding_ns))
        else:
            role = by_key.get(("ClusterRole", ref["name"], None))
        if role is None:
            continue
        if any(_rule_matches(r, verb, group, resource, name) for r in role.get("rules", [])):
            return True
    return False


def authorize_deploy(descriptor, request, approvals, now):
    if request.get("identity") != descriptor["identity"]:
        return {"allowed": False, "reason": "identity-not-allowed"}
    matching = [a for a in approvals if a.get("target") == request.get("target")]
    if not matching:
        return {"allowed": False, "reason": "no-approval"}
    approval = max(matching, key=lambda a: a["approvedAt"])
    if approval["imageDigest"] != request.get("imageDigest"):
        return {"allowed": False, "reason": "digest-mismatch"}
    if approval["sourceSha"] != request.get("sourceSha"):
        return {"allowed": False, "reason": "sha-mismatch"}
    if approval["consumed"]:
        return {"allowed": False, "reason": "consumed"}
    age = now - approval["approvedAt"]
    if not 0 <= age <= descriptor["approval"]["freshSeconds"]:
        return {"allowed": False, "reason": "stale"}
    return {"allowed": True, "reason": "ok"}
