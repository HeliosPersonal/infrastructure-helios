"""Monitoring coverage phase 1: logs and metrics of all platform workloads.

Static checks on the rendered Alloy values. Relabel components are evaluated with a small
Prometheus-style relabel simulator (keep, drop, replace), so the tests assert what a target
ends up with and not how the rules are spelled.
"""
import re
import unittest

from test_retirement_static import (SCRAPE_RECEIVER, _block, _is_comment_free, _list_items,
                                    _render_production)

LOG_NAMESPACES = {"apps-staging", "apps-production", "infra-production", "ingress", "monitoring",
                  "kube-system"}
APP_NAMESPACES = {"apps-staging", "apps-production"}
NEW_JOBS = ("postgres", "cloudflared", "coredns", "openobserve")


# ---- relabel simulator -------------------------------------------------------------------------

def _unquote(raw):
    return raw.replace("\\\\", "\\").replace('\\"', '"')


def _rules(component_text):
    rules = []
    for m in re.finditer(r"(?m)^\s*rule\s*\{", component_text):
        body = _block(component_text[m.start():], "rule")
        body = "\n".join(ln for ln in body.splitlines() if not ln.strip().startswith("//"))
        rule = {"source_labels": [], "regex": "(.*)", "replacement": "$1", "target_label": "",
                "action": "replace", "separator": ";"}
        sl = re.search(r"source_labels\s*=\s*\[([^\]]*)\]", body)
        if sl:
            rule["source_labels"] = re.findall(r'"([^"]*)"', sl.group(1))
        for key in ("regex", "replacement", "target_label", "action", "separator"):
            km = re.search(r'(?m)^\s*%s\s*=\s*"((?:[^"\\]|\\.)*)"' % key, body)
            if km:
                rule[key] = _unquote(km.group(1))
        rules.append(rule)
    return rules


def _expand(template, match):
    return re.sub(r"\$\{?(\d+)\}?", lambda g: match.group(int(g.group(1))) or "", template)


def _relabel(rules, labels):
    """Result label dict, or None when the target is dropped."""
    labels = dict(labels)
    for r in rules:
        value = r["separator"].join(labels.get(s, "") for s in r["source_labels"])
        match = re.fullmatch(r["regex"], value, re.S)
        if r["action"] == "keep":
            if not match:
                return None
        elif r["action"] == "drop":
            if match:
                return None
        elif r["action"] == "replace":
            if match and r["target_label"]:
                new = _expand(r["replacement"], match)
                if new:
                    labels[r["target_label"]] = new
                else:
                    labels.pop(r["target_label"], None)
        else:
            raise AssertionError("relabel action %r is not covered by the test simulator" % r["action"])
    return labels


def _targets_component(rendered, scrape):
    """discovery.relabel component feeding the prometheus.scrape block."""
    m = re.search(r"targets\s*=\s*discovery\.relabel\.(\w+)\.output", scrape)
    if not m:
        raise AssertionError("scrape does not take targets from a discovery.relabel component")
    return _block(rendered, 'discovery.relabel "%s"' % m.group(1))


def _pod(namespace, name="pod-x", phase="Running", labels=None, address="10.42.0.7:8080", controller=None):
    out = {"__address__": address, "__meta_kubernetes_namespace": namespace,
           "__meta_kubernetes_pod_name": name, "__meta_kubernetes_pod_phase": phase}
    for k, v in (labels or {}).items():
        out["__meta_kubernetes_pod_label_" + re.sub(r"[^a-zA-Z0-9_]", "_", k)] = v
    if controller:
        out["__meta_kubernetes_pod_controller_name"] = controller
    return out


# ---- logs ---------------------------------------------------------------------------------------

