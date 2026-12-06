import json
import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from quanthus import cn01_astock_daily as daily
from quanthus.tdx_presence import TdxEvidence


class TdxRetryCollectorTests(unittest.TestCase):
    def test_only_tdx_positive_failed_1d_row_is_redispatched(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            calls = []

            def fake_run(args, *, stdout, stderr, check, timeout):
                request_path = Path(args[args.index("--requests-json") + 1].replace("/job", str(root)))
                evidence_path = Path(args[args.index("--evidence-dir") + 1].replace("/job", str(root)))
                requests = json.loads(request_path.read_text())
                evidence_path.mkdir(parents=True, exist_ok=True)
                receipt = evidence_path / "receipt.json"
                receipt.write_text('{"ok":true}\n')
                rows = []
                for request in requests:
                    status = "SUCCESS" if request["frequency"] == "5m" or calls else "EMPTY"
                    rows.append({
                        "request": request, "status": status,
                        "records": [{"close": "1"}] if status == "SUCCESS" else [],
                        "receipt": str(receipt).replace(str(root), "/job"),
                        "receipt_sha256": daily.sha(receipt),
                    })
                stdout.write(json.dumps({
                    "schema": "baostock-batch-output.v1", "results": rows,
                }).encode())
                calls.append(requests)
                return CompletedProcess(args, 0)

            evidence = TdxEvidence(
                "2026-12-04", "a" * 64, 1, {"sh.600000": "PRESENT_PRICED"},
            )
            with patch.object(daily.subprocess, "run", fake_run):
                first = daily.collect_pending(
                    root, "sha256:" + "a" * 64, "2026-12-04", ("sh.600000",),
                    evidence, round_number=1,
                )
                second = daily.collect_pending(
                    root, "sha256:" + "a" * 64, "2026-12-04", ("sh.600000",),
                    evidence, round_number=2,
                )
            self.assertEqual(first["_PENDING"], 1)
            self.assertEqual(second["_PENDING"], 0)
            self.assertEqual([[item["frequency"] for item in call] for call in calls],
                             [["1d", "5m"], ["1d"]])


if __name__ == "__main__":
    unittest.main()
