import copy
import os
import re
import unittest

import delivery_render
import route_rehearsal

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
DESCRIPTOR_PATH = os.path.join(REPO_ROOT, "terraform", "delivery", "constant-learning-production.json")

INVERSE_OP = {"add": "remove", "remove": "add", "change": "change"}


class RevisionDiffTests(unittest.TestCase):

    def setUp(self):
        self.descriptor = delivery_render.load_descriptor(DESCRIPTOR_PATH)

    def test_identical_revisions_have_empty_diff(self):
        rev = route_rehearsal.render_revision(self.descriptor, 1, "in-place")
        self.assertEqual(route_rehearsal.diff_revisions(rev, copy.deepcopy(rev)), [])
        self.assertEqual(route_rehearsal.diff_revisions(rev, rev), [])

    def test_in_place_vs_dedicated_namespace_diff_lists_namespace_change(self):
        in_place = route_rehearsal.render_revision(self.descriptor, 1, "in-place")
        dedicated = route_rehearsal.render_revision(self.descriptor, 1, "dedicated-namespace")
        diff = route_rehearsal.diff_revisions(in_place, dedicated)
        by_path = {entry["path"]: entry for entry in diff}
        self.assertIn("state/namespace", by_path)
        self.assertEqual(by_path["state/namespace"]["op"], "change")
        self.assertEqual(by_path["state/namespace"]["before"], self.descriptor["namespace"])
        self.assertEqual(by_path["state/namespace"]["after"], self.descriptor["fallback"]["namespace"])
        self.assertEqual(by_path["state/namespace"]["before"], "apps-production")
        self.assertEqual(by_path["state/namespace"]["after"], "constant-learning-production")
        self.assertEqual(by_path["mode"]["op"], "change")
        self.assertEqual(by_path["mode"]["before"], "in-place")
        self.assertEqual(by_path["mode"]["after"], "dedicated-namespace")
        self.assertTrue(any(path.startswith("manifests[") for path in by_path),
                        "rendered manifest differences must appear with [i] list indexes")

    def test_add_entry_has_no_before_and_carries_added_value(self):
        in_place = route_rehearsal.render_revision(self.descriptor, 1, "in-place")
        dedicated = route_rehearsal.render_revision(self.descriptor, 1, "dedicated-namespace")
        by_path = {entry["path"]: entry for entry in route_rehearsal.diff_revisions(in_place, dedicated)}
        entry = by_path["manifests[3]/metadata/namespace"]
        self.assertEqual(entry["op"], "add")
        self.assertIsNone(entry["before"])
        self.assertEqual(entry["after"], "constant-learning-production")

    def test_in_place_vs_dedicated_diff_is_nested_under_manifests(self):
        in_place = route_rehearsal.render_revision(self.descriptor, 1, "in-place")
        dedicated = route_rehearsal.render_revision(self.descriptor, 1, "dedicated-namespace")
        by_path = {entry["path"]: entry for entry in route_rehearsal.diff_revisions(in_place, dedicated)}
        nested = [path for path in by_path if re.match(r"manifests\[\d+\]/", path)]
        self.assertTrue(nested, "manifest differences must be reported at nested paths")
        entry = by_path["manifests[0]/metadata/name"]
        self.assertEqual(entry["op"], "change")
        self.assertEqual(entry["before"], "constant-learning-deployer")
        self.assertEqual(entry["after"], "constant-learning-production")
        self.assertNotIn("manifests", by_path)
        for index in range(4):
            self.assertNotIn("manifests[%d]" % index, by_path, "whole-manifest change for index %d" % index)

    def test_diff_is_sorted_and_stable(self):
        old = route_rehearsal.render_revision(self.descriptor, 1, "in-place")
        new = route_rehearsal.render_revision(self.descriptor, 1, "dedicated-namespace")
        forward = route_rehearsal.diff_revisions(old, new)
        paths = [entry["path"] for entry in forward]

        self.assertEqual(paths, sorted(paths), "diff must be sorted ascending by path")
        self.assertEqual(len(paths), len(set(paths)), "one entry per path")
        self.assertEqual(route_rehearsal.diff_revisions(old, new), forward, "diff must be deterministic")
        self.assertFalse(any(re.search(r"manifests/\d", path) for path in paths),
                         "list indexes must use [i], not /i")

        # The in-place revision has five manifests and the dedicated one has four, so index 4 is removed.
        by_path = {entry["path"]: entry for entry in forward}
        self.assertIn("manifests[4]", by_path)
        self.assertEqual(by_path["manifests[4]"]["op"], "remove")

        # Reversing the comparison covers the same paths with inverted operations.
        backward = {entry["path"]: entry for entry in route_rehearsal.diff_revisions(new, old)}
        self.assertEqual(set(backward), set(by_path))
        for path, entry in by_path.items():
            with self.subTest(path=path):
                self.assertEqual(backward[path]["op"], INVERSE_OP[entry["op"]])
                if entry["op"] == "change":
                    self.assertEqual(backward[path]["before"], entry["after"])
                    self.assertEqual(backward[path]["after"], entry["before"])


if __name__ == "__main__":
    unittest.main()
