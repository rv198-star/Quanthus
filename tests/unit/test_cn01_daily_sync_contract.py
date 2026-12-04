from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from validate_cn01_daily_sync_contract import validate  # noqa: E402

CONTRACT_FILES = [
    Path("config/schedules/cn01_daily_sync.v1.json"),
    Path("config/pipelines/cn01_daily_publish.v1.json"),
    Path("config/schemas/cn01-daily-sync.v1.json"),
    Path("docs/contracts/cn01-daily-sync-contract.v1.md"),
    Path("ops/systemd/quanthus-cn01-daily-sync@.service.example"),
    Path("ops/systemd/quanthus-cn01-daily-sync.timer.example"),
]


class Cn01DailySyncContractTests(unittest.TestCase):
    def _copy_tree(self) -> Path:
        directory = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, directory, True)
        for relative in CONTRACT_FILES:
            destination = directory / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / relative, destination)
        return directory

    def test_repository_contract_files_are_valid(self) -> None:
        errors = validate(ROOT)
        self.assertEqual(errors, [])

    def test_non_null_unfrozen_s3_value_is_rejected(self) -> None:
        tree = self._copy_tree()
        pipeline_path = tree / "config" / "pipelines" / "cn01_daily_publish.v1.json"
        payload = json.loads(pipeline_path.read_text(encoding="utf-8"))
        payload["targets"]["s3_daily_backup"]["unfrozen"]["bucket"] = "replace-with-bucket"
        pipeline_path.write_text(json.dumps(payload), encoding="utf-8")
        errors = validate(tree)
        self.assertTrue(any("bucket" in error for error in errors), errors)

    def test_non_contract_only_activation_is_rejected(self) -> None:
        tree = self._copy_tree()
        schedule_path = tree / "config" / "schedules" / "cn01_daily_sync.v1.json"
        payload = json.loads(schedule_path.read_text(encoding="utf-8"))
        payload["activation_mode"] = "active"
        schedule_path.write_text(json.dumps(payload), encoding="utf-8")
        errors = validate(tree)
        self.assertTrue(any("contract_only" in error for error in errors), errors)

    def test_flat_s3_key_layout_is_rejected(self) -> None:
        tree = self._copy_tree()
        pipeline_path = tree / "config" / "pipelines" / "cn01_daily_publish.v1.json"
        payload = json.loads(pipeline_path.read_text(encoding="utf-8"))
        payload["targets"]["s3_daily_backup"]["object_key_template"] = "backups/quanthus-daily/<manifest-sha256>"
        pipeline_path.write_text(json.dumps(payload), encoding="utf-8")
        errors = validate(tree)
        self.assertTrue(any("key template" in error or "manifest-sha" in error for error in errors), errors)


if __name__ == "__main__":
    unittest.main()
