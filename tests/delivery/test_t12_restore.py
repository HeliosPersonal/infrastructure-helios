import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

LIVE = Path(__file__).resolve().parent / "live"
SET_ID = "20261229T021200Z"


class T12RestoreTests(unittest.TestCase):
    def run_download(self, expected, actual, endpoint="https://fixture.blob.core.windows.net/backup",
                     schema_version=240, mode=()):
        fixture = tempfile.TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        folder = Path(fixture.name)
        blobs = folder / "blobs"
        blobs.mkdir()
        sas = folder / "sas"
        sas.write_text(f"{endpoint}?sp=rcw&sig=fixture-signature%2B\n")
        manifest = {
            "set_id": SET_ID, "schema_version": 1, "schema_version_max": schema_version,
            "verified_at": "2026-12-29T02:12:01Z", "encryption": "age",
            "db_dump": {"sha256": hashlib.sha256(expected).hexdigest()},
            "artifacts": {"sha256": hashlib.sha256(b"archive").hexdigest()},
        }
        (blobs / "manifest.json").write_text(json.dumps(manifest))
        (blobs / "db.dump.age").write_bytes(actual)
        (blobs / "artifacts.tar.age").write_bytes(b"archive")
        curl = folder / "curl"
        curl.write_text('''#!/usr/bin/env python3
import os
from pathlib import Path
import re
import shutil
import sys

config = sys.stdin.read()
assert 'fixture-signature' not in ' '.join(sys.argv)
assert '=https' in sys.argv and '--location' not in sys.argv
blob = re.fullmatch(r'url = "https://fixture.blob.core.windows.net/backup/slot-1/([a-z.]+)\\?sp=rcw&sig=fixture-signature%2B"\\n', config)[1]
output = sys.argv[sys.argv.index('--output') + 1]
shutil.copyfile(Path(os.environ['T12_TEST_BLOBS']) / blob, output)
''')
        curl.chmod(0o700)
        output = folder / "download"
        process = subprocess.run(
            [str(LIVE / "download-t12-slot.sh"), str(sas), "slot-1", SET_ID, str(output), *mode],
            env={**os.environ, "PATH": f"{folder}:{os.environ['PATH']}", "T12_TEST_BLOBS": str(blobs)},
            capture_output=True, text=True, check=False,
        )
        self.assertNotIn("fixture-signature", process.stdout + process.stderr)
        return process, output

    def test_exact_slot_download_is_verified(self):
        process, output = self.run_download(b"dump", b"dump")
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(set(p.name for p in output.iterdir()), {"manifest.json", "db.dump.age", "artifacts.tar.age"})

    def test_version_zero_is_verified_only_in_bootstrap_mode(self):
        process, output = self.run_download(b"dump", b"dump", schema_version=0)
        self.assertNotEqual(process.returncode, 0)
        self.assertFalse(output.exists())
        process, output = self.run_download(b"dump", b"dump", schema_version=0, mode=("bootstrap",))
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertTrue((output / "manifest.json").is_file())

    def test_hash_mismatch_removes_partial_output(self):
        process, output = self.run_download(b"dump", b"corrupt")
        self.assertNotEqual(process.returncode, 0)
        self.assertFalse(output.exists())

    def test_invalid_host_rejected_before_fetch(self):
        process, output = self.run_download(b"dump", b"dump", endpoint="https://other.invalid/container")
        self.assertEqual(process.returncode, 2)
        self.assertFalse(output.exists())

    def test_release_target_keeps_relative_dispatch_path_and_full_candidate_pin(self):
        source = "HeliosPersonal/constant-learning/.github/workflows/candidate-build.yml@refs/heads/main"
        digest = "sha256:" + "a" * 64
        result = subprocess.run([str(LIVE / "render-t12-release-target.sh"), source, digest], text=True,
                                capture_output=True, check=True)
        target = json.loads(result.stdout)
        self.assertEqual(target["source_workflow"], source)
        self.assertEqual(target["deploy_workflow"], ".github/workflows/olympus-deploy.yml")
        self.assertEqual(target["base_digest"], digest)
        self.assertEqual(set(target), {"target_id", "namespace", "deployment", "image_repo", "public_host",
                                      "source_repository", "source_workflow", "deploy_repository", "deploy_workflow",
                                      "base_digest"})


if __name__ == "__main__":
    unittest.main()
