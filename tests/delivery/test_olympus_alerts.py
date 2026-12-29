import json
import re
import unittest

import olympus_support as s

PATH = ("terraform", "openobserve-config", "olympus.tf")


# Rules on platform metrics that Olympus does not export, so rust-core does not publish them.
PLATFORM_RULES = {"OlympusBackupNotSucceeding"}


class OlympusAlertTests(unittest.TestCase):

    def setUp(self):
        self.text = s.read(*PATH)
        self.rules = {}
        for header, body in s.tf_blocks(self.text, "resource").items():
            self.assertTrue(header.startswith("openobserve_alert olympus_"), header)
            self.rules[re.search(r'(?m)^  name\s+=\s+"(\w+)"', body).group(1)] = body
        self.published = json.loads(s.source("docs/foundation/olympus-metrics.json"))["alerts"]

    def number(self, body, field):
        return int(re.search(r"(?m)^\s+%s\s+=\s+(\d+)" % field, body).group(1))

    def test_rules_live_in_openobserve_module(self):
        self.assertEqual(len(self.rules), 13)
        self.assertRegex(self.text, r'variable "olympus_alerts_enabled" \{[^}]*default\s+=\s+false')
        for body in self.rules.values():
            self.assertIn("count = var.olympus_alerts_enabled ? 1 : 0", body)

    def test_every_rule_uses_telegram_olympus(self):
        self.assertIn('name     = "telegram-olympus"',
                      s.read("terraform", "openobserve-config", "telegram.tf"))
        for name, body in self.rules.items():
            with self.subTest(rule=name):
                for field in ("destinations", "recovery_destinations"):
                    self.assertRegex(body, r"(?m)^\s+%s\s+=\s+local\.destinations$" % field)

    def test_dead_man_rule_present(self):
        body = self.rules["OlympusOrchestratorDown"]
        self.assertIn('stream_name = "olympus_orchestrator_tick_age"', body)
        self.assertRegex(body, r'operator\s+=\s+"<"')
        self.assertEqual(self.number(body, "threshold"), 1)
        self.assertEqual(self.number(body, "period") * 60, 300)
        self.assertIn("critical", body)

    def test_backup_job_that_stops_succeeding_alerts(self):
        # A failed off-node copy leaves the local marker fresh, so only the Job outcome shows it.
        body = self.rules["OlympusBackupNotSucceeding"]
        self.assertIn('stream_name = "kube_cronjob_status_last_successful_time"', body)
        sql = re.search(r'(?m)^\s+sql\s+=\s+"(.*)"$', body).group(1).replace('\\"', '"')
        self.assertIn("namespace = 'olympus' AND cronjob = 'olympus-backup'", sql)
        cronjob = s.objects()["CronJob/olympus/olympus-backup"]
        self.assertEqual((cronjob["metadata"]["namespace"], cronjob["metadata"]["name"]),
                         ("olympus", "olympus-backup"))
        # One day of schedule, the latest allowed start and the run deadline.
        limit = (86400 + cronjob["spec"]["startingDeadlineSeconds"]
                 + cronjob["spec"]["jobTemplate"]["spec"]["activeDeadlineSeconds"])
        self.assertRegex(body, r'stream_type\s+=\s+"metrics"')
        self.assertRegex(body, r'type\s+=\s+"sql"')
        self.assertRegex(body, r'operator\s+=\s+">="')
        self.assertEqual(self.number(body, "threshold"), 1)
        self.assertTrue(sql.endswith("HAVING max(_timestamp) / 1000000 - max(value) > %d" % limit), sql)
        # kube-state-metrics is scraped every 5 minutes.
        self.assertGreater(self.number(body, "period"), 5)
        self.assertLessEqual(self.number(body, "frequency"), self.number(body, "period"))
        self.assertIn("[critical]", body)

    def test_all_rules_match_rust_core_metrics_and_thresholds(self):
        self.assertEqual(sorted(set(self.rules) - PLATFORM_RULES), sorted(a["name"] for a in self.published))
        for alert in self.published:
            body = self.rules[alert["name"]]
            with self.subTest(rule=alert["name"]):
                self.assertIn('stream_name = "%s"' % alert["series"], body)
                self.assertIn("[%s]" % alert["severity"], body)
                self.assertLessEqual(self.number(body, "frequency"), self.number(body, "period"))
                window = re.search(r"over (\d+) s", alert["condition"])
                if window:
                    self.assertEqual(self.number(body, "period") * 60, int(window.group(1)))
                elif alert["for_seconds"]:
                    self.assertEqual(self.number(body, "period") * 60, alert["for_seconds"])
                if alert["condition"].startswith("absent"):
                    continue
                sql = re.search(r'(?m)^\s+sql\s+=\s+"(.*)"$', body).group(1).replace('\\"', '"')
                self.assertIn('"%s"' % alert["series"], sql)
                having = sql.rsplit("HAVING", 1)[1].strip()
                operator, bound = re.search(r"(>=|==|>) ([\d.]+)$", alert["condition"]).groups()
                self.assertTrue(having.endswith("%s %s" % ("=" if operator == "==" else operator, bound)), having)
                for label in re.findall(r'state="(\w+)"', alert["condition"]):
                    self.assertIn("state = '%s'" % label, sql)
                if "outcome" in alert["condition"]:
                    self.assertIn("outcome <> 'succeeded'", sql)


if __name__ == "__main__":
    unittest.main()