class PodLogDiscoveryTests(unittest.TestCase):

    def setUp(self):
        self.rendered = _render_production()
        self.relabel = _block(self.rendered, 'discovery.relabel "pod_logs"')
        self.rules = _rules(self.relabel)

    def test_namespace_keep_rule_lists_exactly_the_platform_namespaces(self):
        keeps = [r for r in self.rules if r["action"] == "keep"
                 and r["source_labels"] == ["__meta_kubernetes_namespace"]]
        self.assertEqual(len(keeps), 1, "one namespace keep rule is required")
        regex = keeps[0]["regex"]
        self.assertNotIn(".*", regex, "the namespace regex must not be a wildcard")
        self.assertNotIn(".+", regex, "the namespace regex must not be a wildcard")
        self.assertEqual(set(regex.strip("^$()").split("|")), LOG_NAMESPACES)

    def test_namespaces_outside_the_list_are_dropped(self):
        for ns in ("kube-public", "default", "cert-manager", "apps-dev"):
            with self.subTest(namespace=ns):
                self.assertIsNone(_relabel(self.rules, _pod(ns, labels={"app": "x"})))
        for ns in sorted(LOG_NAMESPACES):
            with self.subTest(namespace=ns):
                self.assertIsNotNone(_relabel(self.rules, _pod(ns, labels={"app": "x"})))

    def test_inactive_pods_are_still_dropped(self):
        drops = [r for r in self.rules if r["action"] == "drop"
                 and r["source_labels"] == ["__meta_kubernetes_pod_phase"]]
        self.assertEqual(len(drops), 1)
        self.assertEqual(drops[0]["regex"], "Pending|Succeeded|Failed|Unknown")
        for phase in ("Pending", "Succeeded", "Failed", "Unknown"):
            with self.subTest(phase=phase):
                self.assertIsNone(_relabel(self.rules, _pod("monitoring", phase=phase)))

    def test_app_label_allowlist_is_gone(self):
        for r in self.rules:
            self.assertFalse(r["action"] == "keep" and "__meta_kubernetes_pod_label_app" in r["source_labels"],
                             "no keep rule may filter on the app pod label")
        self.assertNotIn("overflow-webapp|constant-learning", self.rendered)
        # an infra pod that only has app.kubernetes.io/name is collected
        kept = _relabel(self.rules, _pod("infra-production", labels={"app.kubernetes.io/name": "redis"}))
        self.assertIsNotNone(kept)

    def test_app_label_fallback_chain(self):
        cases = (
            ("app label wins", {"app": "webapp", "app.kubernetes.io/name": "other"}, "ctl", "webapp"),
            ("name label next", {"app.kubernetes.io/name": "redis"}, "ctl", "redis"),
            ("controller last", {}, "coredns-abc", "coredns-abc"),
            ("app without name", {"app": "webapp"}, "ctl", "webapp"),
        )
        for title, labels, controller, expected in cases:
            with self.subTest(title):
                out = _relabel(self.rules, _pod("kube-system", labels=labels, controller=controller))
                self.assertIsNotNone(out)
                self.assertEqual(out.get("app"), expected)
        for meta in ("__meta_kubernetes_pod_label_app", "__meta_kubernetes_pod_label_app_kubernetes_io_name",
                     "__meta_kubernetes_pod_controller_name"):
            self.assertTrue(any(meta in r["source_labels"] for r in self.rules), meta + " is not used")

    def test_existing_stream_labels_kept(self):
        out = _relabel(self.rules, dict(_pod("apps-staging", name="p1", labels={"app": "a"}),
                                        __meta_kubernetes_pod_node_name="n1",
                                        __meta_kubernetes_pod_container_name="c1"))
        self.assertEqual((out["pod"], out["namespace"], out["node"], out["container"]), ("p1", "apps-staging", "n1", "c1"))

    def test_log_scope_by_namespace(self):
        for ns in sorted(LOG_NAMESPACES):
            with self.subTest(namespace=ns):
                out = _relabel(self.rules, _pod(ns, labels={"app": "x"}))
                self.assertEqual(out.get("olympus_scope"), "overflow-apps" if ns in APP_NAMESPACES else "platform")


