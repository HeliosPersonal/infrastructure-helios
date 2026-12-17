import base64
import contextlib
import gzip
import http.client
import io
import json
import time
import unittest
import uuid

from mock_otlp import MockOtlp

USER = "fixture"
PASSWORD = "sentinel-" + uuid.uuid4().hex


def _basic(user, password):
    return "Basic " + base64.b64encode((user + ":" + password).encode()).decode()


def _post(port, path, body, headers=None):
    payload = body if isinstance(body, bytes) else json.dumps(body).encode()
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        hdrs = {"Content-Type": "application/json"}
        hdrs.update(headers or {})
        conn.request("POST", path, body=payload, headers=hdrs)
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        conn.close()


def _attr(key, value):
    return {"key": key, "value": {"stringValue": value}}


def _resource(scope=None):
    attrs = [_attr("service.name", "fixture-app")]
    if scope is not None:
        attrs.append(_attr("olympus.scope", scope))
    return {"attributes": attrs}


def _span(trace_id, span_id, parent="", name="op"):
    return {"traceId": trace_id, "spanId": span_id, "parentSpanId": parent, "name": name}


def traces_body(spans, scope=None):
    return {"resourceSpans": [{"resource": _resource(scope),
                               "scopeSpans": [{"spans": spans}]}]}


def metrics_body(metrics, scope=None):
    return {"resourceMetrics": [{"resource": _resource(scope),
                                 "scopeMetrics": [{"metrics": metrics}]}]}


def logs_body(records, scope=None):
    return {"resourceLogs": [{"resource": _resource(scope),
                              "scopeLogs": [{"logRecords": records}]}]}


def _points(n):
    return [{"timeUnixNano": "1", "asInt": "1"} for _ in range(n)]


def _one_span(name="op"):
    return traces_body([_span("a" * 32, "b" * 16, "", name)])


def _stored_text(mock):
    """Everything the mock keeps or exposes, as text."""
    return repr(vars(mock)) + repr(mock.spans()) + repr(mock.requests())


class MockTestCase(unittest.TestCase):
    expected_user = None
    expected_password = None

    def setUp(self):
        self.mock = MockOtlp(expected_user=self.expected_user,
                             expected_password=self.expected_password)
        self.mock.start()
        self.addCleanup(self.mock.stop)
        self.port = self.mock.port


class ServerTests(MockTestCase):
    def test_port_zero_picks_a_nonzero_free_port(self):
        other = MockOtlp()
        other.start()
        self.addCleanup(other.stop)
        self.assertGreater(self.port, 0)
        self.assertGreater(other.port, 0)
        self.assertNotEqual(self.port, other.port)

    def test_listens_on_all_interfaces(self):
        # Containers reach the mock through host.docker.internal, so it must not bind loopback only.
        self.assertEqual(self.mock._server.server_address[0], "0.0.0.0")

    def test_ok_mode_answers_200_with_empty_json_object(self):
        status, body = _post(self.port, "/v1/traces", _one_span())
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body.decode()), {})

    def test_default_mode_is_ok(self):
        status, _ = _post(self.port, "/v1/logs", logs_body([{"body": {"stringValue": "x"}}]))
        self.assertEqual(status, 200)

    def test_fail_mode_answers_503_with_empty_body(self):
        self.mock.set_mode("fail")
        status, body = _post(self.port, "/v1/traces", _one_span())
        self.assertEqual(status, 503)
        self.assertEqual(body, b"")

    def test_fail_mode_does_not_record_bodies(self):
        self.mock.set_mode("fail")
        _post(self.port, "/v1/traces", _one_span("lost"))
        self.assertEqual(self.mock.count("traces"), 0)
        self.assertEqual(self.mock.spans(), [])

    def test_returning_to_ok_mode_records_again(self):
        self.mock.set_mode("fail")
        _post(self.port, "/v1/traces", _one_span("lost"))
        self.mock.set_mode("ok")
        status, _ = _post(self.port, "/v1/traces", _one_span("kept"))
        self.assertEqual(status, 200)
        self.assertEqual([s["name"] for s in self.mock.spans()], ["kept"])

    def test_unknown_mode_is_rejected(self):
        with self.assertRaises(ValueError):
            self.mock.set_mode("slow")

    def test_root_and_prefixed_paths_are_accepted(self):
        for path in ("/v1/traces", "/api/default/v1/traces"):
            status, _ = _post(self.port, path, _one_span())
            self.assertEqual(status, 200, path)
        self.assertEqual(self.mock.count("traces"), 2)

    def test_metrics_and_logs_paths_are_accepted(self):
        status, _ = _post(self.port, "/api/default/v1/metrics",
                          metrics_body([{"name": "m", "gauge": {"dataPoints": _points(1)}}]))
        self.assertEqual(status, 200)
        status, _ = _post(self.port, "/v1/logs", logs_body([{"body": {"stringValue": "x"}}]))
        self.assertEqual(status, 200)
        self.assertEqual(self.mock.count("metrics"), 1)
        self.assertEqual(self.mock.count("logs"), 1)

    def test_other_paths_answer_404_and_record_nothing(self):
        for path in ("/v1/unknown", "/healthz", "/v1/traces/extra", "/v1/tracesx",
                     "/api/default/prometheus/api/v1/write", "/api/default/loki/api/v1/push"):
            status, _ = _post(self.port, path, _one_span())
            self.assertEqual(status, 404, path)
        self.assertEqual(self.mock.count("traces"), 0)
        self.assertEqual(self.mock.spans(), [])

    def test_gzip_encoded_json_is_accepted_and_counted(self):
        body = gzip.compress(json.dumps(_one_span("zipped")).encode())
        status, _ = _post(self.port, "/v1/traces", body, {"Content-Encoding": "gzip"})
        self.assertEqual(status, 200)
        self.assertEqual([s["name"] for s in self.mock.spans()], ["zipped"])

    def test_broken_gzip_body_is_rejected_and_not_recorded(self):
        status, _ = _post(self.port, "/v1/traces", b"not gzip at all", {"Content-Encoding": "gzip"})
        self.assertGreaterEqual(status, 400)
        self.assertLess(status, 500)
        self.assertEqual(self.mock.count("traces"), 0)

    def test_non_json_body_is_rejected_and_not_recorded(self):
        status, _ = _post(self.port, "/v1/traces", b"\x0a\x03abc\xff\x00")
        self.assertGreaterEqual(status, 400)
        self.assertLess(status, 500)
        self.assertEqual(self.mock.count("traces"), 0)


