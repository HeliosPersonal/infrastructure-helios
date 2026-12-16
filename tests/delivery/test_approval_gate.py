import copy
import os
import unittest

import delivery_render

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DESCRIPTOR_PATH = os.path.join(REPO_ROOT, "terraform", "delivery", "constant-learning-production.json")

NOW = 1800000000.0
TARGET = "constant-learning/production"
DIGEST_A = "sha256:" + "a" * 64
DIGEST_B = "sha256:" + "c" * 64
SHA_A = "b" * 40
SHA_B = "d" * 40
IDENTITY = {"kind": "ServiceAccount", "name": "constant-learning-deployer", "namespace": "apps-production"}


def _load():
    return delivery_render.load_descriptor(DESCRIPTOR_PATH)


def _request(**overrides):
    request = {"identity": dict(IDENTITY), "target": TARGET, "imageDigest": DIGEST_A, "sourceSha": SHA_A}
    request.update(overrides)
    return request


def _approval(approved_at, **overrides):
    record = {
        "approvalId": "approval-1",
        "target": TARGET,
        "imageDigest": DIGEST_A,
        "sourceSha": SHA_A,
        "approvedAt": approved_at,
        "consumed": False,
    }
    record.update(overrides)
    return record


class ApprovalGateTests(unittest.TestCase):

    def test_no_approval_denied(self):
        result = delivery_render.authorize_deploy(_load(), _request(), [], NOW)
        self.assertFalse(result["allowed"])
        self.assertEqual(result["reason"], "no-approval")

    def test_stale_approval_denied(self):
        result = delivery_render.authorize_deploy(_load(), _request(), [_approval(NOW - 1801)], NOW)
        self.assertFalse(result["allowed"])
        self.assertEqual(result["reason"], "stale")

    def test_boundary_1800_allowed(self):
        result = delivery_render.authorize_deploy(_load(), _request(), [_approval(NOW - 1800)], NOW)
        self.assertTrue(result["allowed"])
        self.assertEqual(result["reason"], "ok")

    def test_other_digest_denied(self):
        cases = [
            (DIGEST_A, _approval(NOW - 10, imageDigest=DIGEST_B)),
            (DIGEST_B, _approval(NOW - 10, imageDigest=DIGEST_A)),
        ]
        for request_digest, approval in cases:
            with self.subTest(request_digest=request_digest, approval=approval["imageDigest"]):
                result = delivery_render.authorize_deploy(
                    _load(), _request(imageDigest=request_digest), [approval], NOW)
                self.assertFalse(result["allowed"])
                self.assertEqual(result["reason"], "digest-mismatch")

    def test_other_target_denied(self):
        result = delivery_render.authorize_deploy(
            _load(), _request(), [_approval(NOW - 10, target="constant-learning/staging")], NOW)
        self.assertFalse(result["allowed"])
        self.assertEqual(result["reason"], "no-approval")

    def test_other_sha_denied(self):
        result = delivery_render.authorize_deploy(_load(), _request(), [_approval(NOW - 10, sourceSha=SHA_B)], NOW)
        self.assertFalse(result["allowed"])
        self.assertEqual(result["reason"], "sha-mismatch")

    def test_consumed_denied(self):
        result = delivery_render.authorize_deploy(_load(), _request(), [_approval(NOW - 10, consumed=True)], NOW)
        self.assertFalse(result["allowed"])
        self.assertEqual(result["reason"], "consumed")

    def test_wrong_identity_denied(self):
        wrong = [
            {"kind": "ServiceAccount", "name": "other-deployer", "namespace": "apps-production"},
            {"kind": "ServiceAccount", "name": "constant-learning-deployer", "namespace": "apps-staging"},
            {"kind": "ServiceAccount", "name": "constant-learning-deployer", "namespace": "default"},
        ]
        for identity in wrong:
            with self.subTest(identity=identity):
                result = delivery_render.authorize_deploy(
                    _load(), _request(identity=identity), [_approval(NOW - 10)], NOW)
                self.assertFalse(result["allowed"])
                self.assertEqual(result["reason"], "identity-not-allowed")

    def test_newest_approval_wins(self):
        approvals = [
            _approval(NOW - 100, approvalId="old-valid"),
            _approval(NOW - 10, approvalId="new-consumed", consumed=True),
        ]
        result = delivery_render.authorize_deploy(_load(), _request(), approvals, NOW)
        self.assertFalse(result["allowed"])
        self.assertEqual(result["reason"], "consumed")

    def test_newer_valid_beats_older_stale(self):
        approvals = [
            _approval(NOW - 5000, approvalId="old-stale"),
            _approval(NOW - 10, approvalId="new-valid"),
        ]
        result = delivery_render.authorize_deploy(_load(), _request(), approvals, NOW)
        self.assertTrue(result["allowed"])
        self.assertEqual(result["reason"], "ok")

    def test_future_approval_is_stale(self):
        result = delivery_render.authorize_deploy(_load(), _request(), [_approval(NOW + 60)], NOW)
        self.assertFalse(result["allowed"])
        self.assertEqual(result["reason"], "stale")

    def test_digest_mismatch_checked_before_stale(self):
        result = delivery_render.authorize_deploy(
            _load(), _request(), [_approval(NOW - 5000, imageDigest=DIGEST_B)], NOW)
        self.assertFalse(result["allowed"])
        self.assertEqual(result["reason"], "digest-mismatch")

    def test_sha_mismatch_checked_before_consumed(self):
        result = delivery_render.authorize_deploy(
            _load(), _request(), [_approval(NOW - 10, sourceSha=SHA_B, consumed=True)], NOW)
        self.assertFalse(result["allowed"])
        self.assertEqual(result["reason"], "sha-mismatch")

    def test_input_not_mutated(self):
        descriptor = _load()
        descriptor_before = copy.deepcopy(descriptor)
        request = _request()
        request_before = copy.deepcopy(request)
        approvals = [_approval(NOW - 10)]
        approvals_before = copy.deepcopy(approvals)

        delivery_render.authorize_deploy(descriptor, request, approvals, NOW)

        self.assertEqual(approvals, approvals_before)
        self.assertEqual(request, request_before)
        self.assertEqual(descriptor, descriptor_before)


if __name__ == "__main__":
    unittest.main()
