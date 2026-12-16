"""Backup and restore proof for the OpenObserve fixture (Contract 8, AC-05).

Starts the pinned single-node OpenObserve image as container A, ingests ten fixture
records and one dashboard, takes a cold backup of /data, restores the backup into a
fresh container B and checks that only the fixture data and metadata survive.

The procedure runs once per test process. Each test asserts one part of its result.
"""
import base64
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
import uuid

from docker_gate import require_docker

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))

with open(os.path.join(TESTS_DIR, "pins.json"), encoding="utf-8") as fh:
    IMAGE = json.load(fh)["openobserve"]["image"]

with open(os.path.join(TESTS_DIR, "fixtures", "openobserve-criteria.json"), encoding="utf-8") as fh:
    RTO_SECONDS = json.load(fh)["restore"]["rtoSeconds"]

FIXTURE_LOGS = os.path.join(TESTS_DIR, "fixtures", "openobserve_logs.json")
FIXTURE_EMAIL = "fixture@example.test"
STREAM = "fixture_logs"
DASHBOARD_TITLE = "fixture-dashboard"
DASHBOARD_BODY = {
    "title": "fixture-dashboard",
    "description": "",
    "version": 5,
    "tabs": [{"tabId": "default", "name": "Default", "panels": []}],
    "variables": {"list": []},
    "defaultDatetimeDuration": {"type": "relative", "relativeTimePeriod": "15m"},
}
EXPECTED_RECORDS = 10
HEALTH_TIMEOUT_SECONDS = 60
COUNT_TIMEOUT_SECONDS = 60
DOCKER_WAIT_TIMEOUT_SECONDS = 120
SANITY_BOUND_SECONDS = 300
# 24 * 365 * 20 hours (20 years): the fixed Contract 7 timestamps are from 2026-01-01 and
# must stay inside the ingest window for years, not only until 2027-01-01.
INGEST_ALLOWED_UPTO_HOURS = 24 * 365 * 20
# Search window that covers the fixture timestamps (2026-01-01T00:00:00Z plus 9 s).
SEARCH_START_US = 1767139200000000
SEARCH_END_US = 1767312000000000
COUNT_SQL = 'SELECT count(*) AS c FROM "%s"' % STREAM
ALL_SQL = 'SELECT * FROM "%s"' % STREAM

_CACHE = {}


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _docker(args, env=None, check=True, timeout=DOCKER_WAIT_TIMEOUT_SECONDS):
    """Run docker with argv only. The password travels through env, never argv."""
    proc = subprocess.run(["docker"] + args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env=env, timeout=timeout)
    if check and proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        raise AssertionError("docker %s exited %d: %s"
                             % (args[0], proc.returncode, detail[-1] if detail else "no output"))
    return proc


class _Api(object):
    """Minimal HTTP client for one OpenObserve container, stdlib urllib only."""

    def __init__(self, port, password):
        self.base = "http://127.0.0.1:%d" % port
        token = base64.b64encode(("%s:%s" % (FIXTURE_EMAIL, password)).encode("utf-8"))
        self.auth = "Basic " + token.decode("ascii")

    def request(self, method, path, payload=None, auth=True, timeout=30):
        headers = {}
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if auth:
            headers["Authorization"] = self.auth
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8", "replace")


def _wait_healthy(port, timeout):
    api = _Api(port, "")
    deadline = time.monotonic() + timeout
    last = "no response"
    while True:
        try:
            status, body = api.request("GET", "/healthz", auth=False, timeout=5)
            if status == 200:
                return
            last = "HTTP %d: %s" % (status, body[:200])
        except (urllib.error.URLError, OSError) as exc:
            last = str(exc)
        if time.monotonic() >= deadline:
            raise AssertionError("GET /healthz was not 200 within %d s; last: %s" % (timeout, last))
        time.sleep(1)


def _search_payload(sql):
    return {"query": {"sql": sql, "start_time": SEARCH_START_US,
                      "end_time": SEARCH_END_US, "from": 0, "size": 100}}


