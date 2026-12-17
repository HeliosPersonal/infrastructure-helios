"""Runtime proof of the Alloy fan-out (AC-06) against the pinned grafana/alloy:v1.22.0 container.

The container talks only to two MockOtlp servers on the host: the incumbent (no credentials
checked) and the candidate (expects the sentinel password). One container serves the whole
class; every test uses its own marker names and count deltas, and sets the candidate back to
mode "ok" first.
"""
import base64
import http.client
import json
import os
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request
import uuid

from docker_gate import require_docker
from mock_otlp import MockOtlp
import tftpl

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(TESTS_DIR))
HARNESS_PATH = os.path.join(TESTS_DIR, "fixtures", "alloy-harness.alloy.tftpl")
FANOUT_PATH = os.path.join(REPO_ROOT, "terraform", "values", "alloy-fanout.alloy.tftpl")
IMAGE = "grafana/alloy:v1.22.0"
USER = "fixture"
LABELED = "platform"
FOREIGN = "constant-learning"
SIGNALS = ("traces", "metrics", "logs")

INCUMBENT_BUDGET = 5.0      # incumbent delivery, every case
CANDIDATE_BUDGET = 10.0     # eligible delivery to the candidate
DENY_GRACE = 5.0            # after the incumbent has a denied signal, wait this long before judging
RECOVERY_BUDGET = 20.0      # delivery after the candidate recovers from an outage
READY_TIMEOUT = 60.0
DOCKER_TIMEOUT = 120.0


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _scrub(text, sentinel):
    return text.replace(sentinel, "<redacted>")


def render_config(incumbent_port, candidate_port):
    harness = tftpl.render(HARNESS_PATH, {
        "incumbent_url": "http://host.docker.internal:%d" % incumbent_port,
        "otlp_encoding": "json",
    })
    fanout = tftpl.render(FANOUT_PATH, {
        "openobserve_url": "http://host.docker.internal:%d" % candidate_port,
        "openobserve_org": "default",
        "candidate_scope_regex": "^(platform)$",
        "retry_max_elapsed": "10s",
        "queue_size": "1000",
        "otlp_encoding": "json",
    })
    return harness + "\n" + fanout


def _resource(scope):
    attrs = [{"key": "service.name", "value": {"stringValue": "alloy-fanout-test"}}]
    if scope is not None:
        value = scope if isinstance(scope, dict) else {"stringValue": scope}
        attrs.append({"key": "olympus.scope", "value": value})
    return {"attributes": attrs}


def _span(trace_id, span_id, name, parent=None):
    now = str(time.time_ns())
    span = {"traceId": trace_id, "spanId": span_id, "name": name, "kind": 1,
            "startTimeUnixNano": now, "endTimeUnixNano": now}
    if parent:
        span["parentSpanId"] = parent
    return span


def _payload(signal, scope, name):
    """One OTLP/JSON body for the signal and the number of records it carries."""
    now = str(time.time_ns())
    if signal == "traces":
        span = _span(secrets.token_hex(16), secrets.token_hex(8), name)
        body = {"resourceSpans": [{"resource": _resource(scope),
                                   "scopeSpans": [{"spans": [span]}]}]}
        return body, 1
    if signal == "metrics":
        points = [{"timeUnixNano": now, "asInt": str(i)} for i in range(2)]
        body = {"resourceMetrics": [{"resource": _resource(scope), "scopeMetrics": [
            {"metrics": [{"name": name, "gauge": {"dataPoints": points}}]}]}]}
        return body, len(points)
    records = [{"timeUnixNano": now, "body": {"stringValue": "%s-%d" % (name, i)}} for i in range(2)]
    body = {"resourceLogs": [{"resource": _resource(scope), "scopeLogs": [{"logRecords": records}]}]}
    return body, len(records)


def _docker(argv, timeout=DOCKER_TIMEOUT):
    return subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)