class EventsTests(unittest.TestCase):

    def test_events_source_reaches_the_log_chain_as_platform(self):
        rendered = _render_production()
        m = re.search(r'loki\.source\.kubernetes_events\s+"(\w+)"', rendered)
        self.assertIsNotNone(m, "a loki.source.kubernetes_events component is required")
        events = _block(rendered, m.group(0))
        chain, pending, platform = [], list(re.findall(r"loki\.process\.(\w+)\.receiver", events)), False
        self.assertTrue(pending, "the events source must forward to a loki.process component")
        while pending:
            name = pending.pop()
            if name in chain:
                continue
            chain.append(name)
            block = _block(rendered, 'loki.process "%s"' % name)
            platform = platform or re.search(r'olympus_scope\s*=\s*"platform"', block) is not None
            pending += re.findall(r"loki\.process\.(\w+)\.receiver", block)
        self.assertIn("candidate_pod_logs", chain, "events must reach the candidate log processing")
        self.assertTrue(platform, "events must be stamped olympus_scope platform on their way")


# ---- metrics ------------------------------------------------------------------------------------

def _scrape_case(job, namespace, labels, port, match_name="x"):
    return job, namespace, labels, port


SCRAPES = {
    "postgres": dict(namespace="infra-production", labels={"app.kubernetes.io/name": "postgresql"}, port="9187",
                     negatives=[("infra-production", {"app.kubernetes.io/name": "postgres"}),
                                ("apps-production", {"app.kubernetes.io/name": "postgresql"})]),
    "cloudflared": dict(namespace="ingress", labels={"app": "cloudflared"}, port="2000",
                        negatives=[("ingress", {"app": "svclb-ingress-nginx-controller-a03598b3"}),
                                   ("apps-production", {"app": "cloudflared"})]),
    "coredns": dict(namespace="kube-system", labels={"k8s-app": "kube-dns"}, port="9153",
                    negatives=[("kube-system", {"app": "svclb-ingress-nginx-controller-a03598b3"}),
                               ("apps-production", {"k8s-app": "kube-dns"})]),
    "openobserve": dict(namespace="monitoring",
                        labels={"app.kubernetes.io/name": "openobserve-standalone",
                                "app.kubernetes.io/component": "openobserve"}, port="5080",
                        negatives=[("monitoring", {"app.kubernetes.io/name": "alloy"}),
                                   ("apps-production", {"app.kubernetes.io/name": "openobserve-standalone",
                                                        "app.kubernetes.io/component": "openobserve"})]),
}


class NewScrapeTests(unittest.TestCase):

    def setUp(self):
        self.rendered = _render_production()

    def test_scrape_settings(self):
        for job in NEW_JOBS:
            with self.subTest(job=job):
                block = _block(self.rendered, 'prometheus.scrape "%s"' % job)
                self.assertRegex(block, r'job_name\s*=\s*"%s"' % job)
                self.assertRegex(block, r'scrape_interval\s*=\s*"1m"')
                self.assertEqual(_list_items(block, "forward_to"), [SCRAPE_RECEIVER])

    def test_targets_selected_and_port_forced(self):
        for job, spec in SCRAPES.items():
            with self.subTest(job=job):
                scrape = _block(self.rendered, 'prometheus.scrape "%s"' % job)
                rules = _rules(_targets_component(self.rendered, scrape))
                out = _relabel(rules, _pod(spec["namespace"], labels=spec["labels"], address="10.42.0.7:1234"))
                self.assertIsNotNone(out, "the %s pod is not selected" % job)
                self.assertEqual(out["__address__"], "10.42.0.7:" + spec["port"])
                for ns, labels in spec["negatives"]:
                    self.assertIsNone(_relabel(rules, _pod(ns, labels=labels)),
                                      "%s must not select %s %s" % (job, ns, labels))

    def test_openobserve_scrape_path_and_credentials(self):
        block = _block(self.rendered, 'prometheus.scrape "openobserve"')
        self.assertRegex(block, r'metrics_path\s*=\s*"/metrics"')
        auth = _block(block, "basic_auth")
        self.assertRegex(auth, r'username\s*=\s*sys\.env\("OPENOBSERVE_USER"\)')
        self.assertRegex(auth, r'password\s*=\s*sys\.env\("OPENOBSERVE_PASSWORD"\)')
        self.assertEqual(re.findall(r'(?m)^\s*(?:username|password)\s*=\s*(?!sys\.env\()', auth), [],
                         "no literal credential in the scrape")

    def test_nginx_ingress_scrapes_every_minute(self):
        block = _block(self.rendered, 'prometheus.scrape "nginx_ingress"')
        self.assertRegex(block, r'scrape_interval\s*=\s*"1m"')

    def test_old_scrapes_untouched(self):
        for name, interval in (("cadvisor", "5m"), ("kube_state_metrics", "5m"), ("node_exporter", "5m"),
                               ("redis", "1m"), ("alloy", "1m")):
            with self.subTest(scrape=name):
                self.assertRegex(_block(self.rendered, 'prometheus.scrape "%s"' % name),
                                 r'scrape_interval\s*=\s*"%s"' % interval)


