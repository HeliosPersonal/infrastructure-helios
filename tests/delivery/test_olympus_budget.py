import json
import re
import unittest

import olympus_support as s

# Catalogue entries without a default that production leaves unset on purpose.
OMITTED = {
    "olympus-api": {
        "OLYMPUS_FIXTURE_COST", "OLYMPUS_GITHUB_WEBHOOK_SECRET_PREVIOUS", "OTEL_RESOURCE_ATTRIBUTES",
        "OTEL_SDK_DISABLED", "OTEL_SERVICE_NAME"},
    "olympus-orchestrator": {
        "OLYMPUS_FIXTURE_KUBE_TOKEN_FILE", "OLYMPUS_FIXTURE_KUBE_URL", "OLYMPUS_ORCH_EXECUTOR",
        "OLYMPUS_ORCH_WORKER_ID", "OTEL_RESOURCE_ATTRIBUTES", "OTEL_SDK_DISABLED", "OTEL_SERVICE_NAME"},
    "olympus-admin": set(),
}
TELEGRAM_ONLY = {"OLYMPUS_TELEGRAM_BOT_USERNAME", "OLYMPUS_OWNER_CHANNEL_KEY"}
SA_FILES = ["/var/run/secrets/kubernetes.io/serviceaccount/%s" % f for f in ("ca.crt", "token")]