class SpanTests(MockTestCase):
    def test_span_fields_and_parent_links_are_kept(self):
        trace = "c" * 32
        spans = [_span(trace, "1" * 16, "", "root"),
                 _span(trace, "2" * 16, "1" * 16, "child-a"),
                 _span(trace, "3" * 16, "1" * 16, "child-b")]
        _post(self.port, "/v1/traces", traces_body(spans, scope="platform"))
        got = self.mock.spans()
        self.assertEqual(len(got), 3)
        self.assertEqual({s["traceId"] for s in got}, {trace})
        by_name = {s["name"]: s for s in got}
        self.assertEqual(by_name["root"]["spanId"], "1" * 16)
        self.assertEqual(by_name["root"]["parentSpanId"], "")
        self.assertEqual(by_name["child-a"]["parentSpanId"], "1" * 16)
        self.assertEqual(by_name["child-b"]["parentSpanId"], "1" * 16)

    def test_labeled_resource_gives_its_scope(self):
        _post(self.port, "/v1/traces", traces_body([_span("d" * 32, "4" * 16)], scope="platform"))
        self.assertEqual(self.mock.spans()[0]["scope"], "platform")

    def test_unlabeled_resource_gives_none_scope(self):
        _post(self.port, "/v1/traces", traces_body([_span("d" * 32, "4" * 16)]))
        self.assertIsNone(self.mock.spans()[0]["scope"])

    def test_other_resource_attributes_do_not_set_scope(self):
        body = traces_body([_span("d" * 32, "4" * 16)])
        body["resourceSpans"][0]["resource"]["attributes"].append(_attr("olympus.scope.x", "platform"))
        _post(self.port, "/v1/traces", body)
        self.assertIsNone(self.mock.spans()[0]["scope"])

    def test_scope_is_taken_per_enclosing_resource_span(self):
        body = {"resourceSpans": [
            {"resource": _resource("platform"),
             "scopeSpans": [{"spans": [_span("e" * 32, "5" * 16, name="labeled")]}]},
            {"resource": _resource(None),
             "scopeSpans": [{"spans": [_span("f" * 32, "6" * 16, name="unlabeled")]}]},
        ]}
        _post(self.port, "/v1/traces", body)
        by_name = {s["name"]: s["scope"] for s in self.mock.spans()}
        self.assertEqual(by_name, {"labeled": "platform", "unlabeled": None})

    def test_received_at_is_the_receive_time(self):
        before = time.time()
        _post(self.port, "/v1/traces", _one_span())
        after = time.time()
        received = self.mock.spans()[0]["received_at"]
        self.assertGreaterEqual(received, before)
        self.assertLessEqual(received, after)

    def test_spans_returns_a_copy(self):
        _post(self.port, "/v1/traces", _one_span())
        self.mock.spans().clear()
        self.assertEqual(len(self.mock.spans()), 1)


