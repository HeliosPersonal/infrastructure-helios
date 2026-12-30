import re
import unittest

import olympus_support as s

HOOK_PATHS = ["/api/v1/webhooks/github", "/api/v1/machine/ci-results", "/api/v1/machine/release-evidence",
              "/api/v1/machine/release/claim", "/api/v1/machine/release/report"]


def matches(path, rule):
    if rule["pathType"] == "Exact":
        return path == rule["path"]
    prefix = rule["path"].rstrip("/")
    return path == prefix or path.startswith(prefix + "/")


class OlympusIngressTests(unittest.TestCase):

    def setUp(self):
        self.objs = s.objects()
        self.ingresses = {v["metadata"]["name"]: v["spec"] for v in self.objs.values() if v["kind"] == "Ingress"}

    def paths(self, name):
        return self.ingresses[name]["rules"][0]["http"]["paths"]

    def routed(self, name, path):
        return any(matches(path, rule) for rule in self.paths(name))

    def test_portal_ingress_has_only_human_paths(self):
        self.assertEqual([(p["pathType"], p["path"]) for p in self.paths("olympus-portal")], [
            ("Prefix", "/api/v1/auth"), ("Prefix", "/api/v1/projects"), ("Prefix", "/api/v1/members"),
            ("Exact", "/api/v1/integrations"), ("Prefix", "/api/v1/inbox"), ("Prefix", "/api/v1/owner-channel/binding"),
            ("Exact", "/api/v1/owner-channel/preferences"), ("Exact", "/api/v1/owner-channel/pause"),
            ("Exact", "/api/v1/owner-channel/resume"), ("Exact", "/"), ("Prefix", "/assets")])

    def test_postgres_and_artifact_services_are_not_exposed(self):
        for name, spec in self.ingresses.items():
            self.assertNotIn("defaultBackend", spec)
            for path in self.paths(name):
                self.assertEqual(path["backend"], {"service": {"name": "olympus-api", "port": {"number": 8080}}})
        for obj in self.objs.values():
            if obj["kind"] == "Service":
                self.assertEqual(obj["spec"]["type"], "ClusterIP")
                self.assertNotIn("externalIPs", obj["spec"])

    def test_hooks_ingress_has_exact_machine_paths_only(self):
        self.assertEqual([(p["pathType"], p["path"]) for p in self.paths("olympus-hooks")],
                         [("Exact", path) for path in HOOK_PATHS])

    def test_machine_paths_absent_from_portal_host(self):
        for path in HOOK_PATHS + ["/healthz", "/readyz", "/metrics", "/api/v1/machine", "/api/v1/webhooks"]:
            self.assertFalse(self.routed("olympus-portal", path), path)

    def test_only_two_hostnames_are_exposed(self):
        hosts = []
        for spec in self.ingresses.values():
            self.assertEqual(spec["ingressClassName"], "nginx")
            self.assertEqual(spec["tls"][0]["secretName"], "cloudflare-origin")
            hosts += [r["host"] for r in spec["rules"]] + [h for t in spec["tls"] for h in t["hosts"]]
        self.assertEqual(set(hosts), {"olympus.example.test", "olympus-hooks.example.test"})

    def test_allowed_hosts_lists_only_the_two_hosts_and_the_service_name(self):
        data = self.objs["ConfigMap/olympus/olympus-config"]["data"]
        self.assertEqual(data["OLYMPUS_ALLOWED_HOSTS"].split(","), [
            "olympus.example.test", "olympus-hooks.example.test", "olympus-api.olympus.svc.cluster.local:8080",
            "olympus-api.olympus.svc.cluster.local:8081"])
        api = s.pod_spec(self.objs["Deployment/olympus/olympus-api"])["containers"][0]
        for probe in ("readinessProbe", "livenessProbe"):
            self.assertEqual(api[probe]["httpGet"]["path"], "/healthz")
            self.assertIn(api[probe]["httpGet"]["httpHeaders"][0]["value"], data["OLYMPUS_ALLOWED_HOSTS"].split(","))

    def test_agent_heartbeat_path_not_public(self):
        for name in self.ingresses:
            for path in ("/api/v1/agent", "/api/v1/agent/attempts/x/heartbeat"):
                self.assertFalse(self.routed(name, path), "%s %s" % (name, path))

    def test_owner_channel_machine_routes_are_internal(self):
        text = s.source("crates/olympus-api/src/owner_channel/mod.rs")
        paths = re.findall(r'const (?:UPDATES|CLAIM|RESULT|CHANNEL_STATE)_PATH: &str = "([^"]+)";', text)
        self.assertEqual(len(paths), 4)
        for name in self.ingresses:
            for path in paths:
                self.assertFalse(self.routed(name, path.replace("{outbox_id}", "x")), "%s %s" % (name, path))

    def test_webhook_hostname_is_olympus_hooks_and_wildcard_tunnel_covers_it(self):
        self.assertEqual(self.ingresses["olympus-hooks"]["rules"][0]["host"], "olympus-hooks.example.test")
        self.assertIn('hostname = "*.${var.base_domain}"', s.read("terraform", "cloudflared.tf"))
        self.assertRegex(s.read("terraform", "olympus.tf"), r'hook_host\s*=\s*"olympus-hooks\.\$\{var\.base_domain\}"')


if __name__ == "__main__":
    unittest.main()