# ---- review findings -----------------------------------------------------------------------------

import os

from test_retirement_static import REPO_ROOT, VALUES_PATH, _read


class AppLabelStabilityTests(unittest.TestCase):

    def setUp(self):
        rendered = _render_production()
        self.rules = _rules(_block(rendered, 'discovery.relabel "pod_logs"'))

    def _app(self, labels, controller=None):
        out = _relabel(self.rules, _pod("kube-system", labels=labels, controller=controller))
        self.assertIsNotNone(out)
        return out.get("app")

    def test_k8s_app_label_gives_a_stable_app(self):
        self.assertEqual(self._app({"k8s-app": "kube-dns", "pod-template-hash": "76c974cb66"},
                                   "coredns-76c974cb66"), "kube-dns")
        self.assertEqual(self._app({"k8s-app": "metrics-server", "pod-template-hash": "c8774f4f4"},
                                   "metrics-server-c8774f4f4"), "metrics-server")

    def test_priority_app_then_name_then_k8s_app(self):
        self.assertEqual(self._app({"app": "chat-svc", "k8s-app": "x", "app.kubernetes.io/name": "y",
                                    "pod-template-hash": "5bf5c446c7"}, "chat-svc-5bf5c446c7"), "chat-svc")
        self.assertEqual(self._app({"app.kubernetes.io/name": "n", "k8s-app": "k"}, "c"), "n")

    def test_replicaset_hash_is_stripped_from_the_controller_fallback(self):
        self.assertEqual(self._app({"pod-template-hash": "5bf5c446c7"}, "foo-5bf5c446c7"), "foo")
        self.assertEqual(self._app({"pod-template-hash": "5bf5c446c7"}, "my-foo-bar-5bf5c446c7"), "my-foo-bar")

    def test_statefulset_and_daemonset_names_are_not_altered(self):
        self.assertEqual(self._app({}, "keycloak-postgres"), "keycloak-postgres")
        self.assertEqual(self._app({"controller-revision-hash": "abc123def"}, "node-agent"), "node-agent")
        self.assertEqual(self._app({}, "svclb-ingress-nginx-controller-a03598b3"),
                         "svclb-ingress-nginx-controller-a03598b3")


def _selector(block):
    m = re.search(r'selector\s*=\s*(?:`([^`]*)`|"((?:[^"\\]|\\.)*)")', block)
    if not m:
        return None
    return m.group(1) if m.group(1) is not None else _unquote(m.group(2))


def _matchers(selector):
    head = selector[selector.index("{") + 1:selector.index("}")]
    return re.findall(r'(\w+)\s*(=~|!~|!=|=)\s*"((?:[^"\\]|\\.)*)"', head)


