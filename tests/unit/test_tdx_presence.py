import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from quanthus import tdx_presence


class TdxPresenceTests(unittest.TestCase):
    def test_load_binds_package_digest_and_all_roster_entries(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            package = root / "tdx-package.zip"
            body = b"synthetic-tdx-package"
            package.write_bytes(body)
            digest = hashlib.sha256(body).hexdigest()
            evidence = root / "evidence.json"
            evidence.write_text(json.dumps({
                "schema": "tdx-presence-evidence.v1", "provider": "tdx",
                "market_date": "2026-12-04", "status": "SUCCESS",
                "raw_sha256": digest, "raw_bytes": len(body),
                "entries": {
                    "sh.600000": {"classification": "PRESENT_PRICED"},
                    "sh.600001": {"classification": "PRESENT_ZERO"},
                },
            }))
            loaded = tdx_presence.load(
                evidence, package, "2026-12-04", ("sh.600000", "sh.600001"),
            )
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertTrue(loaded.has_priced)
            self.assertEqual(loaded.entries["sh.600001"], "PRESENT_ZERO")

    def test_tampered_package_and_missing_entry_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            package = root / "tdx-package.zip"
            package.write_bytes(b"a")
            evidence = root / "evidence.json"
            evidence.write_text(json.dumps({
                "schema": "tdx-presence-evidence.v1", "provider": "tdx",
                "market_date": "2026-12-04", "status": "SUCCESS",
                "raw_sha256": "0" * 64, "raw_bytes": 1,
                "entries": {"sh.600000": {"classification": "PRESENT_PRICED"}},
            }))
            self.assertIsNone(tdx_presence.load(
                evidence, package, "2026-12-04", ("sh.600000", "sh.600001"),
            ))

    def test_retry_policy_only_amplifies_evidence_positive_daily_rows(self):
        evidence = tdx_presence.TdxEvidence(
            "2026-12-04", "a" * 64, 1,
            {"sh.600000": "PRESENT_PRICED", "sh.600001": "PRESENT_ZERO",
             "sh.600002": "ABSENT"},
        )
        self.assertTrue(tdx_presence.should_retry("sh.600000", "1d", "EMPTY", evidence))
        # A suspended row that never answered (FAILED, including receiptless
        # batch-level failures) is unanswered evidence and keeps retrying
        # inside the ordinary budget; only its answered EMPTY is terminal.
        self.assertTrue(tdx_presence.should_retry("sh.600001", "1d", "FAILED", evidence))
        self.assertFalse(tdx_presence.should_retry("sh.600001", "1d", "EMPTY", evidence))
        self.assertFalse(tdx_presence.should_retry("sh.600002", "1d", "EMPTY", evidence))
        self.assertTrue(tdx_presence.should_retry("sh.600002", "1d", "FAILED", evidence))
        self.assertTrue(tdx_presence.should_retry("sh.600000", "5m", "FAILED", evidence))

    def test_rounds_past_normal_budget_only_cover_tdx_positive_daily_rows(self):
        evidence = tdx_presence.TdxEvidence(
            "2026-12-04", "a" * 64, 1,
            {"sh.600000": "PRESENT_PRICED", "sh.600001": "PRESENT_ZERO",
             "sh.600002": "ABSENT", "sh.600003": "UNKNOWN"},
        )
        budget = {"round_number": 12, "normal_rounds": 11}
        self.assertTrue(tdx_presence.should_retry(
            "sh.600000", "1d", "FAILED", evidence, **budget))
        self.assertTrue(tdx_presence.should_retry(
            "sh.600000", "1d", "EMPTY", evidence, **budget))
        self.assertTrue(tdx_presence.should_retry(
            "sh.600000", "1d", None, evidence, **budget))
        self.assertFalse(tdx_presence.should_retry(
            "sh.600000", "5m", "FAILED", evidence, **budget))
        self.assertFalse(tdx_presence.should_retry(
            "sh.600000", "5m", "EMPTY", evidence, **budget))
        self.assertFalse(tdx_presence.should_retry(
            "sh.600002", "1d", "FAILED", evidence, **budget))
        self.assertFalse(tdx_presence.should_retry(
            "sh.600001", "1d", "FAILED", evidence, **budget))
        self.assertFalse(tdx_presence.should_retry(
            "sh.600003", "1d", "FAILED", evidence, **budget))
        self.assertFalse(tdx_presence.should_retry(
            "sh.600000", "1d", "SUCCESS", evidence, **budget))
        normal = {"round_number": 11, "normal_rounds": 11}
        self.assertTrue(tdx_presence.should_retry(
            "sh.600000", "5m", "FAILED", evidence, **normal))
        self.assertTrue(tdx_presence.should_retry(
            "sh.600002", "1d", "FAILED", evidence, **normal))
        self.assertFalse(tdx_presence.should_retry(
            "sh.600000", "1d", None, None, round_number=12, normal_rounds=11))


if __name__ == "__main__":
    unittest.main()
