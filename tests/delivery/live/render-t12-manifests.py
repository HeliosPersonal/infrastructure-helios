#!/usr/bin/env python3
"""Render the T12 first-install manifests to local files for owner review."""

import argparse
import json
from pathlib import Path
import re
import sys

DELIVERY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DELIVERY))
import olympus_render as render


def pinned_image(parser, image, name):
    if not re.fullmatch(rf"ghcr\.io/[a-z0-9._-]+/{name}@sha256:[0-9a-f]{{64}}", image):
        parser.error(f"--{name.removeprefix('olympus-')}-image requires a digest-pinned {name} image from GHCR")
    return image


def render_manifests(api_image, backup_image):
    cronjob = render.render_file(
        Path(render.TEMPLATE_DIR) / "46-backup-cronjob.json.tftpl",
        {"backup_image": backup_image, "backup_suspended_json": "true"},
    )
    job_spec = cronjob["spec"]["jobTemplate"]["spec"]
    container = job_spec["template"]["spec"]["containers"][0]
    container["args"] = ["--bootstrap"]
    container["env"] = [entry for entry in container["env"]
                        if entry["name"] != "OLYMPUS_BACKUP_REQUIRE_AZURE"]
    container["env"].append({"name": "OLYMPUS_BACKUP_REQUIRE_AZURE", "value": "1"})
    bootstrap = {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {
            "name": "olympus-backup-bootstrap",
            "namespace": cronjob["metadata"]["namespace"],
        },
        "spec": job_spec,
    }

    fixtures = DELIVERY / "fixtures"
    images = {"api_image": api_image}
    migrate = render.render_file(fixtures / "olympus-migrate-job.json.tftpl", images)
    migrate["metadata"]["name"] = "olympus-migrate-first"
    admin = render.render_file(fixtures / "olympus-admin-pod.json.tftpl", images)
    return {
        "backup-bootstrap.yaml": bootstrap,
        "migrate-first.yaml": migrate,
        "admin-register.json": admin,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-image", required=True)
    parser.add_argument("--backup-image", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    api_image = pinned_image(parser, args.api_image, "olympus-api")
    backup_image = pinned_image(parser, args.backup_image, "olympus-backup")
    manifests = render_manifests(api_image, backup_image)
    args.output.mkdir(parents=True, exist_ok=True)
    if any((args.output / name).exists() for name in manifests):
        parser.error("output manifests already exist; use a fresh output directory")
    for name, manifest in manifests.items():
        with (args.output / name).open("x", encoding="utf-8") as output:
            json.dump(manifest, output, indent=2)
            output.write("\n")


if __name__ == "__main__":
    main()
