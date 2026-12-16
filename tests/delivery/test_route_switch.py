import copy
import json
import os
import unittest

import delivery_render
import route_rehearsal

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
DESCRIPTOR_PATH = os.path.join(REPO_ROOT, "terraform", "delivery", "constant-learning-production.json")
FIXTURES = os.path.join(HERE, "fixtures")

TARGET = "constant-learning/production"
OP_KEY_2 = TARGET + ":2"
OP_KEY_3 = TARGET + ":3"
DIGEST_OLD = "sha256:" + "a" * 64
DIGEST_NEW = "sha256:" + "b" * 64
DIGEST_THIRD = "sha256:" + "c" * 64
REPLACEMENT_REASON = "unexpected-replacement:helm_release.grafana_alloy"
DELETE_REASON = "unexpected-delete:kubernetes_namespace.apps_production"


def _fixture(name):
    with open(os.path.join(FIXTURES, name)) as fh:
        return json.load(fh)


def _revision(descriptor, revision, digest, mode="in-place"):
    rev = route_rehearsal.render_revision(descriptor, revision, mode)
    rev["state"] = route_rehearsal.route_state(descriptor, revision, digest, mode)
    return rev


class RouteSwitchTests(unittest.TestCase):

    def setUp(self):
        self.descriptor = delivery_render.load_descriptor(DESCRIPTOR_PATH)
        self.old_state = route_rehearsal.route_state(self.descriptor, 1, DIGEST_OLD)
        self.new_rev = _revision(self.descriptor, 2, DIGEST_NEW)
        self.clean = _fixture("plan_clean.json")

    def _switch(self, state, journal, *, scope_proven=True, plan=None, allowed=None,
                backend_ok=True, new_rev=None):
        return route_rehearsal.switch(
            state,
            new_rev if new_rev is not None else self.new_rev,
            scope_proven=scope_proven,
            plan=plan if plan is not None else self.clean,
            allowed=allowed if allowed is not None else set(),
            backend_ok=backend_ok,
            journal=journal,
        )

    def test_switch_applies_when_scope_proven(self):
        result = self._switch(self.old_state, [])
        self.assertEqual(result["verdict"], "applied")
        self.assertEqual(result["state"], self.new_rev["state"])
        self.assertEqual(result["state"]["revision"], 2)
        self.assertEqual(result["state"]["imageDigest"], DIGEST_NEW)
        self.assertIsNone(result["prerequisite"])
        self.assertEqual(result["reasons"], [])
        self.assertEqual(result["journal"], [{
            "step": 1,
            "opKey": OP_KEY_2,
            "action": "switch",
            "before": self.old_state,
            "after": self.new_rev["state"],
        }])

    def test_switch_is_idempotent_by_opkey(self):
        first = self._switch(self.old_state, [])
        # The same opKey is already applied, so the guards are not evaluated at all.
        again = self._switch(first["state"], first["journal"], scope_proven=False,
                             plan=_fixture("plan_replacement.json"), backend_ok=False)
        self.assertEqual(again["verdict"], "applied")
        self.assertEqual(again["state"], first["journal"][0]["after"])
        self.assertIsNone(again["prerequisite"])
        self.assertEqual(again["reasons"], [])
        self.assertEqual(again["journal"], first["journal"])
        # After a rollback the opKey is no longer un-rolled-back, so the same switch is a new step.
        rolled = route_rehearsal.rollback(first["state"], first["journal"])
        replay = self._switch(rolled["state"], rolled["journal"])
        self.assertEqual(replay["verdict"], "applied")
        self.assertEqual(replay["journal"][-1]["step"], 3)
        self.assertEqual(replay["journal"][-1]["action"], "switch")

    def test_journal_steps_are_sequential(self):
        first = self._switch(self.old_state, [])
        rolled = route_rehearsal.rollback(first["state"], first["journal"])
        second = self._switch(rolled["state"], rolled["journal"])
        journal = second["journal"]
        self.assertEqual([entry["step"] for entry in journal], [1, 2, 3])
        self.assertEqual([entry["action"] for entry in journal], ["switch", "rollback", "switch"])
        for entry in journal:
            self.assertEqual(set(entry), {"step", "opKey", "action", "before", "after"})
            self.assertEqual(entry["opKey"], OP_KEY_2)

    def test_rollback_restores_previous_route_exactly(self):
        applied = self._switch(self.old_state, [])
        journal_in = copy.deepcopy(applied["journal"])
        restored = route_rehearsal.rollback(applied["state"], applied["journal"])
        self.assertEqual(restored["state"], self.old_state)
        self.assertEqual(restored["state"]["imageDigest"], DIGEST_OLD)
        self.assertEqual(restored["state"]["revision"], 1)
        self.assertEqual(applied["journal"], journal_in, "rollback must not mutate its input journal")
        self.assertEqual(len(restored["journal"]), 2)
        self.assertEqual(restored["journal"][-1], {
            "step": 2,
            "opKey": OP_KEY_2,
            "action": "rollback",
            "before": applied["state"],
            "after": self.old_state,
        })

    def test_rollback_after_replayed_switch_restores_once(self):
        # Newest un-rolled-back switch is undone first, then the older one.
        rev3 = _revision(self.descriptor, 3, DIGEST_THIRD)
        s1 = self._switch(self.old_state, [])
        s2 = self._switch(s1["state"], s1["journal"], new_rev=rev3)
        self.assertEqual(s2["verdict"], "applied")
        r1 = route_rehearsal.rollback(s2["state"], s2["journal"])
        self.assertEqual(r1["state"], s1["state"])
        self.assertEqual(r1["journal"][-1]["opKey"], OP_KEY_3)
        r2 = route_rehearsal.rollback(r1["state"], r1["journal"])
        self.assertEqual(r2["state"], self.old_state)
        self.assertEqual(r2["journal"][-1]["opKey"], OP_KEY_2)
        # Both switches are rolled back once: nothing is left to restore.
        with self.assertRaises(ValueError):
            route_rehearsal.rollback(r2["state"], r2["journal"])

    def test_rollback_after_replayed_switch_restores_once_for_repeated_opkey(self):
        # Two switch entries share an opKey: the rollback picks the newest one.
        a = route_rehearsal.route_state(self.descriptor, 1, DIGEST_OLD)
        b = route_rehearsal.route_state(self.descriptor, 2, DIGEST_NEW)
        c = route_rehearsal.route_state(self.descriptor, 3, DIGEST_THIRD)
        journal = [
            {"step": 1, "opKey": OP_KEY_2, "action": "switch", "before": a, "after": b},
            {"step": 2, "opKey": OP_KEY_2, "action": "switch", "before": b, "after": c},
        ]
        result = route_rehearsal.rollback(c, journal)
        self.assertEqual(result["state"], b, "a repeated opKey is matched newest first")
        self.assertEqual(result["journal"][-1]["before"], c)
        self.assertEqual(result["journal"][-1]["after"], b)
        self.assertEqual(len(journal), 2, "rollback must not mutate its input journal")

    def test_unproven_scope_blocks_with_prerequisite(self):
        unproven = _fixture("baseline_scope_unproven.json")
        self.assertIs(unproven["scopeProven"], False)
        self.assertFalse(delivery_render.scope_provable(self.descriptor))
        result = self._switch(self.old_state, [], scope_proven=unproven["scopeProven"],
                              plan=_fixture("plan_replacement.json"), backend_ok=False)
        self.assertEqual(result["verdict"], "blocked")
        self.assertEqual(result["prerequisite"], "dedicated-namespace")
        self.assertEqual(result["reasons"], ["scope-unproven"])
        self.assertEqual(result["state"], self.old_state)
        self.assertEqual(result["journal"], [])

    def test_plan_stop_blocks_switch(self):
        cases = (("plan_replacement.json", REPLACEMENT_REASON), ("plan_delete.json", DELETE_REASON))
        for fixture, reason in cases:
            with self.subTest(fixture=fixture):
                result = self._switch(self.old_state, [], plan=_fixture(fixture))
                self.assertEqual(result["verdict"], "blocked")
                self.assertIsNone(result["prerequisite"])
                self.assertEqual(result["reasons"], [reason])
                self.assertEqual(result["state"], self.old_state)
                self.assertEqual(result["journal"], [])

    def test_backend_not_ok_blocks_switch(self):
        result = self._switch(self.old_state, [], backend_ok=False)
        self.assertEqual(result["verdict"], "blocked")
        self.assertIsNone(result["prerequisite"])
        self.assertEqual(result["reasons"], ["backend-identity"])
        self.assertEqual(result["state"], self.old_state)
        self.assertEqual(result["journal"], [])

    def test_plan_reasons_precede_backend_identity(self):
        # Sorted plan reasons first, then backend-identity appended (not re-sorted with them).
        result = self._switch(self.old_state, [], plan=_fixture("plan_replacement.json"), backend_ok=False)
        self.assertEqual(result["verdict"], "blocked")
        self.assertEqual(result["reasons"], [REPLACEMENT_REASON, "backend-identity"])

    def test_allowed_addresses_pass_through_to_plan_verdict(self):
        address = "kubernetes_deployment_v1.example"
        plan = _fixture("plan_update_allowed.json")
        allowed_result = self._switch(self.old_state, [], plan=plan, allowed={address})
        self.assertEqual(allowed_result["verdict"], "applied")
        self.assertEqual(allowed_result["state"], self.new_rev["state"])
        self.assertEqual(allowed_result["reasons"], [])

        blocked_result = self._switch(self.old_state, [], plan=plan, allowed=set())
        self.assertEqual(blocked_result["verdict"], "blocked")
        self.assertIsNone(blocked_result["prerequisite"])
        self.assertEqual(blocked_result["reasons"], ["unexpected-change:" + address])
        self.assertEqual(blocked_result["state"], self.old_state)
        self.assertEqual(blocked_result["journal"], [])

    def test_switch_does_not_mutate_input_journal(self):
        first = self._switch(self.old_state, [])
        journal_in = first["journal"]
        rev3 = _revision(self.descriptor, 3, DIGEST_THIRD)

        snapshot = copy.deepcopy(journal_in)
        applied = self._switch(first["state"], journal_in, new_rev=rev3)
        self.assertEqual(applied["verdict"], "applied")
        self.assertEqual(journal_in, snapshot, "applied switch must not mutate its input journal")
        self.assertIsNot(applied["journal"], journal_in)
        self.assertEqual(len(applied["journal"]), 2)

        snapshot = copy.deepcopy(journal_in)
        blocked = self._switch(first["state"], journal_in, new_rev=rev3,
                               plan=_fixture("plan_replacement.json"))
        self.assertEqual(blocked["verdict"], "blocked")
        self.assertEqual(blocked["reasons"], [REPLACEMENT_REASON])
        self.assertEqual(journal_in, snapshot, "blocked switch must not mutate its input journal")

    def test_rollback_rejects_empty_journal(self):
        with self.assertRaises(ValueError):
            route_rehearsal.rollback(self.old_state, [])

    def test_rollback_rejects_journal_with_only_rollback_entries(self):
        rollback_only = [{"step": 1, "opKey": OP_KEY_2, "action": "rollback",
                          "before": self.new_rev["state"], "after": self.old_state}]
        with self.assertRaises(ValueError):
            route_rehearsal.rollback(self.old_state, rollback_only)

    def test_idempotency_is_per_revision(self):
        rev3 = _revision(self.descriptor, 3, DIGEST_THIRD)
        first = self._switch(self.old_state, [])
        self.assertEqual(first["state"]["revision"], 2)
        self.assertEqual(len(first["journal"]), 1)

        second = self._switch(first["state"], first["journal"], new_rev=rev3)
        self.assertEqual(second["verdict"], "applied")
        self.assertEqual(second["state"], rev3["state"])
        self.assertEqual(second["state"]["revision"], 3)
        self.assertEqual(len(second["journal"]), 2)
        self.assertEqual(second["journal"][-1], {
            "step": 2,
            "opKey": OP_KEY_3,
            "action": "switch",
            "before": first["state"],
            "after": rev3["state"],
        })

    def test_repeated_opkey_rollbacks_consume_newest_then_older_then_raise(self):
        a = route_rehearsal.route_state(self.descriptor, 1, DIGEST_OLD)
        b = route_rehearsal.route_state(self.descriptor, 2, DIGEST_NEW)
        c = route_rehearsal.route_state(self.descriptor, 3, DIGEST_THIRD)
        journal = [
            {"step": 1, "opKey": OP_KEY_2, "action": "switch", "before": a, "after": b},
            {"step": 2, "opKey": OP_KEY_2, "action": "switch", "before": b, "after": c},
        ]
        first = route_rehearsal.rollback(c, journal)
        self.assertEqual(first["state"], b)

        second = route_rehearsal.rollback(first["state"], first["journal"])
        self.assertEqual(second["state"], a)
        self.assertEqual(second["journal"][-1]["before"], b)
        self.assertEqual(second["journal"][-1]["after"], a)

        with self.assertRaises(ValueError):
            route_rehearsal.rollback(second["state"], second["journal"])


if __name__ == "__main__":
    unittest.main()