def _poll_count(api, timeout):
    deadline = time.monotonic() + timeout
    last = "no response"
    while True:
        status, body = api.request("POST", "/api/default/_search?type=logs",
                                   _search_payload(COUNT_SQL))
        if status == 200:
            hits = json.loads(body).get("hits", [])
            count = hits[0].get("c") if hits else None
            if count == EXPECTED_RECORDS:
                return count
            last = "HTTP 200, c=%r" % (count,)
        else:
            last = "HTTP %d: %s" % (status, body)
        if time.monotonic() >= deadline:
            raise AssertionError("count(*) of %s did not reach %d within %d s; last: %s"
                                 % (STREAM, EXPECTED_RECORDS, timeout, last))
        time.sleep(2)


def _run_procedure(register_cleanup):
    """Contract 8 steps 1-8. register_cleanup(fn, *args) runs fn at class teardown."""
    with open(FIXTURE_LOGS, encoding="utf-8") as fh:
        records = json.load(fh)

    # Two adjustments needed by OpenObserve v1.1.2, both kept out of the output:
    # - token_urlsafe alone can miss the root-password complexity rule (upper, lower,
    #   digit, special) and the container then refuses to start; the fixed suffix
    #   guarantees each class, the random part keeps it per run.
    # - the fixture timestamps are fixed (Contract 7, 2026-01-01), and v1.1.2 discards
    #   data older than ZO_INGEST_ALLOWED_UPTO hours (default 5); see INGEST_ALLOWED_UPTO_HOURS.
    password = secrets.token_urlsafe(16) + "Aa1!"
    env = dict(os.environ)
    env["ZO_ROOT_USER_PASSWORD"] = password

    tag = uuid.uuid4().hex[:8]
    name_a = "fixture-oo-a-" + tag
    name_b = "fixture-oo-b-" + tag
    vol_a = "fixture-oo-data-a-" + tag
    vol_b = "fixture-oo-data-b-" + tag

    tmp_dir = tempfile.mkdtemp(prefix="oo-restore-")
    register_cleanup(shutil.rmtree, tmp_dir, True)
    backup_dir = os.path.join(tmp_dir, "data")
    os.mkdir(backup_dir)

    def container_args(verb, name, volume, port):
        # Both fixture containers run as 0:0: docker cp keeps the host uid of the
        # copied files, and the image's UID 10000 could not write them.
        return [verb] + (["-d"] if verb == "run" else []) + [
            "--name", name, "--user", "0:0",
            "-p", "127.0.0.1:%d:5080" % port, "-v", volume + ":/data",
            "-e", "ZO_ROOT_USER_EMAIL=" + FIXTURE_EMAIL,
            "-e", "ZO_ROOT_USER_PASSWORD",
            "-e", "ZO_DATA_DIR=/data", "-e", "ZO_TELEMETRY=false",
            "-e", "ZO_INGEST_ALLOWED_UPTO=%d" % INGEST_ALLOWED_UPTO_HOURS, IMAGE]

    # Cleanups run last-registered-first: containers go before their volumes.
    register_cleanup(_docker, ["volume", "rm", "-f", vol_b], None, False)
    register_cleanup(_docker, ["rm", "-f", "-v", name_b], None, False)
    register_cleanup(_docker, ["volume", "rm", "-f", vol_a], None, False)
    register_cleanup(_docker, ["rm", "-f", "-v", name_a], None, False)

    _docker(["pull", IMAGE], timeout=900)

    # Step 1: container A, free loopback port, healthz within 60 s.
    port_a = _free_port()
    _docker(container_args("run", name_a, vol_a, port_a), env=env)
    _wait_healthy(port_a, HEALTH_TIMEOUT_SECONDS)
    api_a = _Api(port_a, password)

    # Step 2: ingest the fixture records and create the dashboard.
    status, body = api_a.request("POST", "/api/default/%s/_json" % STREAM, records)
    if status != 200:
        raise AssertionError("ingest rejected: HTTP %d: %s" % (status, body))
    status, body = api_a.request("POST", "/api/default/dashboards", DASHBOARD_BODY)
    if status != 200:
        raise AssertionError("dashboard create rejected: HTTP %d: %s" % (status, body))

    # Step 3: count reaches 10 within 60 s.
    _poll_count(api_a, COUNT_TIMEOUT_SECONDS)

    # Step 4: cold backup of /data, then remove container A and its volume.
    t0 = time.monotonic()
    _docker(["stop", name_a])
    _docker(["cp", name_a + ":/data/.", backup_dir])
    backup_seconds = time.monotonic() - t0
    _docker(["rm", "-f", "-v", name_a])
    _docker(["volume", "rm", "-f", vol_a])

    # Step 5: container B, backup copied into /data before start, healthz within 60 s.
    t1 = time.monotonic()
    port_b = _free_port()
    _docker(container_args("create", name_b, vol_b, port_b), env=env)
    _docker(["cp", backup_dir + "/.", name_b + ":/data"])
    _docker(["start", name_b])
    _wait_healthy(port_b, HEALTH_TIMEOUT_SECONDS)
    restore_seconds = time.monotonic() - t1
    api_b = _Api(port_b, password)

    # Step 6 observations: the tests assert on these values.
    status, body = api_b.request("POST", "/api/default/_search?type=logs",
                                 _search_payload(COUNT_SQL))
    if status != 200:
        raise AssertionError("count query on restored container rejected: HTTP %d: %s"
                             % (status, body))
    hits = json.loads(body).get("hits", [])
    count = hits[0].get("c") if hits else None

    status, body = api_b.request("POST", "/api/default/_search?type=logs",
                                 _search_payload(ALL_SQL))
    if status != 200:
        raise AssertionError("record query on restored container rejected: HTTP %d: %s"
                             % (status, body))
    records_b = json.loads(body).get("hits", [])

    status, body = api_b.request("GET", "/api/default/dashboards")
    if status != 200:
        raise AssertionError("GET dashboards rejected: HTTP %d: %s" % (status, body))
    dashboard_titles = [d.get("title") for d in json.loads(body).get("dashboards", [])]

    status, body = api_b.request("GET", "/api/default/streams?type=logs")
    if status != 200:
        raise AssertionError("GET streams rejected: HTTP %d: %s" % (status, body))
    stream_names = [s.get("name") for s in json.loads(body).get("list", [])]

    return {
        "count": count,
        "records": records_b,
        "dashboard_titles": dashboard_titles,
        "stream_names": stream_names,
        "backup_seconds": backup_seconds,
        "restore_seconds": restore_seconds,
    }


