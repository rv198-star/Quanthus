"""Synthetic contract tests for quanthus.forward_news_window (r4 daily validation).

Builds a fake trial inventory (normalized objects + sqlite index) and checks
window boundary semantics, as-of-cutoff version resolution, B2 dedup rules,
cross-batch representatives, empty packages, not_ready handling, atomic
publishing and retry idempotency. No network access.
"""

import hashlib
import json
import sqlite3
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from quanthus import forward_news_window as fnw

CODE_SHA = "880795c12dd42886e25aee0bb4cb1cd3d94cdb42ba5967b131f20597a739b719"
CONFIG_SHA = "7f22d41dc3f5888836b72414bc4d14ff7af0510c5602258aed175cf3d14b7f66"
CONFIG_FILE_SHA = "f3c0ebbb1fc5fdd36cf2c2f7c65d10ce14630ed15b3bf194dad0f0384fc66b58"
REV = "c2f96fc20a8984c8b434c4ada379f1a30f6b314d"


def encoded(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def make_object(payload, first_seen, version_first_seen, previous=None):
    payload = dict(payload)
    payload["normalizer_version"] = "p10-forward-news-raw-v1"
    semantic = sha(
        encoded({"payload": payload, "code_sha256": CODE_SHA, "config_sha256": CONFIG_SHA})
    )
    record = {
        "schema": "quanthus.p10.forward-text-record.v1",
        "payload": payload,
        "semantic_sha256": semantic,
        "source_artifact_known_at": first_seen,
        "first_seen_at": first_seen,
        "version_first_seen_at": version_first_seen,
        "case_id": None,
        "case_role": None,
        "case_policy_body_sha256": None,
        "raw_source_receipt": {"response_completed_at": first_seen},
        "previous_member_sha256": previous,
        "producer_code_revision": REV,
        "producer_code_sha256": CODE_SHA,
        "qualification": "RAW_CAPTURE_ONLY",
        "Base_release": None,
        "period": "TRIAL_20261124_30",
    }
    raw = encoded(record)
    return raw, semantic


def payload_for(docid, title, body, published_at):
    return {
        "body": body,
        "identity_status": "QUALIFIED_PIT_MAPPING_NOT_BOUND",
        "security_ids": None,
        "source": "sina-7x24",
        "source_deleted_raw": None,
        "source_document_id": docid,
        "source_entities_raw": [],
        "source_publication": {
            "published_at": published_at,
            "precision": "second",
            "raw": published_at,
        },
        "source_record_id": docid,
        "source_rich_text": None,
        "source_tags_raw": [],
        "source_update_time_raw": None,
        "source_url": "https://example.test/" + docid,
        "title": title,
        "title_basis": None,
    }


class Fixture:
    def __init__(self, root: Path):
        self.root = root
        self.trial = root / "trial"
        (self.trial / "objects" / "normalized").mkdir(parents=True)
        self.db = sqlite3.connect(str(self.trial / "state.sqlite3"))
        self.db.execute(
            "CREATE TABLE items(id TEXT PRIMARY KEY,semantic TEXT,member_sha TEXT,first_seen TEXT)"
        )
        self.db.commit()

    def add_item(self, docid, title, body, published_at, first_seen, member_overrides=None):
        versions = member_overrides or [(first_seen, None)]
        # versions: list of (version_first_seen, previous-sha-marker) oldest last
        member_shas = []
        raws = []
        prev_sha = None
        for vf, _marker in reversed(versions):
            raw, semantic = make_object(
                payload_for(docid, title, body, published_at), first_seen, vf, prev_sha
            )
            member_sha = sha(raw)
            member_shas.insert(0, member_sha)
            raws.insert(0, raw)
            prev_sha = member_sha
        # write objects; chain newest -> older
        # rebuild chain properly: oldest has previous None
        chain_shas = []
        prev = None
        for vf, _marker in versions:
            raw, semantic = make_object(
                payload_for(docid, title, body, published_at), first_seen, vf, prev
            )
            msha = sha(raw)
            chain_shas.append((vf, msha, raw))
            prev = msha
        for _vf, msha, raw in chain_shas:
            target = self.trial / "objects" / "normalized" / msha[:2] / msha
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
        newest = chain_shas[-1][1]
        newest_semantic = json.loads(chain_shas[-1][2])["semantic_sha256"]
        self.db.execute(
            "INSERT INTO items(id,semantic,member_sha,first_seen) VALUES(?,?,?,?)",
            ["sina-7x24:" + docid, newest_semantic, newest, first_seen],
        )
        self.db.commit()
        return newest

    def coverage_beyond(self, ts="2026-12-01T00:30:00.000000+00:00"):
        self.add_item(
            "cov999999", "coverage probe item", "probe body", "2026-12-01T08:29:00+08:00", ts
        )

    def close(self):
        self.db.close()
        run = self.trial / "runs" / "20991231T235959000000Z-coverage"
        run.mkdir(parents=True, exist_ok=True)
        receipt = {
            "source": "sina-7x24",
            "http_status": 200,
            "truncated": False,
            "response_completed_at": "2026-12-31T23:59:59.000000+00:00",
            "request_url": "https://zhibo.sina.com.cn/api/zhibo/feed?page=1",
        }
        (run / "RESULT.json").write_text(json.dumps({"source_receipts": [receipt]}))


class WindowTests(unittest.TestCase):
    def builder(self, root):
        return fnw.WindowBuilder(
            trial_root=root / "trial",
            out_root=root / "out",
            code_sha256=CODE_SHA,
            config_sha256=CONFIG_SHA,
            config_file_sha256=CONFIG_FILE_SHA,
            producer_code_revision=REV,
        )

    def run_build(
        self,
        root,
        result_date="2026-12-01",
        batch="2230",
        start="2026-11-30T08:00:00+08:00",
        end="2026-11-30T22:30:00+08:00",
        whole_window=False,
    ):
        b = self.builder(root)
        return b.build(
            result_date,
            batch,
            datetime.fromisoformat(start),
            datetime.fromisoformat(end),
            whole_window=whole_window,
        )

    def test_boundary_and_atomic_publish(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            fx = Fixture(root)
            # item exactly at start (exclusive) -> excluded; at end (inclusive) -> included
            fx.add_item(
                "1001",
                "开盘快讯甲",
                "正文甲",
                "2026-11-30T08:00:00+08:00",
                "2026-11-30T00:00:00.000000+00:00",
            )
            fx.add_item(
                "1002",
                "收盘快讯乙",
                "正文乙",
                "2026-11-30T22:29:00+08:00",
                "2026-11-30T14:30:00.000000+00:00",
            )
            fx.coverage_beyond()
            fx.close()
            outcome = self.run_build(root)
            self.assertEqual(outcome["status"], "ready", outcome)
            rows = outcome["payload"]["rows"]
            self.assertEqual(rows, 1)
            batch_root = root / "out" / "news" / "2026-12-01" / "2230"
            self.assertTrue((batch_root / "P10-OWNER-RETURN.json").exists())
            self.assertFalse(
                any(
                    p.name.startswith("tmp-")
                    for p in (root / "out" / "news" / "2026-12-01").iterdir()
                )
            )
            owner = json.loads((batch_root / "P10-OWNER-RETURN.json").read_text())
            row = owner["window"]["rows"][0]
            self.assertEqual(row["source_document_id"], "1002")
            self.assertTrue(Path(row["path"]).is_absolute())
            self.assertIn("owner_review", owner)
            self.assertTrue(owner["owner_review"]["require_item_bound"])
            self.assertIn("checksum_manifest_sha256", owner["owner_review"])
            self.assertEqual(owner["decision"], "READABLE_RAW_TRIAL_ONLY_SHADOW_INPUT")
            self.assertIn("signal_date", owner["window"])
            manifest = json.loads((batch_root / "worker" / "MANIFEST.json").read_text())
            entry = manifest["entries"][0]
            self.assertTrue(entry["consumer_path"].startswith("/"))
            self.assertTrue(str(entry["consumer_path"]).startswith(str(batch_root / "worker")))
            # reader-style checksum semantics: digest covers the complete final
            # SHA256SUMS including the RESULT.json row (owner receipt written after)
            import hashlib as _hl

            sums_raw = (batch_root / "worker" / "SHA256SUMS").read_bytes()
            self.assertEqual(
                _hl.sha256(sums_raw).hexdigest(),
                owner["owner_review"]["checksum_manifest_sha256"],
            )
            self.assertEqual(
                owner["owner_review"]["checksum_count"],
                len(sums_raw.decode().splitlines()),
            )
            self.assertTrue(
                any(ln.endswith("  RESULT.json") for ln in sums_raw.decode().splitlines())
            )
            # sha256sums relative members all verify
            for line in (batch_root / "worker" / "SHA256SUMS").read_text().splitlines():
                digest, rel = line.split("  ", 1)
                self.assertFalse(rel.startswith("/"))
                self.assertEqual(
                    hashlib.sha256((batch_root / "worker" / rel).read_bytes()).hexdigest(), digest
                )

    def test_retry_idempotent_same_digest(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            fx = Fixture(root)
            fx.add_item(
                "1002",
                "收盘快讯乙",
                "正文乙",
                "2026-11-30T22:29:00+08:00",
                "2026-11-30T14:30:00.000000+00:00",
            )
            fx.coverage_beyond()
            fx.close()
            first = self.run_build(root)
            second = self.run_build(root)
            self.assertEqual(
                first["payload"]["owner_manifest_sha256"],
                second["payload"]["owner_manifest_sha256"],
            )
            self.assertTrue(second["payload"]["reused_existing"])

    def test_exact_and_near_dedup(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            fx = Fixture(root)
            # same payload identity (true exact duplicate rows, as in re-forwarded same docid
            # arriving twice in the archive) -> exact semantic duplicate, earliest wins.
            # build both rows manually sharing one member object.
            first_sha = fx.add_item(
                "2001",
                "同一事项快讯",
                "同样的正文内容",
                "2026-11-30T10:00:00+08:00",
                "2026-11-30T02:00:00.000000+00:00",
            )
            import sqlite3 as _sq

            _db = _sq.connect(str(root / "trial" / "state.sqlite3"))
            _sem = _db.execute(
                "SELECT semantic FROM items WHERE id=?", ["sina-7x24:2001"]
            ).fetchone()[0]
            _db.execute(
                "INSERT INTO items(id,semantic,member_sha,first_seen) VALUES(?,?,?,?)",
                ["sina-7x24:2001@reprint", _sem, first_sha, "2026-11-30T02:01:00.000000+00:00"],
            )
            _db.commit()
            _db.close()
            fx.add_item(
                "2002",
                "完全无关的另一条",
                "无关正文",
                "2026-11-30T10:01:00+08:00",
                "2026-11-30T02:01:30.000000+00:00",
            )
            # near title duplicate with different body
            fx.add_item(
                "2003",
                "央行开展千亿逆回购操作",
                "正文一",
                "2026-11-30T11:00:00+08:00",
                "2026-11-30T03:00:00.000000+00:00",
            )
            fx.add_item(
                "2004",
                "央行开展千亿逆回购操作",
                "正文二",
                "2026-11-30T11:05:00+08:00",
                "2026-11-30T03:05:00.000000+00:00",
            )
            fx.coverage_beyond()
            fx.close()
            self.run_build(root)
            owner = json.loads(
                (
                    root / "out" / "news" / "2026-12-01" / "2230" / "P10-OWNER-RETURN.json"
                ).read_text()
            )
            rows = owner["window"]["rows"]
            docids = [r["source_document_id"] for r in rows]
            self.assertEqual(len(rows), 3)
            self.assertIn("2001", docids)
            self.assertIn("2002", docids)
            self.assertIn("2003", docids)
            stats = owner["selection_stats"]
            self.assertEqual(stats["exact_semantic_dups_removed"], 1)
            self.assertEqual(stats["near_dups_removed"], 1)

    def test_cross_batch_prior_representative(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            fx = Fixture(root)
            fx.add_item(
                "3001",
                "跨段同一事项",
                "跨段正文",
                "2026-11-30T10:00:00+08:00",
                "2026-11-30T02:00:00.000000+00:00",
            )
            fx.coverage_beyond()
            fx.close()
            first = self.run_build(root)
            self.assertEqual(first["payload"]["rows"], 1)
            # add same-matter item in the night window
            Fixture(root) if False else None
            # reuse fixture db
            db = sqlite3.connect(str(root / "trial" / "state.sqlite3"))
            raw, semantic = make_object(
                payload_for("3002", "跨段同一事项", "跨段正文", "2026-11-30T23:00:00+08:00"),
                "2026-11-30T15:00:00.000000+00:00",
                "2026-11-30T15:00:00.000000+00:00",
                None,
            )
            msha = sha(raw)
            target = root / "trial" / "objects" / "normalized" / msha[:2] / msha
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
            db.execute(
                "INSERT INTO items(id,semantic,member_sha,first_seen) VALUES(?,?,?,?)",
                ["sina-7x24:3002", semantic, msha, "2026-11-30T15:00:00.000000+00:00"],
            )
            db.commit()
            db.close()
            night = self.run_build(
                root,
                batch="0800",
                start="2026-11-30T22:30:00+08:00",
                end="2026-12-01T08:00:00+08:00",
            )
            self.assertEqual(night["status"], "ready", night)
            self.assertEqual(night["payload"]["rows"], 0)  # dropped as cross-batch duplicate
            owner = json.loads(
                (
                    root / "out" / "news" / "2026-12-01" / "0800" / "P10-OWNER-RETURN.json"
                ).read_text()
            )
            self.assertEqual(
                owner["selection_stats"]["near_dups_removed"]
                + owner["selection_stats"]["exact_semantic_dups_removed"],
                1,
            )
            self.assertEqual(owner["selection_stats"]["prior_batch_representatives"], 1)

    def test_empty_package_is_ready_not_notready(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            fx = Fixture(root)
            fx.add_item(
                "4001",
                "占位",
                "正文",
                "2026-11-30T10:00:00+08:00",
                "2026-11-30T02:00:00.000000+00:00",
            )
            fx.coverage_beyond()
            fx.close()
            outcome = self.run_build(
                root, start="2026-11-30T12:00:00+08:00", end="2026-11-30T14:00:00+08:00"
            )
            self.assertEqual(outcome["status"], "ready")
            self.assertEqual(outcome["payload"]["rows"], 0)

    def test_not_ready_when_coverage_short(self):
        # this test uses a shallow coverage receipt older than the window end
        with TemporaryDirectory() as td:
            root = Path(td)
            fx = Fixture(root)
            fx.add_item(
                "5001",
                "占位",
                "正文",
                "2026-11-30T10:00:00+08:00",
                "2026-11-30T02:00:00.000000+00:00",
            )
            fx.close()
            run = root / "trial" / "runs" / "20991231T235959000000Z-coverage" / "RESULT.json"
            data = json.loads(run.read_text())
            data["source_receipts"][0]["response_completed_at"] = "2026-11-30T06:00:00.000000+00:00"
            run.write_text(json.dumps(data))
            outcome = self.run_build(root, end="2026-12-01T08:00:00+08:00")
            self.assertEqual(outcome["status"], "not_ready")
            self.assertEqual(outcome["exit_code"], 75)
            self.assertEqual(outcome["payload"]["reason"], "SOURCE_WINDOW_NOT_YET_VERIFIED")

    def test_version_resolution_asof_cutoff(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            fx = Fixture(root)
            # first version visible before end; second revision after end -> use first
            fx.add_item(
                "6001",
                "修订事项",
                "初版正文",
                "2026-11-30T10:00:00+08:00",
                "2026-11-30T02:00:00.000000+00:00",
                member_overrides=[
                    ("2026-11-30T02:00:00.000000+00:00", None),
                    ("2026-12-01T00:30:00.000000+00:00", None),
                ],
            )
            fx.coverage_beyond()
            fx.close()
            self.run_build(root)
            owner = json.loads(
                (
                    root / "out" / "news" / "2026-12-01" / "2230" / "P10-OWNER-RETURN.json"
                ).read_text()
            )
            rows = owner["window"]["rows"]
            self.assertEqual(len(rows), 1)
            manifest = json.loads(
                (
                    root / "out" / "news" / "2026-12-01" / "2230" / "worker" / "MANIFEST.json"
                ).read_text()
            )
            entry = manifest["entries"][0]
            self.assertEqual(entry["version_resolution"], "asof_window_end")
            self.assertNotEqual(entry["member_sha256"], entry["index_member_sha256"])

    def test_whole_window_repair_when_day_batch_missing(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            fx = Fixture(root)
            fx.add_item(
                "7001",
                "早间事项",
                "正文",
                "2026-11-30T09:00:00+08:00",
                "2026-11-30T01:00:00.000000+00:00",
            )
            fx.coverage_beyond()
            fx.close()
            # no 2230 batch; 0800 requested -> whole window repair covers the morning item
            outcome = self.run_build(
                root,
                batch="0800",
                start="2026-11-30T22:30:00+08:00",
                end="2026-12-01T08:00:00+08:00",
                whole_window=True,
            )
            self.assertEqual(outcome["status"], "ready", outcome)
            self.assertEqual(outcome["payload"]["rows"], 1)
            owner = json.loads(
                (
                    root / "out" / "news" / "2026-12-01" / "0800" / "P10-OWNER-RETURN.json"
                ).read_text()
            )
            self.assertTrue(owner["window"]["whole_window_repair"])
            self.assertTrue(owner["window"]["start_exclusive"].endswith("08:00:00+08:00"))

    def test_hourly_increment_cross_batch_dedup(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            fx = Fixture(root)
            fx.add_item(
                "8001",
                "小时批事项甲",
                "正文甲",
                "2026-11-30T09:30:00+08:00",
                "2026-11-30T01:30:00.000000+00:00",
            )
            fx.add_item(
                "8002",
                "小时批事项甲",
                "正文甲转发",
                "2026-11-30T10:30:00+08:00",
                "2026-11-30T02:30:00.000000+00:00",
            )
            fx.coverage_beyond()
            fx.close()
            first = self.run_build(
                root,
                batch="20261130T1000",
                start="2026-11-30T08:00:00+08:00",
                end="2026-11-30T10:00:00+08:00",
            )
            self.assertEqual(first["status"], "ready", first)
            self.assertEqual(first["payload"]["rows"], 1)
            second = self.run_build(
                root,
                batch="20261130T1100",
                start="2026-11-30T10:00:00+08:00",
                end="2026-11-30T11:00:00+08:00",
            )
            self.assertEqual(second["status"], "ready", second)
            # 8002 repeats the same matter as 8001 -> cross-batch near-dup drop
            self.assertEqual(second["payload"]["rows"], 0)
            owner = json.loads(
                (
                    root / "out" / "news" / "2026-12-01" / "20261130T1100" / "P10-OWNER-RETURN.json"
                ).read_text()
            )
            self.assertEqual(owner["selection_stats"]["prior_batch_representatives"], 1)
            self.assertEqual(owner["selection_stats"]["near_dups_removed"], 1)

    def test_batch_id_invalid_rejected(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            fx = Fixture(root)
            fx.close()
            outcome = self.run_build(root, batch="banana")
            self.assertEqual(outcome["status"], "error")
            self.assertEqual(outcome["payload"]["error"], "BATCH_ID_INVALID")


if __name__ == "__main__":
    unittest.main()