def _line_filters(selector):
    tail = selector[selector.index("}") + 1:]
    return re.findall(r'(\|=|\|~|!=|!~)\s*(?:"((?:[^"\\]|\\.)*)"|`([^`]*)`)', tail)


def _selected(selector, labels, line):
    for name, op, value in _matchers(selector):
        actual = labels.get(name, "")
        ok = {"=": actual == value, "!=": actual != value,
              "=~": re.fullmatch(value, actual) is not None,
              "!~": re.fullmatch(value, actual) is None}[op]
        if not ok:
            return False
    for op, quoted, raw in _line_filters(selector):
        value = raw if raw else _unquote(quoted)
        found = (value in line) if op in ("|=", "!=") else (re.search(value, line) is not None)
        if op in ("|=", "|~") and not found or op in ("!=", "!~") and found:
            return False
    return True


def _chain_blocks(rendered, start="pod_logs"):
    names, pending, blocks = [], [start], []
    while pending:
        name = pending.pop()
        if name in names or name == "candidate_pod_logs":
            continue
        names.append(name)
        block = _block(rendered, 'loki.process "%s"' % name)
        blocks.append(block)
        pending += re.findall(r"loki\.process\.(\w+)\.receiver", block)
    return blocks


def _stage_match_blocks(block):
    return [_block(block[m.start():], "stage.match") for m in re.finditer(r"stage\.match\s*\{", block)]


ACCESS = '2026-12-19T07:34:26.399488716+00:00 INFO config::axum::middlewares::access_log: 10.42.0.252 "%s" %s - "%s" "-" "%s" 0.006'


def _access(request, status="200", agent="Alloy/v1.22.0 (linux; helm)", size="13969"):
    return ACCESS % (request, status, size, agent)


class OpenObserveFeedbackLoopTests(unittest.TestCase):

    def setUp(self):
        self.rendered = _render_production()
        self.drops = []
        for block in _chain_blocks(self.rendered):
            for stage in _stage_match_blocks(block):
                sel = _selector(stage)
                if sel and re.search(r'action\s*=\s*"drop"', stage) and "openobserve-standalone" in sel:
                    self.drops.append(sel)

    def _dropped(self, line, app="openobserve-standalone"):
        return any(_selected(sel, {"app": app, "namespace": "monitoring"}, line) for sel in self.drops)

    def test_a_drop_stage_targets_the_openobserve_app(self):
        self.assertTrue(self.drops, "a stage.match drop selecting app openobserve-standalone is required "
                                    "in the pod log chain before candidate_pod_logs")

    def test_ingestion_access_logs_are_dropped(self):
        for org in ("default", "olympus"):
            for request in ("POST /api/%s/v1/metrics HTTP/1.1", "POST /api/%s/v1/traces HTTP/1.1",
                            "POST /api/%s/v1/logs HTTP/1.1", "POST /api/%s/prometheus/api/v1/write HTTP/1.1",
                            "POST /api/%s/loki/api/v1/push HTTP/1.1"):
                with self.subTest(request=request % org):
                    self.assertTrue(self._dropped(_access(request % org)))
        self.assertTrue(self._dropped(_access("GET /metrics HTTP/1.1", agent="Alloy/v1.22.0")))
        self.assertTrue(self._dropped(_access("GET /healthz HTTP/1.1", agent="kube-probe/1.31", size="0")))

    def test_normal_openobserve_lines_are_kept(self):
        kept = (
            _access("GET /api/default/_search HTTP/1.1", status="500", agent="Mozilla/5.0"),
            _access("POST /api/default/_search HTTP/1.1", status="401", agent="Mozilla/5.0"),
            _access("GET /web/ HTTP/1.1", status="404", agent="Mozilla/5.0"),
            _access("POST /api/default/v1/logs HTTP/1.1", status="500").replace("INFO", "ERROR"),
            "2026-12-19T07:34:26.399488716+00:00 ERROR ingester::wal: failed to write /api/default/v1/logs",
            "2026-12-19T07:34:26.399488716+00:00 WARN config::axum: slow request POST /api/default/prometheus/api/v1/write",
        )
        for line in kept:
            with self.subTest(line=line[:90]):
                self.assertFalse(self._dropped(line), "must be kept")

    def test_other_apps_are_never_dropped(self):
        line = _access("POST /api/default/prometheus/api/v1/write HTTP/1.1")
        self.assertTrue(self._dropped(line))
        for app in ("grafana-alloy", "alloy", "overflow-webapp", "openobserve"):
            with self.subTest(app=app):
                self.assertFalse(self._dropped(line, app=app), "only openobserve-standalone may be filtered")


