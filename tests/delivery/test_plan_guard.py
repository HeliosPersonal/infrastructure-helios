import json
import os
import unittest

import route_rehearsal

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(HERE, "fixtures")
ALLOWED_UPDATE = {"kubernetes_deployment_v1.example"}


def _fixture(name):
    with open(os.path.join(FIXTURES, name)) as fh:
        return json.load(fh)


def _plan(*changes):
    return {"format_version": "1.2", "resource_changes": [
        {"address": address, "change": {"actions": list(actions)}} for address, actions in changes]}


class PlanGuardTests(unittest.TestCase):

    def test_clean_plan_continues(self):
        plan = _fixture("plan_clean.json")
        self.assertEqual(sorted(rc["address"] for rc in plan["resource_changes"]), sorted([
            "kubernetes_namespace.apps_production",
            "helm_release.grafana_alloy",
            "kubernetes_secret.grafana_cloud_credentials",
        ]))
        self.assertEqual(route_rehearsal.evaluate_plan(plan, set()), {"verdict": "continue", "reasons": []})

    def test_replacement_stops(self):
        self.assertEqual(route_rehearsal.evaluate_plan(_fixture("plan_replacement.json"), set()), {
            "verdict": "stop",
            "reasons": ["unexpected-replacement:helm_release.grafana_alloy"],
        })

    def test_delete_stops(self):
        self.assertEqual(route_rehearsal.evaluate_plan(_fixture("plan_delete.json"), set()), {
            "verdict": "stop",
            "reasons": ["unexpected-delete:kubernetes_namespace.apps_production"],
        })

    def test_allowed_update_continues(self):
        self.assertEqual(route_rehearsal.evaluate_plan(_fixture("plan_update_allowed.json"), ALLOWED_UPDATE),
                         {"verdict": "continue", "reasons": []})

    def test_unlisted_update_stops(self):
        self.assertEqual(route_rehearsal.evaluate_plan(_fixture("plan_update_allowed.json"), set()), {
            "verdict": "stop",
            "reasons": ["unexpected-change:kubernetes_deployment_v1.example"],
        })

    def test_reasons_sorted(self):
        plan = _plan(
            ("helm_release.grafana_alloy", ["delete", "create"]),
            ("kubernetes_namespace.apps_production", ["delete"]),
            ("kubernetes_deployment_v1.example", ["update"]),
            ("kubernetes_config_map.app", ["create"]),
        )
        self.assertEqual(route_rehearsal.evaluate_plan(plan, set()), {
            "verdict": "stop",
            "reasons": [
                "unexpected-change:kubernetes_config_map.app",
                "unexpected-change:kubernetes_deployment_v1.example",
                "unexpected-delete:kubernetes_namespace.apps_production",
                "unexpected-replacement:helm_release.grafana_alloy",
            ],
        })

    def test_replacement_in_either_action_order_stops(self):
        for actions in (["delete", "create"], ["create", "delete"]):
            with self.subTest(actions=actions):
                plan = _plan(("helm_release.grafana_alloy", actions))
                self.assertEqual(route_rehearsal.evaluate_plan(plan, set()), {
                    "verdict": "stop",
                    "reasons": ["unexpected-replacement:helm_release.grafana_alloy"],
                })

    def test_allowed_replacement_and_delete_continue(self):
        replacement = _fixture("plan_replacement.json")
        self.assertEqual(route_rehearsal.evaluate_plan(replacement, {"helm_release.grafana_alloy"}),
                         {"verdict": "continue", "reasons": []})
        delete = _fixture("plan_delete.json")
        self.assertEqual(route_rehearsal.evaluate_plan(delete, {"kubernetes_namespace.apps_production"}),
                         {"verdict": "continue", "reasons": []})

    def test_no_op_and_read_never_stop(self):
        plan = _plan(("kubernetes_namespace.apps_production", ["no-op"]), ("data.example.read", ["read"]))
        self.assertEqual(route_rehearsal.evaluate_plan(plan, set()), {"verdict": "continue", "reasons": []})


if __name__ == "__main__":
    unittest.main()
