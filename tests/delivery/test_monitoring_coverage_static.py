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


if __name__ == "__main__":
    unittest.main()