class AlloyStack:
    """One Alloy container, its config directory, and the two mock endpoints it reports to."""

    def __init__(self):
        self.sentinel = secrets.token_urlsafe(24)
        self.name = "alloy-fanout-" + uuid.uuid4().hex[:8]
        self.tmpdir = tempfile.mkdtemp(prefix="alloy-fanout-")
        self.config_path = os.path.join(self.tmpdir, "config.alloy")
        self.config_text = None
        self.incumbent = MockOtlp()
        self.candidate = MockOtlp(expected_user=USER, expected_password=self.sentinel)
        self.otlp_port = _free_port()
        self.ui_port = _free_port()
        self.container_started = False

    def start(self):
        self.incumbent.start()
        self.candidate.start()
        self.config_text = render_config(self.incumbent.port, self.candidate.port)
        with open(self.config_path, "w", encoding="utf-8") as fh:
            fh.write(self.config_text)
        argv = ["docker", "run", "-d", "--name", self.name,
                "--add-host", "host.docker.internal:host-gateway",
                "-e", "OPENOBSERVE_USER=" + USER,
                "-e", "OPENOBSERVE_PASSWORD=" + self.sentinel,
                "-v", "%s:/etc/alloy-test:ro" % self.tmpdir,
                "-p", "127.0.0.1:%d:4318" % self.otlp_port,
                "-p", "127.0.0.1:%d:12345" % self.ui_port,
                IMAGE, "run", "--server.http.listen-addr=0.0.0.0:12345",
                "--storage.path=/tmp/alloy-data", "/etc/alloy-test/config.alloy"]
        proc = _docker(argv)
        if proc.returncode != 0:
            raise AssertionError("docker run failed (exit %d): %s" % (
                proc.returncode, _scrub(proc.stderr.decode("utf-8", "replace")[-800:], self.sentinel)))
        self.container_started = True
        self._wait_ready()

    def _wait_ready(self):
        url = "http://127.0.0.1:%d/-/ready" % self.ui_port
        deadline = time.time() + READY_TIMEOUT
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(url, timeout=2) as resp:
                    if resp.status == 200:
                        return
            except (OSError, http.client.HTTPException):
                pass
            time.sleep(0.5)
        raise AssertionError("Alloy not ready at %s within %d s; logs tail:\n%s"
                             % (url, READY_TIMEOUT, self.logs()[-1500:]))

    def raw_logs(self):
        """Unscrubbed container output. Use only for checks; never print it."""
        proc = _docker(["docker", "logs", self.name], timeout=60)
        return (proc.stdout + proc.stderr).decode("utf-8", "replace")

    def logs(self):
        """Scrubbed container output, safe for failure messages."""
        return _scrub(self.raw_logs(), self.sentinel)

    def send(self, signal, payload):
        conn = http.client.HTTPConnection("127.0.0.1", self.otlp_port, timeout=10)
        try:
            conn.request("POST", "/v1/%s" % signal, body=json.dumps(payload).encode(),
                         headers={"Content-Type": "application/json"})
            resp = conn.getresponse()
            resp.read()
        finally:
            conn.close()
        if resp.status != 200:
            raise AssertionError("Alloy answered %d to a %s export" % (resp.status, signal))

    def stop(self):
        if self.container_started:
            _docker(["docker", "rm", "-f", self.name], timeout=120)
        self.incumbent.stop()
        self.candidate.stop()
        shutil.rmtree(self.tmpdir, ignore_errors=True)


def _wait_until(pred, deadline):
    while True:
        if pred():
            return True
        if time.time() >= deadline:
            return False
        time.sleep(0.1)


