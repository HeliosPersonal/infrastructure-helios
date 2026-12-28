"""Trusted proxy CIDRs of the Olympus API (constant-learning-poc T11 manifest review).

Agent pods live in the pod range, so trusting all of it lets them spoof cf-connecting-ip. The
validation cases run `terraform plan` on a temporary copy of the two variable blocks only.
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

import olympus_support as s

VARIABLE = "olympus_trusted_proxy_cidrs"
MESSAGE_PART = VARIABLE

ACCEPTED = [["10.42.7.0/24"], ["10.42.0.15/32"], ["10.42.3.0/28", "192.0.2.10/32"]]
REJECTED = {
    "empty": [],
    "whole pod range": ["10.42.0.0/16"],
    "half of the pod range": ["10.42.128.0/17"],
    "slash 23 inside the pod range": ["10.42.2.0/23"],
    "contains the pod range": ["10.0.0.0/8"],
    "everything": ["0.0.0.0/0"],
    "one broad entry among narrow ones": ["10.42.7.0/24", "10.42.0.0/16"],
    "not a cidr": ["10.42.0.1"],
}


class TrustedProxyRenderTests(unittest.TestCase):

    def test_config_uses_the_variable_and_not_the_pod_range(self):
        data = s.objects()["ConfigMap/olympus/olympus-config"]["data"]
        self.assertEqual(data["OLYMPUS_TRUSTED_PROXY_CIDRS"], s.render.load_vars()["trusted_proxy_cidrs"])
        self.assertRegex(s.read("terraform", "olympus.tf"),
                         r'(?m)^\s+trusted_proxy_cidrs\s+=\s+join\(",", var\.%s\)' % VARIABLE)


class TrustedProxyValidationTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.tmp = None
        blocks = s.tf_blocks(s.read("terraform", "olympus.tf"), "variable")
        if VARIABLE not in blocks:
            raise AssertionError("terraform/olympus.tf declares no variable %s" % VARIABLE)
        cls.body = blocks[VARIABLE]
        cls.tmp = tempfile.mkdtemp(prefix="olympus-proxies-tf-")
        with open(os.path.join(cls.tmp, "main.tf"), "w", encoding="utf-8") as fh:
            for name in ("olympus_enabled", VARIABLE):
                fh.write('variable "%s" {\n%s}\n' % (name, blocks[name]))
        cls.terraform(["init", "-backend=false", "-input=false"]).check_returncode()

    @classmethod
    def tearDownClass(cls):
        if cls.tmp:
            shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def terraform(cls, args):
        return subprocess.run(["terraform", "-chdir=" + cls.tmp] + args + ["-no-color"],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)

    def plan(self, enabled, cidrs=None):
        args = ["plan", "-input=false", "-var", "olympus_enabled=%s" % ("true" if enabled else "false")]
        if cidrs is not None:
            args += ["-var", "%s=%s" % (VARIABLE, json.dumps(cidrs))]
        return self.terraform(args)

    def assert_rejected(self, proc):
        stderr = proc.stderr.decode("utf-8", "replace")
        self.assertNotEqual(proc.returncode, 0, "value was accepted")
        self.assertIn(MESSAGE_PART, stderr)

    def test_is_a_list_without_a_default_network(self):
        self.assertRegex(self.body, r"type\s*=\s*list\(string\)")
        self.assertNotRegex(self.body, r"default\s*=\s*\[\s*\"")

    def test_disabled_needs_no_value(self):
        proc = self.plan(False)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))

    def test_enabled_without_a_value_is_rejected(self):
        self.assert_rejected(self.plan(True))

    def test_enabled_accepts_narrow_networks(self):
        for cidrs in ACCEPTED:
            with self.subTest(cidrs=cidrs):
                proc = self.plan(True, cidrs)
                self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))

    def test_enabled_rejects_empty_and_broad_networks(self):
        for name, cidrs in REJECTED.items():
            with self.subTest(case=name):
                self.assert_rejected(self.plan(True, cidrs))


if __name__ == "__main__":
    unittest.main()
