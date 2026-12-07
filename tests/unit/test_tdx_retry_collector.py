import json
import hashlib
import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from quanthus import cn01_astock_daily as daily
from quanthus.tdx_presence import TdxEvidence


def write_receipt(path: Path, request: dict, status: str) -> str:
    fields = ["date", "code", "open", "high", "low", "close", "volume", "amount"]
    if request["frequency"] == "1d":
        fields += ["turn", "pctChg", "tradestatus", "isST", "peTTM", "pbMRQ", "psTTM", "pcfNcfTTM"]
    else:
        fields.insert(1, "time")
    canonical = {
        "provider": "baostock", "host": "public-api.baostock.com", "port": 10030,
        "api": "query_history_k_data_plus", "frequency": request["frequency"],
        "vendor_frequency": "d" if request["frequency"] == "1d" else "5",
        "adjustflag": "3", "code": request["code"], "date": request["date"],
        "timezone": "Asia/Shanghai", "fields": fields, "first_page": 1, "page_size": 2000,
    }
    identity = hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    ).hexdigest()
    document = {
        "schema": "baostock-receipt.v2", "request": canonical,
        "request_identity_sha256": identity, "status": status,
    }
    path.write_text(json.dumps(document, sort_keys=True) + "\n")
    return daily.sha(path)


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
                rows = []
                for index, request in enumerate(requests):
                    status = "SUCCESS" if request["frequency"] == "5m" or calls else "EMPTY"
                    receipt = evidence_path / f"{index:03d}-1" / "receipt.json"
                    receipt.parent.mkdir(parents=True, exist_ok=True)
                    write_receipt(receipt, request, status)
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