class CountTests(MockTestCase):
    def test_counts_are_zero_before_any_request(self):
        for signal in ("traces", "metrics", "logs"):
            self.assertEqual(self.mock.count(signal), 0)

    def test_traces_count_sums_spans_over_bodies(self):
        _post(self.port, "/v1/traces", traces_body([_span("a" * 32, "1" * 16)] * 2))
        _post(self.port, "/v1/traces", traces_body([_span("a" * 32, "2" * 16)] * 3))
        self.assertEqual(self.mock.count("traces"), 5)

    def test_metrics_count_sums_data_points_of_every_type(self):
        metrics = [
            {"name": "g", "gauge": {"dataPoints": _points(1)}},
            {"name": "s", "sum": {"dataPoints": _points(2)}},
            {"name": "h", "histogram": {"dataPoints": _points(1)}},
            {"name": "u", "summary": {"dataPoints": _points(1)}},
            {"name": "e", "exponentialHistogram": {"dataPoints": _points(2)}},
        ]
        _post(self.port, "/v1/metrics", metrics_body(metrics))
        self.assertEqual(self.mock.count("metrics"), 7)

    def test_logs_count_sums_log_records(self):
        records = [{"body": {"stringValue": "a"}}, {"body": {"stringValue": "b"}}]
        _post(self.port, "/v1/logs", logs_body(records))
        _post(self.port, "/v1/logs", logs_body(records[:1]))
        self.assertEqual(self.mock.count("logs"), 3)

    def test_signals_are_counted_separately(self):
        _post(self.port, "/v1/traces", _one_span())
        self.assertEqual(self.mock.count("traces"), 1)
        self.assertEqual(self.mock.count("metrics"), 0)
        self.assertEqual(self.mock.count("logs"), 0)

    def test_unknown_signal_is_rejected(self):
        with self.assertRaises(ValueError):
            self.mock.count("spans")


class NoAuthTests(MockTestCase):
    def test_auth_ok_is_none_without_expected_user(self):
        self.assertIsNone(self.mock.auth_ok)
        _post(self.port, "/v1/traces", _one_span())
        self.assertIsNone(self.mock.auth_ok)

    def test_auth_ok_stays_none_for_any_authorization_header(self):
        _post(self.port, "/v1/traces", _one_span(), {"Authorization": _basic("x", "y")})
        self.assertIsNone(self.mock.auth_ok)


class AuthTests(MockTestCase):
    expected_user = USER
    expected_password = PASSWORD

    def test_auth_ok_is_false_before_any_request(self):
        self.assertIs(self.mock.auth_ok, False)

    def test_auth_ok_true_when_every_request_is_correct(self):
        good = {"Authorization": _basic(USER, PASSWORD)}
        _post(self.port, "/v1/traces", _one_span(), good)
        _post(self.port, "/v1/metrics",
              metrics_body([{"name": "g", "gauge": {"dataPoints": _points(1)}}]), good)
        _post(self.port, "/v1/logs", logs_body([{"body": {"stringValue": "x"}}]), good)
        self.assertIs(self.mock.auth_ok, True)

    def test_wrong_password_makes_auth_false(self):
        _post(self.port, "/v1/traces", _one_span(), {"Authorization": _basic(USER, "not-it")})
        self.assertIs(self.mock.auth_ok, False)

    def test_wrong_user_makes_auth_false(self):
        _post(self.port, "/v1/traces", _one_span(), {"Authorization": _basic("other", PASSWORD)})
        self.assertIs(self.mock.auth_ok, False)

    def test_missing_header_makes_auth_false(self):
        _post(self.port, "/v1/traces", _one_span())
        self.assertIs(self.mock.auth_ok, False)

    def test_non_basic_scheme_makes_auth_false(self):
        _post(self.port, "/v1/traces", _one_span(), {"Authorization": "Bearer " + PASSWORD})
        self.assertIs(self.mock.auth_ok, False)

    def test_one_bad_request_keeps_auth_false_after_later_good_ones(self):
        _post(self.port, "/v1/traces", _one_span(), {"Authorization": _basic(USER, "bad")})
        _post(self.port, "/v1/traces", _one_span(), {"Authorization": _basic(USER, PASSWORD)})
        self.assertIs(self.mock.auth_ok, False)

    def test_bad_auth_is_seen_even_when_the_mock_is_failing(self):
        self.mock.set_mode("fail")
        _post(self.port, "/v1/traces", _one_span(), {"Authorization": _basic(USER, PASSWORD)})
        self.assertIs(self.mock.auth_ok, True)
        _post(self.port, "/v1/traces", _one_span(), {"Authorization": _basic(USER, "bad")})
        self.assertIs(self.mock.auth_ok, False)

    def test_requests_to_unknown_paths_do_not_affect_auth(self):
        _post(self.port, "/v1/traces", _one_span(), {"Authorization": _basic(USER, PASSWORD)})
        status, _ = _post(self.port, "/healthz", {})
        self.assertEqual(status, 404)
        self.assertIs(self.mock.auth_ok, True)