TS = "2026-12-19T12:48:23.019171047+00:00"


class OpenObserveSearchNoiseTests(OpenObserveFeedbackLoopTests):

    def test_search_module_info_lines_are_dropped(self):
        for module, msg in (("promql_service::search", "[trace_id 0123] promql->search search finished took: 12 ms"),
                            ("service::search", "[trace_id 0123] search finished took: 7 ms")):
            with self.subTest(module=module):
                self.assertTrue(self._dropped("%s INFO %s: %s" % (TS, module, msg)))

    def test_successful_query_access_logs_are_dropped(self):
        line = _access("GET /api/default/prometheus/api/v1/query_range?query=x HTTP/1.1", agent="curl/8", size="0")
        self.assertTrue(self._dropped(line))

    def test_search_noise_other_status_level_or_module_is_kept(self):
        kept = (
            _access("GET /api/default/prometheus/api/v1/query_range?query=x HTTP/1.1", status="500", agent="curl/8"),
            "%s WARN promql_service::search: [trace_id 0123] slow search took: 9000 ms" % TS,
            "%s ERROR service::search: [trace_id 0123] search failed" % TS,
            "%s INFO openobserve::job::compactor: compaction finished" % TS,
            "%s INFO openobserve: starting server on 0.0.0.0:5080" % TS,
        )
        for line in kept:
            with self.subTest(line=line[:90]):
                self.assertFalse(self._dropped(line), "must be kept")

    def test_search_noise_of_other_apps_is_kept(self):
        line = "%s INFO service::search: [trace_id 0123] search finished took: 12 ms" % TS
        self.assertTrue(self._dropped(line))
        self.assertFalse(self._dropped(line, app="openobserve"))


