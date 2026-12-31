#!/usr/bin/env python3
"""Automatic release of the Olympus images (.github/workflows/olympus-release.yml).

  revision  <tfvars>                      print the Olympus revision of the deployed API image
  bump      <tfvars> <manifest> <out>     write the new digests into <tfvars> and the released images to <out>
  guard     <plan.json> <targets>        refuse a plan that does anything but replace those images
"""
import json
import re
import sys
import urllib.request

# The proxy image is third party and is never released from here.
KEYS = tuple(f"olympus_{name}_image" for name in ("api", "orchestrator", "telegram", "backup", "agent"))
REFERENCE = re.compile(r"ghcr\.io/heliospersonal/(olympus-[a-z-]+)@sha256:[0-9a-f]{64}")
# The runner is ephemeral, so Terraform writes these helper files again in every plan.
LOCAL_FILES = ("local_file.headlamp_values[0]", "local_file.ollama_values[0]")


class Refused(Exception):
    pass


def references(manifest):
    images = {}
    for image in manifest["images"]:
        match = REFERENCE.fullmatch(image["reference"])
        if not match or match.group(1) != image["name"]:
            raise Refused(f"bad image reference for {image['name']}")
        images[image["name"]] = image["reference"]
    return images


def bump(tfvars_text, manifest):
    """The new text and {image name: new reference}. Only the digests of known keys change."""
    values = json.loads(tfvars_text)
    images = references(manifest)
    targets = {}
    for key in KEYS:
        old = values.get(key)
        if not old:
            continue
        match = REFERENCE.fullmatch(old)
        if not match or match.group(1) not in images:
            raise Refused(f"{key}: no release image for the deployed reference")
        name = match.group(1)
        targets[name] = images[name]
        tfvars_text = tfvars_text.replace(f'"{old}"', f'"{images[name]}"')
    return tfvars_text, targets


def released(value, targets):
    """`value` with every digest of a released image replaced by the released one.

    Any old digest counts: after a partly applied release the state is ahead of the tfvars file.
    """
    if isinstance(value, dict):
        return {key: released(item, targets) for key, item in value.items()}
    if isinstance(value, list):
        return [released(item, targets) for item in value]
    if isinstance(value, str):
        return REFERENCE.sub(lambda match: targets.get(match.group(1), match.group(0)), value)
    return value


def guard(plan, targets):
    """Addresses that the plan updates. Raises for any change that is not an image replacement."""
    updated, refused = [], []
    for resource in plan.get("resource_changes", []):
        address, change = resource["address"], resource["change"]
        actions = change["actions"]
        moved = change.get("importing") or resource.get("previous_address")
        if not moved:
            if actions in (["no-op"], ["read"]) or (actions == ["create"] and address in LOCAL_FILES):
                continue
            # `object` is what the server answers; everything configured has to match.
            before, after = ({key: item for key, item in (change.get(side) or {}).items() if key != "object"}
                             for side in ("before", "after"))
            if (actions == ["update"] and address.startswith("kubernetes_manifest.olympus[")
                    and before.get("manifest") and released(before, targets) == after):
                updated.append(address)
                continue
        refused.append(f"{address} ({', '.join(actions)})")
    if refused:
        raise Refused("the plan changes more than the Olympus images: " + "; ".join(refused))
    return updated


def revision(reference):
    """The org.opencontainers.image.revision label of a public ghcr.io image."""
    repository, digest = reference.removeprefix("ghcr.io/").split("@")

    def get(url, token=None):
        headers = {"Accept": "application/vnd.oci.image.manifest.v1+json, "
                             "application/vnd.docker.distribution.manifest.v2+json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(url, headers=headers)
        # The blob answers with a redirect to storage, which must not get the registry token.
        opener = urllib.request.build_opener(_DropAuthorization)
        with opener.open(request, timeout=30) as response:
            return json.load(response)

    token = get(f"https://ghcr.io/token?scope=repository:{repository}:pull")["token"]
    base = f"https://ghcr.io/v2/{repository}"
    config = get(f"{base}/manifests/{digest}", token)["config"]["digest"]
    value = get(f"{base}/blobs/{config}", token)["config"]["Labels"]["org.opencontainers.image.revision"]
    if not re.fullmatch(r"[0-9a-f]{40}", value):
        raise Refused("the deployed image has no usable revision label")
    return value


class _DropAuthorization(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        request = super().redirect_request(*args)
        if request is not None:
            request.remove_header("Authorization")
        return request


def main(argv):
    command, args = argv[0], argv[1:]
    if command == "revision":
        with open(args[0]) as fh:
            print(revision(json.load(fh)["olympus_api_image"]))
    elif command == "bump":
        tfvars, manifest, out = args
        with open(tfvars) as fh:
            text = fh.read()
        with open(manifest) as fh:
            text, targets = bump(text, json.load(fh))
        with open(tfvars, "w") as fh:
            fh.write(text)
        with open(out, "w") as fh:
            json.dump(targets, fh)
    elif command == "guard":
        with open(args[0]) as plan, open(args[1]) as targets:
            for address in guard(json.load(plan), json.load(targets)):
                print(f"will update {address}")
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Refused as refused:
        raise SystemExit(f"refused: {refused}")
