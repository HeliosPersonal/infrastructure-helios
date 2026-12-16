"""Availability gates for tests that need Docker or Helm.

A missing tool is a reported skip by default. With DELIVERY_REQUIRE_DOCKER=1 or
DELIVERY_REQUIRE_HELM=1 the same condition fails the test instead, which is how
CI and the final verification set run.
"""
import functools
import os
import subprocess

PROBE_TIMEOUT_SECONDS = 10


def _probe(argv):
    """Return (True, "") when argv exits 0 within the timeout, else (False, reason)."""
    try:
        proc = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=PROBE_TIMEOUT_SECONDS)
    except FileNotFoundError:
        return False, "%s not found on PATH" % argv[0]
    except subprocess.TimeoutExpired:
        return False, "`%s` did not finish within %d s" % (" ".join(argv), PROBE_TIMEOUT_SECONDS)
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        last = detail[-1] if detail else "no output"
        return False, "`%s` exited %d: %s" % (" ".join(argv), proc.returncode, last)
    return True, ""


@functools.lru_cache(maxsize=None)
def _docker_status():
    return _probe(["docker", "info"])


@functools.lru_cache(maxsize=None)
def _helm_status():
    return _probe(["helm", "version"])


def docker_available():
    """True when `docker info` exits 0 within 10 seconds."""
    return _docker_status()[0]


def require_docker(test_case):
    ok, reason = _docker_status()
    if ok:
        return
    if os.environ.get("DELIVERY_REQUIRE_DOCKER") == "1":
        test_case.fail("docker-unavailable: %s" % reason)
    test_case.skipTest("SKIP docker-unavailable: %s" % reason)


def require_helm(test_case):
    ok, reason = _helm_status()
    if ok:
        return
    if os.environ.get("DELIVERY_REQUIRE_HELM") == "1":
        test_case.fail("helm-unavailable: %s" % reason)
    test_case.skipTest("SKIP helm-unavailable: %s" % reason)
