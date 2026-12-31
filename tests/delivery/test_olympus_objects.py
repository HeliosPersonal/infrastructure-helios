import unittest

import olympus_support as s


class OlympusObjectTests(unittest.TestCase):

    def setUp(self):
        self.objs = s.objects()

    def deployment(self, name, objs=None, namespace="olympus"):
        return (objs or self.objs)["Deployment/%s/%s" % (namespace, name)]

    def test_api_and_orchestrator_are_separate_deployments(self):
        names = ["olympus-api", "olympus-orchestrator", "olympus-telegram"]
        specs = [s.pod_spec(self.deployment(n)) for n in names]
        self.assertEqual([p["serviceAccountName"] for p in specs], names)
        self.assertEqual(len({p["containers"][0]["image"] for p in specs}), 3)
        for name in ("olympus-api", "olympus-orchestrator"):
            self.assertEqual(self.deployment(name)["spec"]["strategy"], {"type": "Recreate"})
            mounts = {m["name"]: m for m in s.pod_spec(self.deployment(name))["containers"][0]["volumeMounts"]}
            self.assertEqual(mounts["delivery"]["mountPath"], "/var/lib/olympus/delivery")
            self.assertEqual(s.pod_spec(self.deployment(name))["securityContext"]["fsGroup"], 65532)

    def test_agent_listener_is_rendered(self):
        config = self.objs["ConfigMap/olympus/olympus-config"]["data"]
        self.assertEqual(config["OLYMPUS_AGENT_API_BIND"], "0.0.0.0:8081")
        api = s.pod_spec(self.deployment("olympus-api"))["containers"][0]
        self.assertEqual(s.env_of(api, self.objs)["OLYMPUS_AGENT_API_BIND"],
                         ("value", "0.0.0.0:8081"))
        self.assertIn({"name": "agent", "containerPort": 8081}, api["ports"])
        for probe in ("readinessProbe", "livenessProbe"):
            self.assertEqual(api[probe]["httpGet"]["port"], 8080)
        service = self.objs["Service/olympus/olympus-api"]["spec"]
        self.assertEqual({p["name"]: (p["port"], p["targetPort"]) for p in service["ports"]},
                         {"http": (8080, 8080), "agent": (8081, 8081)})
        orchestrator = s.pod_spec(self.deployment("olympus-orchestrator"))["containers"][0]
        self.assertEqual(s.env_of(orchestrator, self.objs)["OLYMPUS_AGENT_API_URL"],
                         ("value", "http://olympus-api.olympus.svc.cluster.local:8081"))

    def test_telegram_workload_has_own_identity_and_no_database_secret(self):
        spec = s.pod_spec(self.deployment("olympus-telegram"))
        self.assertEqual(spec["serviceAccountName"], "olympus-telegram")
        self.assertFalse(self.objs["ServiceAccount/olympus/olympus-telegram"]["automountServiceAccountToken"])
        env = s.env_of(spec["containers"][0], self.objs)
        self.assertEqual(env, {
            "OLYMPUS_API_URL": ("value", "http://olympus-api.olympus.svc.cluster.local:8080"),
            "OLYMPUS_TELEGRAM_BOT_TOKEN": ("secret", "olympus-telegram/bot-token"),
            "OLYMPUS_OWNER_CHANNEL_KEY": ("secret", "olympus-telegram/owner-channel-key")})

    def test_admin_and_migration_fixtures_use_distinct_db_roles(self):
        admin = s.fixture_object("olympus-admin-pod.json.tftpl")
        job = s.fixture_object("olympus-migrate-job.json.tftpl")
        api_image = s.render.load_vars()["api_image"]
        for obj in (admin, job):
            spec = s.pod_spec(obj)
            self.assertEqual(spec["restartPolicy"], "Never")
            self.assertFalse(spec["automountServiceAccountToken"])
            self.assertEqual(spec["containers"][0]["image"], api_image)
        self.assertEqual(s.pod_spec(admin)["containers"][0]["command"], [
            "/usr/local/bin/olympus-admin", "register-project", "--slug", "constant-learning",
            "--name", "Constant Learning"])
        self.assertEqual(s.secret_refs(admin), [("olympus-secrets", "database-url")])
        self.assertEqual(job["spec"]["backoffLimit"], 0)
        container = s.pod_spec(job)["containers"][0]
        self.assertEqual(container["command"], ["/usr/local/bin/olympus-migrate", "up"])
        self.assertEqual(s.secret_refs(job), [("olympus-secrets", "migrator-database-url")])
        backup = [m for m in container["volumeMounts"] if m["mountPath"] == "/var/lib/olympus/backup"]
        self.assertTrue(backup[0]["readOnly"])

    def test_telegram_activation_flag_changes_replica_count(self):
        for overrides, replicas, present in ((None, 0, False), (s.telegram_on(), 1, True)):
            objs = s.objects(overrides)
            self.assertEqual(self.deployment("olympus-telegram", objs)["spec"]["replicas"], replicas)
            env = s.env_of(s.pod_spec(self.deployment("olympus-api", objs))["containers"][0], objs)
            self.assertEqual("OLYMPUS_TELEGRAM_BOT_USERNAME" in env, present)
            self.assertEqual("OLYMPUS_OWNER_CHANNEL_KEY" in env, present)

    def test_workloads_are_hardened(self):
        objs = dict(s.workloads(self.objs),
                    admin=s.fixture_object("olympus-admin-pod.json.tftpl"),
                    migrate=s.fixture_object("olympus-migrate-job.json.tftpl"))
        self.assertEqual(len(objs), 7)
        for key, obj in objs.items():
            with self.subTest(workload=key):
                spec = s.pod_spec(obj)
                self.assertTrue(spec["securityContext"]["runAsNonRoot"])
                self.assertEqual(spec["securityContext"]["seccompProfile"], {"type": "RuntimeDefault"})
                self.assertIsInstance(spec["securityContext"]["runAsUser"], int)
                for field in ("hostNetwork", "hostPID", "hostIPC"):
                    self.assertFalse(spec.get(field, False))
                self.assertFalse([v for v in spec.get("volumes", []) if "hostPath" in v])
                for container in s.containers(spec):
                    context = container["securityContext"]
                    self.assertTrue(context["readOnlyRootFilesystem"])
                    self.assertFalse(context["allowPrivilegeEscalation"])
                    self.assertFalse(context.get("privileged", False))
                    self.assertEqual(context["capabilities"], {"drop": ["ALL"]})

    def test_pvcs_have_expected_sizes_and_are_distinct(self):
        claims = {v["metadata"]["name"]: v["spec"] for v in self.objs.values()
                  if v["kind"] == "PersistentVolumeClaim"}
        self.assertEqual({k: v["resources"]["requests"]["storage"] for k, v in claims.items()},
                         {"olympus-artifacts": "20Gi", "olympus-backup": "40Gi", "olympus-delivery": "10Gi"})
        for spec in claims.values():
            self.assertEqual(spec["accessModes"], ["ReadWriteOnce"])
            self.assertEqual(spec["storageClassName"], "local-path")

    def test_backup_cronjob_schedule_and_policy(self):
        job = self.objs["CronJob/olympus/olympus-backup"]["spec"]
        self.assertEqual((job["schedule"], job["timeZone"], job["concurrencyPolicy"]),
                         ("0 2 * * *", "Etc/UTC", "Forbid"))
        self.assertEqual((job["startingDeadlineSeconds"], job["successfulJobsHistoryLimit"]), (3600, 3))
        # A failed off-node copy must not write a second local set, and a stuck pod must not block
        # the following nights (concurrencyPolicy is Forbid).
        self.assertEqual(job["jobTemplate"]["spec"]["backoffLimit"], 0)
        self.assertEqual(job["jobTemplate"]["spec"]["activeDeadlineSeconds"], 7200)
        container = job["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]
        self.assertRegex(container["image"], r"@sha256:[0-9a-f]{64}$")
        self.assertEqual(container["command"], ["/usr/local/bin/backup.sh"])

    def test_backup_job_takes_the_azure_sas_from_its_secret(self):
        container = s.pod_spec(self.objs["CronJob/olympus/olympus-backup"])["containers"][0]
        env = {e["name"]: e.get("valueFrom") for e in container["env"]}
        self.assertEqual(env["OLYMPUS_BACKUP_AZURE_SAS_URL"],
                         {"secretKeyRef": {"name": "olympus-backup", "key": "azure-sas-url"}})

    def test_backup_suspension_preserves_job_template(self):
        key = "CronJob/olympus/olympus-backup"
        normal = self.objs[key]["spec"]
        suspended = s.objects({"backup_suspended_json": "true"})[key]["spec"]
        self.assertIs(normal["suspend"], False)
        self.assertEqual(suspended, dict(normal, suspend=True))

    def test_backup_job_mounts_artifacts_read_only(self):
        spec = s.pod_spec(self.objs["CronJob/olympus/olympus-backup"])
        claims = {v["name"]: v["persistentVolumeClaim"]["claimName"]
                  for v in spec["volumes"] if "persistentVolumeClaim" in v}
        mounts = {claims[m["name"]]: m for m in spec["containers"][0]["volumeMounts"] if m["name"] in claims}
        self.assertTrue(mounts["olympus-artifacts"]["readOnly"])
        self.assertEqual(mounts["olympus-artifacts"]["mountPath"], "/var/lib/olympus/artifacts")
        self.assertFalse(mounts["olympus-backup"].get("readOnly", False))
        self.assertEqual(mounts["olympus-backup"]["mountPath"], "/var/lib/olympus/backup")

    def test_config_names_keycloak_client_and_access_issuer(self):
        data = self.objs["ConfigMap/olympus/olympus-config"]["data"]
        realm = "https://keycloak.example.test/realms/master"
        self.assertEqual(data["OLYMPUS_OIDC_ISSUER"], realm)
        self.assertEqual(data["OLYMPUS_OIDC_CLIENT_ID"], "olympus")
        for name, path in (("AUTHORIZE", "auth"), ("TOKEN", "token"), ("JWKS", "certs")):
            self.assertEqual(data["OLYMPUS_OIDC_%s_URL" % name], "%s/protocol/openid-connect/%s" % (realm, path))
        self.assertEqual(data["OLYMPUS_CF_ACCESS_ISSUER"], "https://team.cloudflareaccess.com")


if __name__ == "__main__":
    unittest.main()