class OlympusBudgetTests(unittest.TestCase):

    def setUp(self):
        self.objs = s.objects()

    def container(self, name, objs=None):
        return s.pod_spec((objs or self.objs)["Deployment/olympus/%s" % name])["containers"][0]

    def all_workloads(self):
        return dict(s.workloads(self.objs),
                    admin=s.fixture_object("olympus-admin-pod.json.tftpl"),
                    migrate=s.fixture_object("olympus-migrate-job.json.tftpl"))

    def test_pool_sum_within_role_limit(self):
        pools = [int(s.env_of(self.container(n), self.objs)["OLYMPUS_DB_POOL_MAX"][1])
                 for n in ("olympus-api", "olympus-orchestrator")]
        self.assertEqual(pools, [8, 8])
        self.assertLessEqual(sum(pools), 20 - 4)

    def test_api_gets_database_url_not_migrator_url(self):
        env = s.env_of(self.container("olympus-api"), self.objs)
        self.assertEqual(env["OLYMPUS_DATABASE_URL"], ("secret", "olympus-secrets/database-url"))
        refs = s.secret_refs(self.objs["Deployment/olympus/olympus-api"])
        self.assertNotIn(("olympus-secrets", "migrator-database-url"), refs)
        self.assertNotIn(("olympus-secrets", "github-app-private-key"), refs)
        self.assertNotIn("olympus-backup", {name for name, _ in refs})
        for obj in self.objs.values():
            self.assertNotIn("migrator-database-url", json.dumps(obj))

    def test_orchestrator_is_only_holder_of_github_app_private_key(self):
        holders = [k for k, v in self.all_workloads().items()
                   if ("olympus-secrets", "github-app-private-key") in s.secret_refs(v)]
        self.assertEqual(holders, ["Deployment/olympus/olympus-orchestrator"])

    def test_every_secret_ref_is_in_the_contract_table(self):
        for overrides in (None, s.telegram_on(), s.observation_off()):
            for name, key in s.secret_refs(list(s.objects(overrides).values())):
                self.assertIn(key, s.render.SECRET_REFS[name])
        for name in ("olympus-admin-pod.json.tftpl", "olympus-migrate-job.json.tftpl"):
            for secret, key in s.secret_refs(s.fixture_object(name)):
                self.assertIn(key, s.render.SECRET_REFS[secret])

    def test_telegram_secret_comes_from_infisical_telegram_path(self):
        self.assertIn(("olympus-telegram", "bot-token"),
                      s.secret_refs(self.objs["Deployment/olympus/olympus-telegram"]))
        text = s.read("terraform", "olympus.tf")
        self.assertRegex(text, r"olympus-telegram.*bot-token.*/telegram.*OLYMPUS_TELEGRAM_BOT_TOKEN")

    def test_no_secret_object_with_data_is_rendered(self):
        self.assertFalse([v for v in self.objs.values() if v["kind"] == "Secret"])

    def test_every_container_has_requests_and_limits(self):
        expected = {
            "olympus-api": ("100m", "128Mi", "500m", "256Mi"),
            "olympus-orchestrator": ("100m", "128Mi", "500m", "384Mi"),
            "olympus-telegram": ("50m", "64Mi", "200m", "128Mi"),
            "olympus-backup": ("100m", "128Mi", "500m", "512Mi"),
            "olympus-egress-proxy": ("50m", "64Mi", "200m", "128Mi")}
        workloads = self.all_workloads()
        for key, obj in workloads.items():
            for container in s.containers(s.pod_spec(obj)):
                with self.subTest(workload=key):
                    res = container["resources"]
                    for side in ("requests", "limits"):
                        self.assertLessEqual({"cpu", "memory"}, set(res[side]))
                    if key.startswith(("Deployment", "CronJob")):
                        self.assertEqual(
                            (res["requests"]["cpu"], res["requests"]["memory"],
                             res["limits"]["cpu"], res["limits"]["memory"]),
                            expected[obj["metadata"]["name"]])

    def test_priority_classes_are_negative_and_workloads_use_them(self):
        text = s.read("terraform", "olympus.tf")
        values = dict(re.findall(r'name\s*=\s*"(olympus-[a-z-]+)"\s*\}\s*value\s*=\s*(-\d+)', text))
        self.assertEqual(values, {"olympus-control-plane": "-100", "olympus-agent-job": "-200"})
        for key, obj in self.all_workloads().items():
            self.assertEqual(s.pod_spec(obj)["priorityClassName"], "olympus-control-plane", key)

    def quota(self, name, namespace):
        return self.objs["ResourceQuota/%s/%s" % (namespace, name)]["spec"]["hard"]

    def test_agents_namespace_has_quota_and_limitrange(self):
        self.assertEqual(self.quota("olympus-agents-quota", "olympus-agents"), {
            "pods": "10", "requests.cpu": "3", "requests.memory": "6Gi", "limits.cpu": "10",
            "limits.memory": "20Gi", "requests.ephemeral-storage": "40Gi", "count/jobs.batch": "40"})
        limit = self.objs["LimitRange/olympus-agents/olympus-agents-limits"]["spec"]["limits"][0]
        self.assertEqual(limit, {"type": "Container", "defaultRequest": {"cpu": "250m", "memory": "512Mi"},
                                 "default": {"cpu": "1", "memory": "2Gi"}, "max": {"cpu": "2", "memory": "4Gi"}})

    def test_olympus_namespace_has_quota_and_limitrange(self):
        quota = self.quota("olympus-quota", "olympus")
        self.assertEqual(quota, {
            "requests.cpu": "1", "requests.memory": "1Gi", "limits.cpu": "3", "limits.memory": "3Gi",
            "pods": "15", "persistentvolumeclaims": "3", "requests.storage": "70Gi"})
        limit = self.objs["LimitRange/olympus/olympus-limits"]["spec"]["limits"][0]
        self.assertEqual(limit, {"type": "Container", "defaultRequest": {"cpu": "50m", "memory": "64Mi"},
                                 "default": {"cpu": "500m", "memory": "256Mi"},
                                 "max": {"cpu": "1", "memory": "1Gi"}})
        for side in ("requests", "limits"):
            for resource in ("cpu", "memory"):
                total = sum(s.quantity(c["resources"][side][resource])
                            for k, v in s.workloads(self.objs).items() if "/olympus/" in k
                            for c in s.containers(s.pod_spec(v)))
                self.assertLessEqual(total, s.quantity(quota["%s.%s" % (side, resource)]))

    def test_pod_security_labels(self):
        blocks = s.tf_blocks(s.read("terraform", "olympus.tf"), "resource")
        for name, level in (("olympus", "baseline"), ("olympus_agents", "restricted")):
            self.assertRegex(blocks["kubernetes_namespace_v1 %s" % name],
                             r'"pod-security.kubernetes.io/enforce"\s*=\s*"%s"' % level)

    def test_required_settings_and_secret_refs_match_readers(self):
        catalogue = json.loads(s.source("docs/features/agent-delivery/runtime-settings.json"))["binaries"]
        admin = s.fixture_object("olympus-admin-pod.json.tftpl")
        for telegram, observation in ((False, True), (True, True), (False, False)):
            overrides = dict(s.telegram_on() if telegram else {}, **({} if observation else s.observation_off()))
            objs = s.objects(overrides)
            resolved = {
                "olympus-api": s.env_of(self.container("olympus-api", objs), objs),
                "olympus-orchestrator": s.env_of(self.container("olympus-orchestrator", objs), objs),
                "olympus-admin": s.env_of(s.pod_spec(admin)["containers"][0], objs)}
            for binary, env in resolved.items():
                entry = catalogue[binary]
                known = {e["name"]: e for e in entry["environment"]}
                pairs = {p["name"]: p["source"] for p in entry["secret_keys"]}
                self.assertEqual(sorted(set(env) - set(known)), [], "unclassified in %s" % binary)
                for name, e in known.items():
                    with self.subTest(binary=binary, name=name, telegram=telegram, observation=observation):
                        if name in env:
                            kind, value = env[name]
                            self.assertEqual(kind == "secret", name in pairs)
                            if kind == "secret":
                                self.assertEqual(value, pairs[name])
                            elif e["required_in_live"]:
                                self.assertTrue(value)
                        else:
                            self.assertFalse(e["required_in_live"])
                            conditional = (name in TELEGRAM_ONLY and not telegram) or (
                                name == "OLYMPUS_OPENOBSERVE_AUTH" and not observation)
                            self.assertTrue(e["default"] is not None or name in OMITTED[binary] or conditional,
                                            "%s has no disposition" % name)
                self.assertEqual(entry["database_roles"], ["olympus_app"])
            orch = resolved["olympus-orchestrator"]
            self.assertEqual("OLYMPUS_OPENOBSERVE_AUTH" in orch, observation)
            self.assertEqual(bool(orch["OLYMPUS_OPENOBSERVE_URL"][1]), observation)
            self.assertEqual(catalogue["olympus-orchestrator"]["projected_files"], SA_FILES)
            self.assertEqual(catalogue["olympus-api"]["projected_files"], [])
            for name, mounted in (("olympus-api", False), ("olympus-orchestrator", True)):
                account = objs["ServiceAccount/olympus/%s" % name]["automountServiceAccountToken"]
                self.assertEqual(account, mounted)

        api = s.env_of(self.container("olympus-api"), self.objs)
        orch = s.env_of(self.container("olympus-orchestrator"), self.objs)
        for env in (api, orch):
            self.assertEqual(env["OLYMPUS_REPO_CACHE"][1], "/var/lib/olympus/delivery/mirrors")
            self.assertEqual(env["OLYMPUS_WORKTREE_ROOT"][1], "/var/lib/olympus/delivery/worktrees")
        self.assertEqual(orch["OLYMPUS_DELIVERY_SCRATCH_ROOT"][1], "/var/lib/olympus/delivery/scratch")
        self.assertEqual(orch["OLYMPUS_RELEASE_DISPATCH"][1], "github")
        self.assertEqual(orch["OLYMPUS_OPENOBSERVE_ORG"][1], "production")
        self.assertRegex(orch["OLYMPUS_GITHUB_APP_INSTALLATION_ID"][1], r"^[1-9]\d*$")
        self.assertRegex(orch["OLYMPUS_AGENT_IMAGE"][1], r"@sha256:[0-9a-f]{64}$")
        self.assertEqual(api["OLYMPUS_WEBHOOK_INGRESS_ATTESTATION"][1], "authenticated-source-and-protected-headers")
        self.assertEqual(api["OLYMPUS_GITHUB_OIDC_JWKS_URL"][1],
                         "https://token.actions.githubusercontent.com/.well-known/jwks")

        gateway = s.source("crates/olympus-integrations/src/telegram/settings.rs")
        names = dict(re.findall(r'const (\w+): &str = "(OLYMPUS_\w+)";', gateway))
        required = {names[c] for c in re.findall(r"required\((\w+)\)", gateway)}
        self.assertEqual(set(s.env_of(self.container("olympus-telegram"), self.objs)), required)

        script = s.source("deploy/docker/backup/backup.sh")
        backup = s.env_of(s.pod_spec(self.objs["CronJob/olympus/olympus-backup"])["containers"][0], self.objs)
        # The off-node copy is optional for the script (ARCH-31, T22) and always wired here.
        self.assertIn("${OLYMPUS_BACKUP_AZURE_SAS_URL:-}", script)
        # Optional in the script, set by Helios so a set without the Azure copy fails.
        self.assertEqual(backup["OLYMPUS_BACKUP_REQUIRE_AZURE"], ("value", "1"))
        self.assertEqual(set(backup) - {"OLYMPUS_BACKUP_REQUIRE_AZURE"}, set(re.findall(r'\$\{(OLYMPUS_\w+):\?', script))
                         | {"OLYMPUS_BACKUP_AZURE_SAS_URL"})
        self.assertEqual(backup["OLYMPUS_BACKUP_AZURE_SAS_URL"], ("secret", "olympus-backup/azure-sas-url"))
        self.assertEqual(backup["OLYMPUS_BACKUP_DATABASE_URL"], ("secret", "olympus-backup/database-url"))
        self.assertEqual(backup["OLYMPUS_BACKUP_AGE_RECIPIENT"], ("secret", "olympus-backup/age-recipient"))
        self.assertIn("olympus_backup", script)

        migrator = s.source("crates/olympus-migrate/src/main.rs")
        job = s.env_of(s.pod_spec(s.fixture_object("olympus-migrate-job.json.tftpl"))["containers"][0], self.objs)
        self.assertEqual(set(job), {"OLYMPUS_ENV", "OLYMPUS_BACKUP_ROOT", "OLYMPUS_MIGRATOR_DATABASE_URL"})
        for name in job:
            self.assertIn(name, migrator)


if __name__ == "__main__":
    unittest.main()