class MoreLogNoiseTests(unittest.TestCase):
    """Drop stages of loki.process pod_logs, evaluated per entry on labels and line."""

    def setUp(self):
        self.rendered = _render_production()
        self.drops = []
        for block in _chain_blocks(self.rendered):
            for stage in _stage_match_blocks(block):
                sel = _selector(stage)
                if sel and re.search(r'action\s*=\s*"drop"', stage):
                    self.drops.append(sel)

    def _dropped(self, line, app, scope=None, namespace="monitoring"):
        labels = {"app": app, "namespace": namespace}
        if scope:
            labels["olympus_scope"] = scope
        return any(_selected(sel, labels, line) for sel in self.drops)

    def _oo(self, line):
        return self._dropped(line, "openobserve-standalone")

    def _rmq(self, line):
        return self._dropped(line, "rabbitmq", namespace="infra-production")

    def _dotnet(self, line, app="chat-svc"):
        return self._dropped(line, app, scope="overflow-apps", namespace="apps-production")

    # -- OpenObserve internals --------------------------------------------------------------

    def test_openobserve_internal_info_lines_are_dropped(self):
        lines = (
            "%s INFO search::datafusion::merge: [trace_id merge_parquet_files] \nSortExec: expr=[__hash__@0 ASC]" % TS,
            "%s INFO search::datafusion::peak_memory_pool: [trace_id 0123] pool usage 12 MB" % TS,
            "%s INFO openobserve_jobs::job::files::pack: packed 3 files" % TS,
            "%s INFO search_service::cluster::flight: [trace_id 0123] flight search done" % TS,
        )
        for line in lines:
            with self.subTest(line=line[:90]):
                self.assertTrue(self._oo(line), "must be dropped")

    def test_openobserve_internal_warn_error_and_other_info_are_kept(self):
        kept = (
            "%s ERROR openobserve_core::metrics::otlp: ingest failed MemoryTableOverflowError" % TS,
            "%s WARN search::datafusion::merge: [trace_id 0123] merge slow" % TS,
            "%s ERROR search::datafusion::merge: [trace_id 0123] merge failed" % TS,
            "%s WARN openobserve_jobs::job::files::pack: pack retry" % TS,
            "%s ERROR search_service::cluster::flight: flight failed" % TS,
            "%s INFO openobserve: starting server on 0.0.0.0:5080" % TS,
        )
        for line in kept:
            with self.subTest(line=line[:90]):
                self.assertFalse(self._oo(line), "must be kept")

    def test_openobserve_internal_noise_of_other_apps_is_kept(self):
        line = "%s INFO search::datafusion::merge: [trace_id 0123] merged" % TS
        self.assertTrue(self._oo(line))
        self.assertFalse(self._dropped(line, "openobserve"))

    # -- RabbitMQ connection lifecycle ------------------------------------------------------

    def test_rabbitmq_connection_lifecycle_info_lines_are_dropped(self):
        pre = "2026-12-19T13:00:08.123+00:00 [info] <0.9056817.0> "
        bodies = (
            "accepting AMQP connection 10.42.0.108:33714 -> 10.42.0.139:5672",
            "closing AMQP connection (10.42.0.44:44970 -> 10.42.0.139:5672, vhost: 'overflow-production', "
            "user: 'admin', duration: '2ms')",
            "User 'admin' authenticated successfully",
            "connection 10.42.0.108:33714 -> 10.42.0.139:5672: user 'admin' authenticated and granted "
            "access to vhost 'overflow-staging'",
        )
        for body in bodies:
            for suffix in ("", "\x1b[0m\n"):
                with self.subTest(body=body[:50], suffix=repr(suffix)):
                    self.assertTrue(self._rmq(pre + body + suffix), "must be dropped")

    def test_rabbitmq_other_levels_and_info_lines_are_kept(self):
        pre = "2026-12-19T13:00:08.123+00:00 [%s] <0.9056817.0> "
        kept = (
            pre % "warning" + "closing AMQP connection (10.42.0.44:44970 -> 10.42.0.139:5672): client unexpectedly closed",
            pre % "error" + "accepting AMQP connection 10.42.0.108:33714 -> 10.42.0.139:5672 failed",
            pre % "notice" + "User 'admin' authenticated successfully",
            pre % "info" + "Starting RabbitMQ 3.13.7 on Erlang 26.2 node rabbit@rabbitmq-0",
            pre % "info" + "queue 'orders' in vhost 'overflow-production' declared",
        )
        for line in kept:
            with self.subTest(line=line[:90]):
                self.assertFalse(self._rmq(line), "must be kept")

    def test_rabbitmq_lifecycle_lines_of_other_apps_are_kept(self):
        line = "2026-12-19T13:00:08.123+00:00 [info] <0.1.0> accepting AMQP connection 10.42.0.1:1 -> 10.42.0.2:5672"
        self.assertTrue(self._rmq(line))
        self.assertFalse(self._dropped(line, "rabbitmq-exporter"))

    # -- .NET Polly success noise -----------------------------------------------------------

    ATTEMPT = ("      Execution attempt. Source: '-standard//Standard-Retry', Operation Key: '', Result: '200', "
               "Handled: '%s', Attempt: '0', Execution Time: 0.4805ms")
    EXECUTED = ("      Resilience pipeline executed. Source: '-standard/', Operation Key: '', Result: '200', "
                "Execution Time: 0.5089ms")

    def test_polly_success_lines_are_dropped(self):
        lines = ("info: Polly[2]\n", "info: Polly[3]\n", self.ATTEMPT % "False", self.EXECUTED)
        for line in lines:
            with self.subTest(line=line[:50]):
                self.assertTrue(self._dotnet(line), "must be dropped")

    def test_polly_noise_is_dropped_for_any_dotnet_service_name(self):
        for app in ("chat-svc", "billing-svc"):
            with self.subTest(app=app):
                self.assertTrue(self._dotnet("info: Polly[2]\n", app=app))

    def test_polly_failures_and_other_info_lines_are_kept(self):
        kept = (
            "warn: Polly[1]\n",
            "fail: Polly[0]\n",
            "fail: Microsoft.AspNetCore.Server.Kestrel[13]\n",
            self.ATTEMPT % "True",
            "info: Microsoft.AspNetCore.Hosting.Diagnostics[1]\n",
        )
        for line in kept:
            with self.subTest(line=line[:50]):
                self.assertFalse(self._dotnet(line), "must be kept")

    def test_polly_text_of_non_dotnet_apps_is_kept(self):
        for line in ("info: Polly[2]\n", self.ATTEMPT % "False", self.EXECUTED):
            with self.subTest(line=line[:50]):
                self.assertTrue(self._dotnet(line))
                self.assertFalse(self._dropped(line, "ollama"), "must be kept")


