"""In-process OTLP/HTTP receiver used as the incumbent and candidate endpoints.

It accepts OTLP/JSON POSTs (plain or gzip-encoded) on any path ending in /v1/traces, /v1/metrics or /v1/logs
and answers every other path with 404. Mode "ok" answers 200 with `{}` and records the
payload; mode "fail" answers 503 with an empty body and records nothing, so a sender
retrying during a failure is only counted once the mock accepts the data.

The password is never stored: the expected Authorization header is kept only as a
SHA-256 digest, and the mock records just whether each OTLP request matched it.
Nothing is logged. Request paths and payloads are kept in memory for the tests to inspect.
"""
import base64
import gzip
import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional

SIGNAL_SUFFIXES = {"/v1/traces": "traces", "/v1/metrics": "metrics", "/v1/logs": "logs"}
METRIC_TYPES = ("gauge", "sum", "histogram", "summary", "exponentialHistogram")
MODES = ("ok", "fail")
SCOPE_KEY = "olympus.scope"


def _signal_for(path: str) -> Optional[str]:
    for suffix, signal in SIGNAL_SUFFIXES.items():
        if path.endswith(suffix):
            return signal
    return None


def _scope_of(resource) -> Optional[str]:
    for attr in (resource or {}).get("attributes", []):
        if attr.get("key") == SCOPE_KEY:
            return attr.get("value", {}).get("stringValue")
    return None


def _extract_spans(doc, received_at):
    out = []
    for resource_span in doc.get("resourceSpans", []):
        scope = _scope_of(resource_span.get("resource"))
        for scope_span in resource_span.get("scopeSpans", []):
            for span in scope_span.get("spans", []):
                out.append({
                    "traceId": span.get("traceId"),
                    "spanId": span.get("spanId"),
                    "parentSpanId": span.get("parentSpanId", ""),
                    "name": span.get("name"),
                    "scope": scope,
                    "received_at": received_at,
                })
    return out


def _count_metric_points(doc):
    total = 0
    for resource_metric in doc.get("resourceMetrics", []):
        for scope_metric in resource_metric.get("scopeMetrics", []):
            for metric in scope_metric.get("metrics", []):
                for kind in METRIC_TYPES:
                    if kind in metric:
                        total += len(metric[kind].get("dataPoints", []))
    return total


def _count_log_records(doc):
    total = 0
    for resource_log in doc.get("resourceLogs", []):
        for scope_log in resource_log.get("scopeLogs", []):
            total += len(scope_log.get("logRecords", []))
    return total


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):  # never write request lines anywhere
        pass

    def _reply(self, status, body=b""):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_POST(self):
        mock = self.server.mock
        path = self.path.split("?", 1)[0]
        signal = _signal_for(path)
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        # Alloy's otlphttp exporter gzips by default, so a gzip body is the normal case.
        if (self.headers.get("Content-Encoding") or "").lower() == "gzip":
            try:
                raw = gzip.decompress(raw)
            except (OSError, EOFError):
                pass  # left as received; it fails to parse below
        mock._record_request(path, raw)
        if signal is None:
            self._reply(404)
            return
        mock._note_auth(self.headers.get("Authorization"))
        try:
            doc = json.loads(raw.decode("utf-8"))
            if not isinstance(doc, dict):
                raise ValueError("OTLP/JSON body must be an object")
            received_at = time.time()
            if signal == "traces":
                extracted = _extract_spans(doc, received_at)
                count = len(extracted)
            elif signal == "metrics":
                extracted = None
                count = _count_metric_points(doc)
            else:
                extracted = None
                count = _count_log_records(doc)
        except (ValueError, AttributeError, TypeError, OSError, EOFError):
            self._reply(400)
            return
        if not mock._accept(signal, count, extracted):
            self._reply(503)
            return
        self._reply(200, b"{}")


class MockOtlp:
    port: int

    def __init__(self, port: int = 0, expected_user: Optional[str] = None,
                 expected_password: Optional[str] = None):
        self._lock = threading.Lock()
        self._mode = "ok"
        self._spans = []
        self._counts = {"traces": 0, "metrics": 0, "logs": 0}
        self._auth_results = []
        self._requests = []
        self._auth_enabled = expected_user is not None
        if self._auth_enabled:
            expected = "Basic " + base64.b64encode(
                (expected_user + ":" + (expected_password or "")).encode()).decode()
            self._expected_digest = hashlib.sha256(expected.encode()).hexdigest()
        self._server = ThreadingHTTPServer(("0.0.0.0", port), _Handler)
        self._server.daemon_threads = True
        self._server.mock = self
        self.port = self._server.server_address[1]
        self._thread = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._thread is not None:
            self._server.shutdown()
            self._thread.join(timeout=5)
            self._thread = None
        self._server.server_close()

    def set_mode(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError("unknown mode %r; expected one of %s" % (mode, ", ".join(MODES)))
        with self._lock:
            self._mode = mode

    def requests(self) -> list:
        """Every request received: {"path", "body", "received_at"}; body is the payload after
        any Content-Encoding is undone. The Authorization header is never kept."""
        with self._lock:
            return [dict(r) for r in self._requests]

    def _record_request(self, path, body) -> None:
        with self._lock:
            self._requests.append({"path": path, "body": bytes(body), "received_at": time.time()})

    def spans(self) -> list:
        with self._lock:
            return [dict(span) for span in self._spans]

    def count(self, signal: str) -> int:
        if signal not in self._counts:
            raise ValueError("unknown signal %r; expected traces, metrics or logs" % (signal,))
        with self._lock:
            return self._counts[signal]

    @property
    def auth_ok(self) -> Optional[bool]:
        if not self._auth_enabled:
            return None
        with self._lock:
            return bool(self._auth_results) and all(self._auth_results)

    def _note_auth(self, header) -> None:
        if not self._auth_enabled:
            return
        matched = hashlib.sha256((header or "").encode()).hexdigest() == self._expected_digest
        with self._lock:
            self._auth_results.append(matched)

    def _accept(self, signal, count, extracted) -> bool:
        with self._lock:
            if self._mode != "ok":
                return False
            self._counts[signal] += count
            if extracted:
                self._spans.extend(extracted)
            return True