class AlloyFanoutRuntimeTests(unittest.TestCase):
    _stack = None

    def setUp(self):
        require_docker(self)
        cls = type(self)
        if cls._stack is None:
            stack = AlloyStack()
            cls.addClassCleanup(stack.stop)
            stack.start()
            cls._stack = stack
        self.stack = cls._stack
        self.inc = self.stack.incumbent
        self.cand = self.stack.candidate
        self.cand.set_mode("ok")

    # helpers

    def _mark(self, prefix):
        return "%s-%s" % (prefix, uuid.uuid4().hex[:10])

    @staticmethod
    def _base(mock, signal):
        return 0 if signal == "traces" else mock.count(signal)

    @staticmethod
    def _delivered(mock, signal, name, target):
        if signal == "traces":
            return any(s["name"] == name for s in mock.spans())
        return mock.count(signal) >= target

    @staticmethod
    def _received_at(mock, name):
        return next(s["received_at"] for s in mock.spans() if s["name"] == name)

    def _expect_delivered(self, mock, signal, name, n, base, budget, sent, label):
        ok = _wait_until(lambda: self._delivered(mock, signal, name, base + n), sent + budget)
        self.assertTrue(ok, "%s: %s not delivered within %.0f s of sending" % (label, signal, budget))
        if signal == "traces":
            self.assertLessEqual(self._received_at(mock, name) - sent, budget,
                                 "%s: traces received after %.0f s" % (label, budget))

    def _send_labeled(self, signal, scope):
        name = self._mark(signal)
        payload, n = _payload(signal, scope, name)
        base_cand = self._base(self.cand, signal)
        base_inc = self._base(self.inc, signal)
        sent = time.time()
        self.stack.send(signal, payload)
        return name, n, sent, base_cand, base_inc

    def _labeled_reaches_both(self, signal):
        name, n, sent, base_cand, base_inc = self._send_labeled(signal, LABELED)
        self._expect_delivered(self.cand, signal, name, n, base_cand, CANDIDATE_BUDGET, sent, "candidate")
        self._expect_delivered(self.inc, signal, name, n, base_inc, INCUMBENT_BUDGET, sent, "incumbent")
        if signal == "traces":
            scopes = [s["scope"] for s in self.cand.spans() if s["name"] == name]
            self.assertEqual(scopes, [LABELED])

    def _denied_from_candidate(self, signal, scope):
        name, n, sent, base_cand, base_inc = self._send_labeled(signal, scope)
        self._expect_delivered(self.inc, signal, name, n, base_inc, INCUMBENT_BUDGET, sent, "incumbent")
        time.sleep(DENY_GRACE)  # a further 5 s after the incumbent already has the signal
        if signal == "traces":
            leaked = [s for s in self.cand.spans() if s["name"] == name]
            self.assertEqual(leaked, [], "%s span with scope %r reached the candidate" % (signal, scope))
        else:
            self.assertEqual(self.cand.count(signal), base_cand,
                             "%s with scope %r reached the candidate" % (signal, scope))

    # per-signal scoped forwarding

    def test_labeled_traces_reach_both(self):
        self._labeled_reaches_both("traces")

    def test_labeled_metrics_reach_both(self):
        self._labeled_reaches_both("metrics")

    def test_labeled_logs_reach_both(self):
        self._labeled_reaches_both("logs")

    # label validation

    def test_unlabeled_signals_denied_candidate(self):
        for signal in SIGNALS:
            with self.subTest(signal=signal):
                self._denied_from_candidate(signal, None)

    def test_foreign_scope_denied_candidate(self):
        for signal in SIGNALS:
            with self.subTest(signal=signal):
                self._denied_from_candidate(signal, FOREIGN)

    def test_incumbent_still_receives_denied_signals(self):
        cases = []
        for scope in (None, FOREIGN):
            for signal in SIGNALS:
                name, n, sent, _, base_inc = self._send_labeled(signal, scope)
                cases.append((scope, signal, name, n, sent, base_inc))
        for scope, signal, name, n, sent, base_inc in cases:
            with self.subTest(scope=scope, signal=signal):
                self._expect_delivered(self.inc, signal, name, n, base_inc, INCUMBENT_BUDGET,
                                       sent, "incumbent (scope %r)" % scope)

    # synthetic trace correlation

    def test_trace_ids_and_parent_links_preserved(self):
        trace_id = secrets.token_hex(16)
        root_id = secrets.token_hex(8)
        names = {"root": self._mark("root"), "child-a": self._mark("child"), "child-b": self._mark("child")}
        spans = [
            _span(trace_id, root_id, names["root"]),
            _span(trace_id, secrets.token_hex(8), names["child-a"], parent=root_id),
            _span(trace_id, secrets.token_hex(8), names["child-b"], parent=root_id),
        ]
        sent_ids = {s["name"]: (s["spanId"], s.get("parentSpanId", "")) for s in spans}
        body = {"resourceSpans": [{"resource": _resource(LABELED),
                                   "scopeSpans": [{"spans": spans}]}]}
        sent = time.time()
        self.stack.send("traces", body)
        for name in names.values():
            self._expect_delivered(self.cand, "traces", name, 1, 0, CANDIDATE_BUDGET, sent, "candidate")
        held = [s for s in self.cand.spans() if s["name"] in names.values()]
        self.assertEqual(len(held), 3)
        self.assertEqual({s["traceId"] for s in held}, {trace_id})
        for s in held:
            with self.subTest(span=s["name"]):
                span_id, parent = sent_ids[s["name"]]
                self.assertEqual(s["spanId"], span_id)
                self.assertEqual(s["parentSpanId"], parent)

    # retry and bounded retention

    def test_retry_delivers_after_short_outage(self):
        self.cand.set_mode("fail")
        outage_start = time.time()
        names = []
        for _ in range(5):
            name = self._mark("retry")
            names.append(name)
            payload, _ = _payload("traces", LABELED, name)
            self.stack.send("traces", payload)
            time.sleep(0.6)
        time.sleep(max(0.0, outage_start + 4.0 - time.time()))
        self.cand.set_mode("ok")
        recovery = time.time()
        for name in names:
            ok = _wait_until(lambda n=name: any(s["name"] == n for s in self.cand.spans()),
                             recovery + RECOVERY_BUDGET)
            self.assertTrue(ok, "span %s not delivered within %.0f s of recovery" % (name, RECOVERY_BUDGET))

    def test_spans_older_than_retry_window_are_dropped(self):
        self.cand.set_mode("fail")
        outage_start = time.time()
        old = [self._mark("old"), self._mark("old")]
        body = {"resourceSpans": [{"resource": _resource(LABELED), "scopeSpans": [{"spans": [
            _span(secrets.token_hex(16), secrets.token_hex(8), n) for n in old]}]}]}
        self.stack.send("traces", body)
        time.sleep(max(0.0, outage_start + 15.0 - time.time()))
        self.cand.set_mode("ok")
        recovery = time.time()
        fresh = self._mark("fresh")
        payload, _ = _payload("traces", LABELED, fresh)
        sent = time.time()
        self.stack.send("traces", payload)
        self._expect_delivered(self.cand, "traces", fresh, 1, 0, CANDIDATE_BUDGET, sent, "candidate after recovery")
        time.sleep(max(0.0, recovery + RECOVERY_BUDGET - time.time()))
        held = {s["name"] for s in self.cand.spans()}
        for name in old:
            self.assertNotIn(name, held, "span sent before the retry window was delivered after recovery")

    # alert continuity

    def test_incumbent_unaffected_when_candidate_down(self):
        self.cand.set_mode("fail")
        outage_start = time.time()
        sends = []
        while time.time() - outage_start < 12.0:
            name = self._mark("during-outage")
            payload, _ = _payload("traces", LABELED, name)
            sent = time.time()
            self.stack.send("traces", payload)
            sends.append((name, sent))
            time.sleep(1.0)
        self.cand.set_mode("ok")
        for name, sent in sends:
            with self.subTest(span=name):
                self._expect_delivered(self.inc, "traces", name, 1, 0, INCUMBENT_BUDGET, sent, "incumbent")

    # label validation on non-string scope values

    def test_odd_scope_values_denied_candidate(self):
        for value in ({"intValue": "7"}, {"stringValue": ""}):
            for signal in SIGNALS:
                with self.subTest(value=value, signal=signal):
                    self._denied_from_candidate(signal, value)

    # a failing candidate must not slow the incumbent

    def test_failing_candidate_does_not_delay_incumbent_under_load(self):
        self.cand.set_mode("fail")
        sends = []
        for _ in range(50):
            name = self._mark("load")
            payload, _ = _payload("traces", LABELED, name)
            sent = time.time()
            self.stack.send("traces", payload)
            sends.append((name, sent))
        held = {s["name"] for s in self.cand.spans()}
        self.assertFalse(any(name in held for name, _ in sends),
                         "candidate accepted spans while in fail mode; the outage did not happen")
        for name, sent in sends:
            with self.subTest(span=name):
                self._expect_delivered(self.inc, "traces", name, 1, 0, INCUMBENT_BUDGET, sent,
                                       "incumbent under load")
        self.cand.set_mode("ok")

    # secrets

    def test_sentinel_password_not_in_logs_or_payloads(self):
        name = self._mark("secret")
        payload, _ = _payload("traces", LABELED, name)
        sent = time.time()
        self.stack.send("traces", payload)
        self._expect_delivered(self.cand, "traces", name, 1, 0, CANDIDATE_BUDGET, sent, "candidate")
        self.assertIs(self.cand.auth_ok, True, "candidate did not receive the env credential")

        sentinel = self.stack.sentinel
        token = base64.b64encode(("%s:%s" % (USER, sentinel)).encode()).decode()
        # Guards against a vacuous pass: the probes must actually have content to inspect.
        raw = self.stack.raw_logs()
        self.assertIn("level=", raw, "docker logs has no Alloy output to inspect")
        self.assertTrue(self.cand.requests(), "candidate recorded no requests to inspect")
        self.assertTrue(self.inc.requests(), "incumbent recorded no requests to inspect")

        # Assertions use assertFalse with messages so the secret is never printed on failure.
        self.assertFalse(sentinel in self.stack.config_text, "rendered config contains the sentinel")
        self.assertFalse(sentinel in raw, "container logs contain the sentinel")
        self.assertFalse(token in raw, "container logs contain the base64 credential")
        for label, mock in (("incumbent", self.inc), ("candidate", self.cand)):
            for index, rec in enumerate(mock.requests()):
                where = "%s request #%d" % (label, index)  # the path itself may hold a leak
                self.assertFalse(sentinel in rec["path"], where + " has the sentinel in its path")
                self.assertFalse(token in rec["path"], where + " has the credential in its path")
                self.assertFalse(sentinel.encode() in rec["body"], where + " has the sentinel in its body")
                self.assertFalse(token.encode() in rec["body"], where + " has the credential in its body")
            stored = repr(vars(mock)) + repr(mock.spans())
            self.assertFalse(sentinel in stored, "%s mock stores the sentinel" % label)
            self.assertFalse(token in stored, "%s mock stores the credential" % label)

if __name__ == "__main__":
    unittest.main()
