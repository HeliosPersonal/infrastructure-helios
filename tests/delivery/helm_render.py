"""Pinned Helm render of the OpenObserve chart, and a regex splitter for its output.

The chart version, repository and chart name come from pins.json. No YAML library is
used: callers inspect the rendered text with regexes.
"""
import json
import os
import re
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
PINS_PATH = os.path.join(HERE, "pins.json")
NAMESPACE = "monitoring"
RELEASE = "openobserve"
DOC_SEPARATOR = re.compile(r"(?m)^---[ \t]*$")
KIND = re.compile(r"(?m)^kind:[ \t]*(\S+)")
NAME = re.compile(r'(?m)^  name:[ \t]*"?([^"\s]+)"?[ \t]*$')


def _pins():
    with open(PINS_PATH) as fh:
        return json.load(fh)["openobserve"]


def render_openobserve(values_path):
    """Return the stdout of `helm template` for the pinned chart; raise on non-zero exit."""
    pins = _pins()
    argv = [
        "helm", "template", RELEASE, pins["chartName"],
        "--repo", pins["repo"],
        "--version", pins["chart"],
        "--namespace", NAMESPACE,
        "-f", values_path,
    ]
    proc = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        raise RuntimeError("helm template exited %d: %s" % (
            proc.returncode, proc.stderr.decode("utf-8", "replace").strip()))
    return proc.stdout.decode("utf-8")


def split_docs(text):
    """Split a multi-document YAML stream into {"kind", "name", "text"} dicts.

    kind is taken from the first top-level `kind:` line and name from the first
    `  name:` line (two-space indent, i.e. metadata.name). Either is None when absent.
    """
    docs = []
    for chunk in DOC_SEPARATOR.split(text):
        body = chunk.strip("\n")
        if not body.strip():
            continue
        kind = KIND.search(body)
        name = NAME.search(body)
        docs.append({
            "kind": kind.group(1) if kind else None,
            "name": name.group(1) if name else None,
            "text": body,
        })
    return docs