class JobControllerAppLabelTests(AppLabelStabilityTests):

    def test_cronjob_run_suffix_is_stripped(self):
        self.assertEqual(self._app({}, "openobserve-heartbeat-29961397"), "openobserve-heartbeat")
        self.assertEqual(self._app({}, "nightly-backup-1766148000"), "nightly-backup")

    def test_names_without_numeric_run_suffix_are_unchanged(self):
        for name in ("redis", "postgres", "redis-master-0", "job-12345", "svc-v2"):
            with self.subTest(name=name):
                self.assertEqual(self._app({}, name), name)

    def test_labels_still_win_over_job_suffix_stripping(self):
        self.assertEqual(self._app({"app": "heartbeat"}, "openobserve-heartbeat-29961397"), "heartbeat")


class LogDocsAndRbacTests(unittest.TestCase):

    def test_observability_doc_says_dotnet_logs_come_from_stdout(self):
        text = _read(os.path.join(REPO_ROOT, "docs", "OBSERVABILITY.md"))
        self.assertNotIn("Do not enable tailing for .NET services", text)
        found = [ln for ln in text.splitlines() if ".NET" in ln and "stdout" in ln.lower()
                 and "OTLP" in ln and "traces" in ln.lower() and "metrics" in ln.lower()]
        self.assertTrue(found, "docs/OBSERVABILITY.md must state that .NET logs come from stdout while "
                               "traces and metrics come from OTLP")

    def test_values_comment_no_longer_drops_dotnet_pods(self):
        text = _read(VALUES_PATH)
        start = text.index("SECTION 4")
        section = text[start:text.index('discovery.relabel "pod_logs"', start)]
        flat = re.sub(r"\s*\n\s*//\s*", " ", section).lower()
        self.assertNotIn("drop them in", flat)
        self.assertNotIn("ship logs via otlp", flat)
        self.assertNotIn("duplicate", flat)

    def test_cluster_role_reads_events_and_pod_logs(self):
        text = _read(VALUES_PATH)
        rules = re.split(r"(?m)^\s*- (?=apiGroups)", text[text.index("extraClusterRoleRules"):])
        granting = [r for r in rules if re.search(r"(?m)^\s*- events\s*$", r)]
        self.assertTrue(granting, "a cluster role rule must list events")
        for rule in granting:
            for verb in ("get", "list", "watch"):
                self.assertRegex(rule, r"verbs:.*\"%s\"" % verb)
        self.assertTrue([r for r in rules if re.search(r"(?m)^\s*- pods/log\s*$", r)])


if __name__ == "__main__":
    unittest.main()