def _restore_once(test_case):
    if "result" not in _CACHE and "error" not in _CACHE:
        try:
            _CACHE["result"] = _run_procedure(test_case.addClassCleanup)
        except Exception as exc:
            _CACHE["error"] = exc
    if "error" in _CACHE:
        raise _CACHE["error"]
    return _CACHE["result"]


class OpenObserveRestoreTests(unittest.TestCase):

    def setUp(self):
        require_docker(self)
        self.result = _restore_once(self)

    def test_restore_returns_ten_fixture_records(self):
        self.assertEqual(self.result["count"], EXPECTED_RECORDS)
        records = sorted(self.result["records"], key=lambda r: r.get("_timestamp"))
        self.assertEqual(len(records), EXPECTED_RECORDS)
        self.assertEqual([r.get("source") for r in records], ["fixture"] * EXPECTED_RECORDS)
        with open(FIXTURE_LOGS, encoding="utf-8") as fh:
            fixture = json.load(fh)
        self.assertEqual([r.get("msg") for r in records], [f.get("msg") for f in fixture])
        self.assertEqual([r.get("_timestamp") for r in records], [f.get("_timestamp") for f in fixture])

    def test_restore_returns_fixture_dashboard(self):
        self.assertEqual(self.result["dashboard_titles"].count(DASHBOARD_TITLE), 1)

    def test_restore_has_only_fixture_stream(self):
        self.assertEqual(sorted(self.result["stream_names"]), [STREAM])

    def test_restore_within_rto(self):
        total = self.result["backup_seconds"] + self.result["restore_seconds"]
        print("\nopenobserve restore timing: backup %.1f s, restore %.1f s, total %.1f s"
              % (self.result["backup_seconds"], self.result["restore_seconds"], total),
              file=sys.stderr)
        self.assertLessEqual(total, RTO_SECONDS,
                             "backup plus restore took %.1f s, above rtoSeconds %d"
                             % (total, RTO_SECONDS))
        self.assertLessEqual(total, SANITY_BOUND_SECONDS,
                             "backup plus restore took %.1f s, above the %d s sanity bound"
                             % (total, SANITY_BOUND_SECONDS))


if __name__ == "__main__":
    unittest.main()