class RequestRecordTests(MockTestCase):
    def test_plain_and_gzip_bodies_are_recorded_decoded(self):
        plain = json.dumps(_one_span("plain")).encode()
        zipped = gzip.compress(json.dumps(_one_span("zipped")).encode())
        _post(self.port, "/v1/traces", plain)
        _post(self.port, "/v1/traces", zipped, {"Content-Encoding": "gzip"})
        recs = self.mock.requests()
        self.assertEqual([r["path"] for r in recs], ["/v1/traces", "/v1/traces"])
        self.assertEqual([r["body"] for r in recs], [plain, json.dumps(_one_span("zipped")).encode()])
        self.assertTrue(all(r["received_at"] > 0 for r in recs))

    def test_unknown_paths_and_failing_mode_requests_are_recorded(self):
        _post(self.port, "/healthz", b"probe")
        self.mock.set_mode("fail")
        _post(self.port, "/v1/logs", logs_body([{"body": {"stringValue": "x"}}]))
        self.assertEqual([r["path"] for r in self.mock.requests()], ["/healthz", "/v1/logs"])
        self.assertEqual(self.mock.count("logs"), 0)

    def test_requests_returns_copies(self):
        _post(self.port, "/v1/traces", _one_span())
        self.mock.requests().clear()
        self.assertEqual(len(self.mock.requests()), 1)


class AuthRecordTests(MockTestCase):
    expected_user = USER
    expected_password = PASSWORD

    def test_authorization_and_password_absent_from_requests(self):
        token = base64.b64encode((USER + ":" + PASSWORD).encode()).decode()
        _post(self.port, "/v1/traces", _one_span(), {"Authorization": _basic(USER, PASSWORD)})
        _post(self.port, "/healthz", b"probe", {"Authorization": _basic(USER, PASSWORD)})
        self.assertIs(self.mock.auth_ok, True)
        stored = _stored_text(self.mock)
        self.assertFalse(PASSWORD in stored, "password stored by the mock")
        self.assertFalse(token in stored, "Authorization token stored by the mock")


class RedactionTests(MockTestCase):
    expected_user = USER
    expected_password = PASSWORD

    def _token(self):
        return base64.b64encode((USER + ":" + PASSWORD).encode()).decode()

    def test_password_and_token_absent_from_stored_state(self):
        _post(self.port, "/v1/traces", _one_span(), {"Authorization": _basic(USER, PASSWORD)})
        _post(self.port, "/v1/traces", _one_span(), {"Authorization": _basic(USER, "bad")})
        self.assertIs(self.mock.auth_ok, False)
        stored = _stored_text(self.mock)
        self.assertNotIn(PASSWORD, stored)
        self.assertNotIn(self._token(), stored)
        self.assertNotIn(_basic(USER, PASSWORD), stored)

    def test_password_and_token_absent_from_payload_views(self):
        _post(self.port, "/v1/traces", _one_span(), {"Authorization": _basic(USER, PASSWORD)})
        views = repr(self.mock.spans()) + repr(self.mock.count("traces")) + repr(self.mock.auth_ok)
        self.assertNotIn(PASSWORD, views)
        self.assertNotIn(self._token(), views)

    def test_password_never_written_to_stdout_or_stderr(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            _post(self.port, "/v1/traces", _one_span(), {"Authorization": _basic(USER, PASSWORD)})
            _post(self.port, "/v1/traces", _one_span(), {"Authorization": _basic(USER, "bad")})
            _post(self.port, "/healthz", {}, {"Authorization": _basic(USER, PASSWORD)})
            self.mock.set_mode("fail")
            _post(self.port, "/v1/traces", _one_span(), {"Authorization": _basic(USER, PASSWORD)})
        captured = out.getvalue() + err.getvalue()
        self.assertNotIn(PASSWORD, captured)
        self.assertNotIn(self._token(), captured)


if __name__ == "__main__":
    unittest.main()
