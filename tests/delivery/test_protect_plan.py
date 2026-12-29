"""Saved-plan protection: round trip, review summary, tamper and lock diagnostics, with a stub terraform."""
import glob
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(REPO_ROOT, "scripts", "protect-terraform-plan.sh")
MARKER = "private-test-marker"
# The script holds the plan and apply commands, so a change to it is a reviewed amendment.
SCRIPT_SHA256 = "70696513c1d074b0e16a2c5157908745dcc597d8532d7531712ab0f34b50855c"

STUB = r"""#!/usr/bin/env bash
case "$1" in
  plan)
    echo "value = $STUB_PLAN_BYTES"
    if [ -n "${STUB_PLAN_ERROR:-}" ]; then cat "$STUB_PLAN_ERROR"; exit 1; fi
    for a in "$@"; do case "$a" in -out=*) printf '%s' "$STUB_PLAN_BYTES" > "${a#-out=}";; esac; done ;;
  show) cat "$STUB_SHOW" ;;
  apply) eval "last=\${$#}"; cp "$last" applied ;;
esac
"""


def _change(address, actions, before=None, after=None, unknown=None, **extra):
    change = {"actions": actions, "before": before, "after": after, "after_unknown": unknown or {}}
    change.update(extra.pop("change", {}))
    return dict({"mode": "managed", "address": address, "change": change}, **extra)


PLAN_JSON = {
    "resource_changes": [
        _change("a.created", ["create"], after={"value": MARKER}),
        _change("a.updated", ["update"], {"image": MARKER, "same": 1}, {"image": "new", "same": 1}),
        _change("a.replaced", ["delete", "create"], {"name": "x"}, {}, {"name": True},
                action_reason="replace_because_cannot_update"),
        _change("a.moved", ["no-op"], {}, {}, previous_address="a.old"),
        _change("a.imported", ["no-op"], {}, {}, change={"importing": {"id": MARKER}}),
        _change("a.forgotten", ["forget"], {}, None),
        _change("a.untouched", ["no-op"], {}, {}),
    ],
    "resource_drift": [_change("a.drifted", ["update"], {"v": MARKER}, {"v": "z"})],
    "output_changes": {"endpoint": {"actions": ["update"], "before": MARKER, "after": "z"}},
}

LOCK_ERROR = """Error: Error acquiring the state lock

Error message: state blob is already locked %s
Lock Info:
  ID:        1f2e-lock-id
  Path:      container/state
  Operation: OperationTypeApply
  Who:       runner@k3s-01
  Version:   1.9.0
  Created:   2026-12-29 09:00:00 UTC
""" % MARKER


class ProtectPlanPinTests(unittest.TestCase):

    def test_script_matches_its_reviewed_hash(self):
        with open(SCRIPT, "rb") as fh:
            self.assertEqual(hashlib.sha256(fh.read()).hexdigest(), SCRIPT_SHA256)


def _openssl3():
    if not shutil.which("openssl") or not shutil.which("jq"):
        return False
    return subprocess.run(["openssl", "version"], stdout=subprocess.PIPE).stdout.startswith(b"OpenSSL 3")


@unittest.skipUnless(_openssl3(), "needs OpenSSL 3 and jq on PATH")
class ProtectPlanTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.keys = tempfile.TemporaryDirectory()
        key, cert = (os.path.join(cls.keys.name, n) for n in ("key.pem", "cert.pem"))
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=fixture", "-keyout", key, "-out", cert], check=True, capture_output=True)
        with open(key) as fh:
            cls.key = fh.read()
        with open(cert) as fh:
            cls.cert = fh.read()

    @classmethod
    def tearDownClass(cls):
        cls.keys.cleanup()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        stub = self._write("terraform", STUB)
        os.chmod(stub, 0o755)
        self.output = self._path("github-output")
        self.env = dict(os.environ, PATH=self.dir + os.pathsep + os.environ["PATH"], RUNNER_TEMP=self.dir,
                        GITHUB_OUTPUT=self.output, STUB_PLAN_BYTES=MARKER,
                        STUB_SHOW=self._write("show.json", json.dumps(PLAN_JSON)))

    def _path(self, name):
        return os.path.join(self.dir, name)

    def _write(self, name, text):
        with open(self._path(name), "w") as fh:
            fh.write(text)
        return self._path(name)

    def _read(self, name):
        with open(self._path(name), "rb") as fh:
            return fh.read()

    def _run(self, mode, **env):
        return subprocess.run(["bash", SCRIPT, mode], cwd=self.dir, env=dict(self.env, **env),
                              capture_output=True, text=True)

    def _plan(self):
        result = self._run("plan", TF_PLAN_RECIPIENT_CERT=self.cert)
        self.assertEqual(result.returncode, 0, result.stderr)
        with open(self.output) as fh:
            return result, dict(line.strip().split("=", 1) for line in fh)["plan_sha256"]

    def test_summary_names_every_change_and_no_value(self):
        result, _ = self._plan()
        summary = self._read("plan.txt").decode()
        for line in ("# a.created (create)",
                     "# a.updated will be updated in-place [changes: image]",
                     "# a.replaced must be replaced [changes: name] [reason: replace_because_cannot_update]",
                     "# a.moved has moved from a.old",
                     "# a.imported will be imported",
                     "# a.forgotten will no longer be managed",
                     "# a.drifted changed outside Terraform (update)",
                     "# output.endpoint (update)",
                     "Plan: 2 to add, 1 to change, 1 to destroy.",
                     "Also: 1 to import, 1 to move, 1 to forget."):
            self.assertIn(line, summary.splitlines())
        self.assertNotIn("a.untouched", summary)
        self.assertNotIn(MARKER, summary + result.stdout + result.stderr)
        self.assertNotIn(MARKER.encode(), self._read("tfplan.cms"))
        self.assertEqual(glob.glob(self._path("helios-tfplan.*")), [], "cleartext work directory left behind")

    def test_apply_round_trip(self):
        _, digest = self._plan()
        result = self._run("apply", TF_PLAN_DECRYPTION_KEY=self.key, TF_PLAN_SHA256=digest)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self._read("applied"), MARKER.encode())

    def test_apply_refuses_a_substituted_plan(self):
        _, digest = self._plan()
        self.env["STUB_PLAN_BYTES"] = "substituted"
        self._plan()
        result = self._run("apply", TF_PLAN_DECRYPTION_KEY=self.key, TF_PLAN_SHA256=digest)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not match", result.stderr)
        self.assertFalse(os.path.exists(self._path("applied")))

    def test_apply_requires_the_digest(self):
        self._plan()
        result = self._run("apply", TF_PLAN_DECRYPTION_KEY=self.key, TF_PLAN_SHA256="")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(os.path.exists(self._path("applied")))

    def test_lock_failure_prints_only_lock_identity(self):
        result = self._run("plan", TF_PLAN_RECIPIENT_CERT=self.cert,
                           STUB_PLAN_ERROR=self._write("error.txt", LOCK_ERROR))
        self.assertNotEqual(result.returncode, 0)
        for text in ("1f2e-lock-id", "runner@k3s-01", "2026-12-29 09:00:00 UTC"):
            self.assertIn(text, result.stderr)
        self.assertNotIn(MARKER, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
