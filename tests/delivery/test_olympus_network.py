import ipaddress
import json
import re
import unittest

import olympus_support as s

PRIVATE = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "127.0.0.0/8"]
ALLOWLIST = [".anthropic.com", ".claude.ai", ".crates.io", "registry.npmjs.org",
             "pypi.org", "files.pythonhosted.org", "api.nuget.org"]


def selects(selector, labels):
    for expr in selector.get("matchExpressions", []):
        assert expr["operator"] == "In"
        if labels.get(expr["key"]) not in expr["values"]:
            return False
    return all(labels.get(k) == v for k, v in selector.get("matchLabels", {}).items())


class OlympusNetworkTests(unittest.TestCase):

    def setUp(self):
        self.objs = s.objects()
        self.boundary = json.loads(s.source("tests/fixtures/agent-jobs/boundary.json"))
        self.job = json.loads(s.source("tests/fixtures/agent-jobs/golden/job-developer.json"))

    def policy(self, namespace, name):
        return self.objs["NetworkPolicy/%s/%s" % (namespace, name)]["spec"]

    def rules(self, namespace, labels, direction):
        found = []
        for obj in self.objs.values():
            if obj["kind"] != "NetworkPolicy" or obj["metadata"]["namespace"] != namespace:
                continue
            if selects(obj["spec"]["podSelector"], labels):
                found.extend(obj["spec"].get(direction, []))
        return found

    def assert_default_deny(self, namespace):
        spec = self.policy(namespace, "default-deny")
        self.assertEqual(spec, {"podSelector": {}, "policyTypes": ["Ingress", "Egress"]})

    def public_blocks(self, rule):
        return [p["ipBlock"] for p in rule["to"] if p.get("ipBlock", {}).get("cidr") == "0.0.0.0/0"]

    def admission(self):
        return self.objs["ValidatingAdmissionPolicy//olympus-agent-node"]["spec"]

    def test_no_workload_asks_for_a_placement_of_its_own(self):
        for key, obj in s.workloads(self.objs).items():
            for field in ("tolerations", "nodeSelector", "nodeName"):
                self.assertNotIn(field, s.pod_spec(obj), key)

    def test_admission_policy_requires_only_the_priority_class_of_agent_jobs(self):
        spec = self.admission()
        self.assertEqual(len(spec["validations"]), 1)
        expression = spec["validations"][0]["expression"]
        for part in ("object.metadata.namespace == 'olympus-agents'",
                     "object.metadata.labels['olympus/role'] == 'agent-job'",
                     "object.spec.priorityClassName == 'olympus-agent-job'"):
            self.assertIn(part, expression)
        for part in ("toleration", "nodeSelector", "nodeName", "olympus/agents'"):
            self.assertNotIn(part, expression)
        match = spec["matchConstraints"]["resourceRules"][0]
        self.assertEqual((match["resources"], match["operations"]), (["pods"], ["CREATE", "UPDATE"]))
        self.assertEqual(spec["failurePolicy"], "Fail")

    def test_admission_policy_is_deny_action(self):
        binding = self.objs["ValidatingAdmissionPolicyBinding//olympus-agent-node"]["spec"]
        self.assertEqual(binding, {"policyName": "olympus-agent-node", "validationActions": ["Deny"]})

    def test_agents_namespace_default_deny_both_directions(self):
        self.assert_default_deny("olympus-agents")

    def test_olympus_namespace_default_deny(self):
        self.assert_default_deny("olympus")

    def test_agent_pods_egress_only_proxy_and_olympus_api(self):
        rules = self.rules("olympus-agents", self.boundary["pod_labels"], "egress")
        flat = sorted((json.dumps(r["to"], sort_keys=True), [p["port"] for p in r["ports"]]) for r in rules)
        self.assertEqual(flat, sorted([
            (json.dumps([{"podSelector": {"matchLabels": {"app": "olympus-egress-proxy"}}}], sort_keys=True), [3128]),
            (json.dumps([{"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "olympus"}},
                          "podSelector": {"matchLabels": {"app": "olympus-api"}}}], sort_keys=True), [8081])]))

    def test_api_ingress_separates_agent_port(self):
        rules = self.rules("olympus", {"app": "olympus-api"}, "ingress")
        actual = [(source, [p["port"] for p in rule["ports"]])
                  for rule in rules for source in rule["from"]]
        self.assertCountEqual(actual, [
            ({"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "ingress"}}}, [8080]),
            ({"podSelector": {"matchLabels": {"app": "olympus-telegram"}}}, [8080]),
            ({"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "olympus-agents"}},
              "podSelector": {"matchLabels": self.boundary["pod_labels"]}}, [8081]),
        ])

    def test_agent_pods_have_no_postgres_or_k8s_api_route(self):
        for rule in self.rules("olympus-agents", self.boundary["pod_labels"], "egress"):
            self.assertTrue(rule.get("to") and rule.get("ports"), "an open rule")
            text = json.dumps(rule)
            self.assertNotIn("ipBlock", text)
            for port in rule["ports"]:
                self.assertNotIn(port["port"], (5432, 443, 6443))

    def test_telegram_egress_is_api_and_public_443_only(self):
        rules = self.rules("olympus", {"app": "olympus-telegram"}, "egress")
        ports = sorted(p["port"] for r in rules for p in r["ports"])
        self.assertEqual(ports, [53, 53, 443, 8080])
        public = [r for r in rules if r["ports"][0]["port"] == 443][0]
        self.assertEqual(self.public_blocks(public), [{"cidr": "0.0.0.0/0", "except": PRIVATE}])

    def test_backup_egress_is_postgres_and_public_443(self):
        rules = self.rules("olympus", {"app": "olympus-backup"}, "egress")
        self.assertEqual(sorted(p["port"] for r in rules for p in r["ports"]), [53, 53, 443, 5432])
        public = [r for r in rules if r["ports"][0]["port"] == 443][0]
        self.assertEqual(public["to"], [{"ipBlock": {"cidr": "0.0.0.0/0", "except": PRIVATE}}])
        self.assertEqual(public["ports"], [{"protocol": "TCP", "port": 443}])

    def test_proxy_config_denies_by_default_and_allows_only_listed_domains(self):
        data = self.objs["ConfigMap/olympus-agents/olympus-egress-proxy-config"]["data"]
        lines = [line for line in data["squid.conf"].splitlines() if line.strip()]
        self.assertEqual(lines, [
            "max_filedescriptors 4096", "http_port 3128", "acl SSL_ports port 443", "acl CONNECT method CONNECT",
            "http_access deny CONNECT !SSL_ports", 'acl allowed dstdomain "/etc/squid/allowlist.txt"',
            "http_access allow allowed", "http_access deny all", "access_log stdio:/dev/stdout"])
        self.assertEqual([l for l in lines if l.startswith("http_access")][-1], "http_access deny all")
        allowed = data["allowlist.txt"].split()
        self.assertEqual(allowed, ALLOWLIST)
        self.assertNotIn(".", allowed)

    def test_proxy_allowlist_has_no_entry_covered_by_a_dot_prefixed_entry(self):
        # Squid rejects overlapping dstdomain entries: ".d" already covers "d" and every "x.d".
        allowed = self.objs["ConfigMap/olympus-agents/olympus-egress-proxy-config"]["data"]["allowlist.txt"].split()
        covered = [(entry, wide) for entry in allowed for wide in allowed
                   if wide != entry and wide.startswith(".") and (entry == wide[1:] or entry.endswith(wide))]
        self.assertEqual(covered, [])

    def test_orchestrator_and_api_agree_that_there_is_no_http_route_between_them(self):
        # The orchestrator never calls the API: it has no API URL of its own (OLYMPUS_AGENT_API_URL is
        # only written into agent Jobs). Neither side of the network policy may open the route.
        orchestrator = {"app": "olympus-orchestrator"}
        egress = [r for r in self.rules("olympus", orchestrator, "egress")
                  if any(p.get("podSelector") and selects(p["podSelector"], {"app": "olympus-api"}) for p in r["to"])]
        ingress = [peer for r in self.rules("olympus", {"app": "olympus-api"}, "ingress") for peer in r["from"]
                   if "namespaceSelector" not in peer and selects(peer["podSelector"], orchestrator)]
        self.assertEqual((egress, ingress), ([], []))

    def test_proxy_egress_excludes_private_ranges(self):
        rules = self.rules("olympus-agents", {"app": "olympus-egress-proxy"}, "egress")
        public = [r for r in rules if self.public_blocks(r)]
        self.assertEqual(len(public), 1)
        self.assertEqual([p["port"] for p in public[0]["ports"]], [443, 80])
        self.assertEqual(self.public_blocks(public[0]), [{"cidr": "0.0.0.0/0", "except": PRIVATE}])

    def test_only_proxy_ingress_from_agent_pods(self):
        rules = self.rules("olympus-agents", {"app": "olympus-egress-proxy"}, "ingress")
        self.assertEqual(rules, [{"from": [{"podSelector": {"matchLabels": self.boundary["pod_labels"]}}],
                                  "ports": [{"protocol": "TCP", "port": 3128}]}])
        self.assertEqual(self.rules("olympus-agents", self.boundary["pod_labels"], "ingress"), [])

    def test_dns_targets_proxy_pods_only(self):
        self.assertEqual(self.policy("olympus-agents", "allow-dns")["podSelector"],
                         {"matchLabels": {"app": "olympus-egress-proxy"}})
        for namespace in ("olympus", "olympus-agents"):
            rule = self.policy(namespace, "allow-dns")["egress"][0]
            self.assertEqual(rule["to"][0]["podSelector"], {"matchLabels": {"k8s-app": "kube-dns"}})
            self.assertEqual(sorted((p["protocol"], p["port"]) for p in rule["ports"]), [("TCP", 53), ("UDP", 53)])

    def test_otlp_egress_matches_collector(self):
        def targets(app, port):
            return [r["to"] for r in self.rules("olympus", {"app": app}, "egress")
                    if port in [p["port"] for p in r["ports"]]]
        collector = [[{"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "monitoring"}},
                       "podSelector": {"matchLabels": {"app.kubernetes.io/instance": "grafana-alloy"}}}]]
        for app in ("olympus-api", "olympus-orchestrator"):
            self.assertEqual(targets(app, 4318), collector)
        self.assertEqual(targets("olympus-api", 5080), [])
        self.assertEqual(len(targets("olympus-orchestrator", 5080)), 1)
        for app in ("olympus-telegram", "olympus-backup"):
            self.assertEqual(targets(app, 4318) + targets(app, 5080), [])
        ingress = self.policy("monitoring", "olympus-openobserve-ingress")
        self.assertEqual(ingress["podSelector"], {"matchLabels": {"app.kubernetes.io/name": "openobserve-standalone"}})
        self.assertEqual(ingress["ingress"], [{"from": [{
            "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "olympus"}},
            "podSelector": {"matchLabels": {"app": "olympus-orchestrator"}}}],
            "ports": [{"protocol": "TCP", "port": 5080}]}])
        self.assertIn("http://grafana-alloy.monitoring.svc.cluster.local:4318",
                      s.read("terraform", "outputs.tf"))

    def test_one_off_pods_reach_postgres_only(self):
        for name in ("olympus-admin-pod.json.tftpl", "olympus-migrate-job.json.tftpl"):
            obj = s.fixture_object(name)
            labels = obj["metadata"]["labels"] if obj["kind"] == "Pod" else s.pod_labels(obj)
            ports = sorted(p["port"] for r in self.rules("olympus", labels, "egress") for p in r["ports"])
            self.assertEqual(ports, [53, 53, 5432])

    def test_golden_job_matches_boundaries(self):
        template = self.job["spec"]["template"]
        self.assertEqual(self.job["metadata"]["namespace"], self.boundary["namespace"])
        self.assertLessEqual(self.boundary["pod_labels"].items(), template["metadata"]["labels"].items())
        self.assertEqual(template["spec"]["priorityClassName"], self.boundary["priority_class"])
        for field in ("tolerations", "nodeSelector", "nodeName"):
            self.assertNotIn(field, template["spec"])
        limit = self.objs["LimitRange/olympus-agents/olympus-agents-limits"]["spec"]["limits"][0]["max"]
        self.assertEqual(limit, self.boundary["container_max"])
        spec = template["spec"]
        check = json.loads(s.source("tests/fixtures/agent-jobs/golden/job-checks.json"))["spec"]["template"]["spec"]
        for container in s.containers(spec) + s.containers(check):
            for resource, value in limit.items():
                self.assertLessEqual(s.quantity(container["resources"]["limits"][resource]), s.quantity(value))
        hard = self.objs["ResourceQuota/olympus-agents/olympus-agents-quota"]["spec"]["hard"]
        proxy = s.pod_spec(self.objs["Deployment/olympus-agents/olympus-egress-proxy"])["containers"][0]
        for side, resource in (("requests", "cpu"), ("requests", "memory"), ("limits", "cpu"),
                               ("limits", "memory"), ("requests", "ephemeral-storage")):
            def amount(c):
                return s.quantity(c["resources"][side][resource])

            def footprint(pod):
                sidecars, peak = 0, 0
                for init in pod["initContainers"]:
                    if init.get("restartPolicy") == "Always":
                        sidecars += amount(init)
                    else:
                        peak = max(peak, sidecars + amount(init))
                return max(peak, sidecars + sum(amount(c) for c in pod["containers"]))

            name = "%s.%s" % (side, resource)
            # Two developer pods and one check pod run side by side with the proxy.
            self.assertLessEqual(2 * footprint(spec) + footprint(check) + amount(proxy),
                                 s.quantity(hard[name]), name)

    def test_agent_service_ips_match_job_configuration(self):
        env = s.env_of(s.pod_spec(self.objs["Deployment/olympus/olympus-orchestrator"])["containers"][0], self.objs)
        api = self.objs["Service/olympus/olympus-api"]["spec"]
        proxy = self.objs["Service/olympus-agents/olympus-egress-proxy"]["spec"]
        self.assertEqual(env["OLYMPUS_AGENT_API_IP"][1], api["clusterIP"])
        self.assertEqual(env["OLYMPUS_AGENT_PROXY_IP"][1], proxy["clusterIP"])
        self.assertNotEqual(api["clusterIP"], proxy["clusterIP"])
        for address in (api["clusterIP"], proxy["clusterIP"]):
            ipaddress.IPv4Address(address)
        self.assertEqual(proxy["ports"][0]["port"], self.boundary["proxy_port"])
        self.assertEqual({p["name"]: p["port"] for p in api["ports"]}["agent"], self.boundary["api_port"])

    def test_job_and_release_roles_match_declared_verbs(self):
        role = self.objs["Role/olympus-agents/olympus-job-runner"]["rules"]
        self.assertEqual({(tuple(r["apiGroups"]), tuple(r["resources"])): r["verbs"] for r in role}, {
            (("batch",), ("jobs",)): ["get", "list", "watch", "create", "delete"],
            (("",), ("pods",)): ["get", "list", "watch"],
            (("",), ("pods/log",)): ["get"],
            (("",), ("secrets",)): self.boundary["secret_verbs"]})
        binding = self.objs["RoleBinding/olympus-agents/olympus-job-runner"]
        self.assertEqual(binding["subjects"], [
            {"kind": "ServiceAccount", "name": "olympus-orchestrator", "namespace": "olympus"}])
        self.assertEqual(binding["roleRef"]["name"], "olympus-job-runner")
        expected = json.loads(s.read("tests", "delivery", "fixtures", "release-role.expected-rules.json"))
        release = json.loads(s.read("deploy", "targets", "constant-learning-release-role.json"))
        self.assertEqual(release.get("rules", release) if isinstance(release, dict) else release, expected)
        deployments = [r for r in expected if r["resources"] == ["deployments"]][0]
        self.assertEqual(deployments["verbs"], ["get", "list", "patch", "update", "watch"])


if __name__ == "__main__":
    unittest.main()
