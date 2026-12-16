"""Synthetic route switch and rollback rehearsal. Pure functions over fixture state; no live reads or writes."""
import copy
import re
from typing import Optional

import delivery_render

BACKEND = {"resource_group_name": "rg-helios-tfstate", "storage_account_name": "stheliosinfrastate",
           "container_name": "tfstate", "key": "infrastructure-helios.tfstate"}

TARGET = "constant-learning/production"


def route_state(descriptor: dict, revision: int, digest: Optional[str] = None, mode: str = "in-place") -> dict:
    namespace = descriptor["fallback"]["namespace"] if mode == "dedicated-namespace" else descriptor["namespace"]
    return {
        "target": TARGET,
        "namespace": namespace,
        "ingressHost": descriptor["workload"]["host"],
        "deployment": descriptor["workload"]["deployment"],
        "imageDigest": digest,
        "revision": revision,
        "mode": mode,
    }


def render_revision(descriptor: dict, revision: int, mode: str = "in-place") -> dict:
    return {
        "revision": revision,
        "mode": mode,
        "state": route_state(descriptor, revision, None, mode),
        "manifests": delivery_render.render_rbac(descriptor, mode),
    }


def _walk(old, new, path, out):
    if isinstance(old, dict) and isinstance(new, dict):
        for key in set(old) | set(new):
            sub = path + "/" + key if path else key
            if key not in new:
                out.append({"path": sub, "op": "remove", "before": old[key], "after": None})
            elif key not in old:
                out.append({"path": sub, "op": "add", "before": None, "after": new[key]})
            else:
                _walk(old[key], new[key], sub, out)
    elif isinstance(old, list) and isinstance(new, list):
        for i in range(max(len(old), len(new))):
            sub = "%s[%d]" % (path, i)
            if i >= len(new):
                out.append({"path": sub, "op": "remove", "before": old[i], "after": None})
            elif i >= len(old):
                out.append({"path": sub, "op": "add", "before": None, "after": new[i]})
            else:
                _walk(old[i], new[i], sub, out)
    elif old != new or type(old) is not type(new):
        out.append({"path": path, "op": "change", "before": old, "after": new})


def diff_revisions(old: dict, new: dict) -> list:
    out = []
    _walk(old, new, "", out)
    return sorted(out, key=lambda entry: entry["path"])


def _unrolled_switches(journal: list) -> list:
    """Indexes of switch entries not yet rolled back, newest first; one rollback consumes one switch."""
    pending = []
    for index, entry in enumerate(journal):
        if entry["action"] == "switch":
            pending.append(index)
        elif entry["action"] == "rollback":
            for pos in range(len(pending) - 1, -1, -1):
                if journal[pending[pos]]["opKey"] == entry["opKey"]:
                    del pending[pos]
                    break
    return list(reversed(pending))


def switch(state: dict, new_revision: dict, *, scope_proven: bool, plan: dict, allowed: set,
           backend_ok: bool, journal: list) -> dict:
    op_key = "%s:%d" % (state["target"] if state.get("target") else TARGET, new_revision["revision"])
    for index in _unrolled_switches(journal):
        if journal[index]["opKey"] == op_key:
            return {"verdict": "applied", "state": journal[index]["after"], "journal": journal,
                    "prerequisite": None, "reasons": []}
    if not scope_proven:
        return {"verdict": "blocked", "state": state, "journal": journal,
                "prerequisite": "dedicated-namespace", "reasons": ["scope-unproven"]}
    verdict = evaluate_plan(plan, allowed)
    if verdict["verdict"] == "stop" or not backend_ok:
        reasons = list(verdict["reasons"])
        if not backend_ok:
            reasons.append("backend-identity")
        return {"verdict": "blocked", "state": state, "journal": journal,
                "prerequisite": None, "reasons": reasons}
    after = new_revision["state"]
    entry = {"step": len(journal) + 1, "opKey": op_key, "action": "switch", "before": state, "after": after}
    return {"verdict": "applied", "state": after, "journal": list(journal) + [entry],
            "prerequisite": None, "reasons": []}


def rollback(state: dict, journal: list) -> dict:
    pending = _unrolled_switches(journal)
    if not pending:
        raise ValueError("no un-rolled-back switch entry")
    target = journal[pending[0]]
    restored = copy.deepcopy(target["before"])
    entry = {"step": len(journal) + 1, "opKey": target["opKey"], "action": "rollback",
             "before": state, "after": restored}
    return {"state": restored, "journal": list(journal) + [entry]}


def evaluate_plan(plan: dict, allowed: set) -> dict:
    reasons = []
    for rc in plan.get("resource_changes", []):
        address = rc["address"]
        actions = rc["change"]["actions"]
        if address in allowed:
            continue
        if "delete" in actions and "create" in actions:
            reasons.append("unexpected-replacement:" + address)
        elif actions == ["delete"]:
            reasons.append("unexpected-delete:" + address)
        elif set(actions) - {"no-op", "read"}:
            reasons.append("unexpected-change:" + address)
    reasons.sort()
    return {"verdict": "stop" if reasons else "continue", "reasons": reasons}


def _strip_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return "\n".join(re.sub(r"(#|//).*$", "", line) for line in text.splitlines())


def check_backend(provider_tf_text: str) -> bool:
    blocks = re.findall(r'backend\s+"([^"]+)"\s*\{([^{}]*)\}', _strip_comments(provider_tf_text))
    if len(blocks) != 1 or blocks[0][0] != "azurerm":
        return False
    body = {}
    for line in blocks[0][1].splitlines():
        line = line.strip()
        if not line:
            continue
        m = re.fullmatch(r'(\w+)\s*=\s*(?:"([^"]*)"|(true))', line)
        if not m or m.group(1) in body:
            return False
        body[m.group(1)] = m.group(2) if m.group(2) is not None else True
    expected = dict(BACKEND)
    expected["use_azuread_auth"] = True
    return body == expected
