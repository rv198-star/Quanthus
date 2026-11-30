"""P10 windowed news package builder for #759 daily validation supply.

Reads the isolated #735 forward-news trial inventory on CN02, selects every
sina-7x24 flash item whose first collection clock falls inside a half-open
window (start_exclusive, end_inclusive], binds the body version visible at the
window end, deduplicates with the fixed B2 rules (exact semantic binding digest,
then normalized-title near duplicates), and atomically publishes one batch
package plus an owner manifest for the #759 runner.

Raw trial use only (RAW_TRIAL_ONLY). No network access, no upstream requests;
this module only reads already archived objects and writes the isolated
daily-eval directory. Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_OWNER = "quanthus.p10.735.shadow-input.owner-return.v1"
SCHEMA_MANIFEST = "quanthus.p10.735.shadow-slice-manifest.v1"
DECISION = "READABLE_RAW_TRIAL_ONLY_SHADOW_INPUT"
TASK = "p11-sentiment-p10-current-input-handoff"
ROUND = "r4-daily-validation-supply"
NOT_READY_EXIT = 75

SEMANTIC_BIND_NOTE = (
    "semantic_sha256 recomputed per entry as sha256(encoded({payload, "
    "code_sha256, config_sha256})) of fixed forward_news_capture lineage and "
    "compared to the archived object field before admission"
)


def encoded(value) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def sha_file(path: Path) -> str:
    return sha(path.read_bytes())


def norm_title(title: str) -> str:
    title = re.sub(r"^【(.{2,40}?)】", r"\1", title or "")
    return re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]", "", title)


def trigrams(text: str) -> set:
    if len(text) < 3:
        return {text} if text else set()
    return {text[i : i + 3] for i in range(len(text) - 2)}


def parse_clock(value: str) -> datetime:
    return datetime.fromisoformat(value)


def doc_sort_key(item: dict) -> tuple:
    docid = str(item.get("source_document_id") or "")
    return (item["_first_seen_dt"], int(docid) if docid.isdigit() else 0, docid)


class WindowBuilder:
    def __init__(
        self,
        trial_root: Path,
        out_root: Path,
        code_sha256: str,
        config_sha256: str,
        config_file_sha256: str,
        producer_code_revision: str,
    ) -> None:
        self.trial_root = trial_root
        self.out_root = out_root
        self.code_sha256 = code_sha256
        self.config_sha256 = config_sha256
        self.config_file_sha256 = config_file_sha256
        self.producer_code_revision = producer_code_revision

    def object_path(self, member_sha: str) -> Path:
        return self.trial_root / "objects" / "normalized" / member_sha[:2] / member_sha

    def load_object(self, member_sha: str):
        path = self.object_path(member_sha)
        if not path.exists():
            return None
        try:
            return json.loads(path.read_bytes())
        except Exception:
            return None

    def items_in_window(self, start: datetime, end: datetime) -> list:
        db = sqlite3.connect("file:{}?mode=ro".format(self.trial_root / "state.sqlite3"), uri=True)
        start_utc = start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")
        end_utc = end.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")
        rows = db.execute(
            "SELECT id,semantic,member_sha,first_seen FROM items "
            "WHERE first_seen > ? AND first_seen <= ? ORDER BY first_seen",
            [start_utc, end_utc],
        ).fetchall()
        db.close()
        items = []
        for iid, semantic, member_sha, first_seen in rows:
            if not iid.startswith("sina-7x24:"):
                continue
            items.append(
                {
                    "id": iid,
                    "semantic": semantic,
                    "member_sha": member_sha,
                    "first_seen": first_seen,
                    "_first_seen_dt": parse_clock(first_seen),
                }
            )
        return items

    def coverage_clock(self):
        """Latest archived successful, untruncated sina-7x24 collection receipt clock.

        Reads run RESULT.json receipts newest-first. A missing run entry, a
        non-200 or truncated sina receipt stops the scan at the previous good
        coverage point; other sources never substitute for sina coverage.
        """
        runs = self.trial_root / "runs"
        if not runs.is_dir():
            return None
        best = None
        for child in sorted(runs.iterdir(), reverse=True):
            if not child.is_dir():
                continue
            result_path = child / "RESULT.json"
            if not result_path.exists():
                break
            try:
                result = json.loads(result_path.read_bytes())
            except Exception:
                break
            receipts = result.get("source_receipts") or []
            sina = [
                rc
                for rc in receipts
                if rc.get("source") == "sina-7x24"
                and rc.get("http_status") == 200
                and rc.get("truncated") is False
                and rc.get("response_completed_at")
            ]
            if not sina:
                if best is not None:
                    break
                continue
            for rc in sina:
                if best is None or rc["response_completed_at"] > best:
                    best = rc["response_completed_at"]
        return best

    def resolve_version_at_cutoff(self, member_sha: str, end: datetime):
        """Walk the revision chain back to the body version visible at the window end."""
        seen = set()
        current = member_sha
        chain = []
        while current and current not in seen:
            seen.add(current)
            obj = self.load_object(current)
            if obj is None:
                return None
            chain.append((current, obj))
            current = obj.get("previous_member_sha256")
        for sha_hex, obj in chain:
            vf = obj.get("version_first_seen_at")
            if vf and parse_clock(vf) <= end:
                return {"member_sha": sha_hex, "object": obj}
        return None

    def semantic_of(self, payload: dict) -> str:
        return sha(
            encoded(
                {
                    "payload": payload,
                    "code_sha256": self.code_sha256,
                    "config_sha256": self.config_sha256,
                }
            )
        )

    def admit(self, items: list, end: datetime):
        stats = {
            "window_rows_scanned": len(items),
            "no_usable_version_at_cutoff": 0,
            "missing_normalized_object": 0,
            "empty_body": 0,
            "missing_publication_clock": 0,
            "semantic_binding_mismatch": 0,
            "legacy_producer_revision": 0,
        }
        admitted = []
        for item in items:
            resolved = self.resolve_version_at_cutoff(item["member_sha"], end)
            if resolved is None:
                stats["no_usable_version_at_cutoff"] += 1
                continue
            obj = resolved["object"]
            payload = obj.get("payload") or {}
            if obj.get("producer_code_revision") != self.producer_code_revision:
                stats["legacy_producer_revision"] += 1
                continue
            body = payload.get("body")
            if not isinstance(body, str) or not body:
                stats["empty_body"] += 1
                continue
            publication = payload.get("source_publication") or {}
            if not publication.get("published_at"):
                stats["missing_publication_clock"] += 1
                continue
            archived_semantic = obj.get("semantic_sha256")
            recomputed = self.semantic_of(payload)
            if archived_semantic != recomputed:
                stats["semantic_binding_mismatch"] += 1
                continue
            admitted.append(
                {
                    "id": item["id"],
                    "first_seen": item["first_seen"],
                    "_first_seen_dt": item["_first_seen_dt"],
                    "member_sha": resolved["member_sha"],
                    "index_member_sha": item["member_sha"],
                    "semantic_sha256": archived_semantic,
                    "object": obj,
                    "payload": payload,
                }
            )
        stats["admitted_before_dedup"] = len(admitted)
        return admitted, stats

    def dedup(self, admitted: list, prior_reps: list):
        """B2 rules: exact semantic digest, then near-title duplicates; earliest wins.

        prior_reps are frozen representatives of earlier batches for the same
        result date; they act as already-present winners without entering output.
        """
        stats = {"exact_semantic_dups_removed": 0, "near_dups_removed": 0, "dropped_detail": []}
        ordered = sorted(admitted, key=doc_sort_key)
        winners = []
        semantic_index = {}
        title_index = []
        for rep in prior_reps:
            sem = rep.get("semantic_sha256")
            title = rep.get("title") or ""
            nt = norm_title(title)
            semantic_index.setdefault(sem, {"prior": True, "rep": rep})
            title_index.append((nt, trigrams(nt), nt[:30], {"prior": True, "rep": rep}))
        for item in ordered:
            sem = item["semantic_sha256"]
            if sem in semantic_index:
                stats["exact_semantic_dups_removed"] += 1
                stats["dropped_detail"].append(
                    {
                        "docid": item["payload"].get("source_document_id"),
                        "rule": "exact_semantic",
                        "prior": bool(semantic_index[sem].get("prior")),
                    }
                )
                continue
            title = item["payload"].get("title") or ""
            nt = norm_title(title)
            tg = trigrams(nt)
            dup = False
            for _k_nt, k_tg, k30, holder in title_index:
                if nt[:30] and nt[:30] == k30:
                    dup = True
                elif tg and k_tg:
                    union = len(tg | k_tg)
                    if union and len(tg & k_tg) / union >= 0.85:
                        dup = True
                if dup:
                    stats["near_dups_removed"] += 1
                    stats["dropped_detail"].append(
                        {
                            "docid": item["payload"].get("source_document_id"),
                            "rule": "near_title",
                            "prior": bool(holder.get("prior")),
                        }
                    )
                    break
            if dup:
                continue
            semantic_index[sem] = {"item": item}
            title_index.append((nt, tg, nt[:30], {"item": item}))
            winners.append(item)
        return winners, stats

    def batch_committed_cutoff(self, owner: dict):
        window = owner.get("window") or {}
        end = window.get("end_inclusive")
        if not end:
            return None
        try:
            return parse_clock(end)
        except Exception:
            return None

    def load_prior_representatives(self, news_root: Path, batch: str, end: datetime) -> list:
        """Frozen representatives of earlier committed batches for the same result date.

        A batch counts as earlier when its committed end_inclusive is at or
        before the current window end; ties never happen because batch roots
        are unique. The current batch identity never re-enters because its own
        owner file is absent during the build.
        """
        reps = []
        if not news_root.exists():
            return reps
        for child in sorted(news_root.iterdir()):
            if not child.is_dir() or child.name.startswith(".") or child.name.startswith("tmp"):
                continue
            owner = child / "P10-OWNER-RETURN.json"
            if not owner.exists():
                continue
            try:
                data = json.loads(owner.read_bytes())
            except Exception:
                continue
            cutoff = self.batch_committed_cutoff(data)
            if cutoff is None or cutoff > end:
                continue
            for row in (data.get("window") or {}).get("rows") or []:
                reps.append(
                    {
                        "semantic_sha256": row.get("semantic_sha256"),
                        "title": row.get("title") or "",
                        "source_document_id": row.get("source_document_id"),
                        "batch": child.name,
                    }
                )
        return reps

    def build(
        self,
        result_date: str,
        batch: str,
        start: datetime,
        end: datetime,
        signal_date: str = "",
        prev_trade_session: str = "",
        next_trade_session: str = "",
        whole_window: bool = False,
    ) -> dict:
        if not (
            batch in ("2230", "0800")
            or (
                len(batch) == 13 and batch[:8].isdigit() and batch[8] == "T" and batch[9:].isdigit()
            )
        ):
            return {
                "status": "error",
                "payload": {
                    "error": "BATCH_ID_INVALID",
                    "detail": "use 2230, 0800 or YYYYMMDDTHHMM (BJT cutoff)",
                },
                "exit_code": 2,
            }

        news_root = self.out_root / "news" / result_date
        batch_root = news_root / batch
        started = time.monotonic()
        clocks = {
            "started_at_utc": datetime.now(timezone.utc).isoformat(),
            "host": os.uname().nodename if hasattr(os, "uname") else "unknown",
        }

        effective_start = start
        repaired = False
        # whole-window repair: an explicit --whole-window batch re-covers the
        # frozen span prev_trade_session 08:00 .. result-day 08:00; callers
        # deduplicate already processed members downstream by identity keys.
        repair_day = prev_trade_session or start.date().isoformat()
        if whole_window:
            effective_start = datetime.fromisoformat(repair_day + "T08:00:00").replace(
                tzinfo=start.tzinfo
            )
            repaired = True

        coverage = self.coverage_clock()
        coverage_ok = bool(coverage) and parse_clock(coverage) >= end
        if not coverage_ok:
            not_ready = {
                "status": "not_ready",
                "result_date": result_date,
                "batch": batch,
                "reason": "SOURCE_WINDOW_NOT_YET_VERIFIED",
                "exit_code": NOT_READY_EXIT,
                "coverage_latest_first_seen": coverage,
                "required_end_inclusive": end.isoformat(),
                "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            }
            return {"status": "not_ready", "payload": not_ready, "exit_code": NOT_READY_EXIT}

        if batch_root.exists() and (batch_root / "P10-OWNER-RETURN.json").exists():
            try:
                existing = json.loads((batch_root / "P10-OWNER-RETURN.json").read_bytes())
            except Exception as exc:
                return {
                    "status": "error",
                    "payload": {
                        "error": "BATCH_PUBLISH_EXISTS_UNREADABLE",
                        "detail": type(exc).__name__,
                    },
                    "exit_code": 2,
                }
            window = existing.get("window") or {}
            if (
                window.get("start_exclusive") == effective_start.isoformat()
                and window.get("end_inclusive") == end.isoformat()
                and existing.get("decision") == DECISION
            ):
                clocks["elapsed_seconds"] = round(time.monotonic() - started, 3)
                payload = self.cli_payload(
                    existing, result_date, batch, effective_start, end, batch_root, True, clocks
                )
                return {"status": "ready", "payload": payload, "exit_code": 0, "reused": True}
            return {
                "status": "error",
                "payload": {
                    "error": "BATCH_PUBLISH_CONFLICT",
                    "detail": (
                        "existing batch package has different window or decision; "
                        "refusing to overwrite"
                    ),
                },
                "exit_code": 2,
            }

        items = self.items_in_window(effective_start, end)
        admitted, admit_stats = self.admit(items, end)
        prior = [] if repaired else self.load_prior_representatives(news_root, batch, end)
        winners, dedup_stats = self.dedup(admitted, prior)

        tmp_root = news_root / (
            "tmp-" + batch + "-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        )
        worker = tmp_root / "worker"
        final_worker = batch_root / "worker"
        content = worker / "content"
        content.mkdir(parents=True, exist_ok=True)

        entries = []
        rows = []
        for idx, item in enumerate(winners):
            slice_id = f"sina-{idx:03d}"
            obj = item["object"]
            payload = item["payload"]
            raw = self.object_path(item["member_sha"]).read_bytes()
            slice_dir = content / slice_id
            slice_dir.mkdir(parents=True, exist_ok=True)
            (slice_dir / "normalized.json").write_bytes(raw)
            content_sha = sha(raw)
            publication = payload.get("source_publication") or {}
            receipt = obj.get("raw_source_receipt") or {}
            entry = {
                "slice_id": slice_id,
                "kind": "flash-news-fulltext",
                "consumer_path": str(final_worker / "content" / slice_id / "normalized.json"),
                "consumer_format": (
                    "quanthus.p10.forward-text-record.v1 (normalized object, "
                    "contains payload.body full text)"
                ),
                "object_file_sha256": content_sha,
                "object_sha_matches_member": content_sha == item["member_sha"],
                "member_sha256": item["member_sha"],
                "index_member_sha256": item["index_member_sha"],
                "version_resolution": "asof_window_end"
                if item["member_sha"] != item["index_member_sha"]
                else "index_current",
                "semantic_sha256": item["semantic_sha256"],
                "semantic_verified": True,
                "size_bytes": len(raw),
                "source": "sina-7x24",
                "source_document_id": payload.get("source_document_id"),
                "source_url_present": bool(payload.get("source_url")),
                "producer_code_revision": obj.get("producer_code_revision"),
                "title": payload.get("title"),
                "body_len_chars": len(payload.get("body") or ""),
                "published_at": publication.get("published_at"),
                "published_precision": publication.get("precision"),
                "published_raw_present": publication.get("raw") is not None,
                "first_seen_at": obj.get("first_seen_at"),
                "version_first_seen_at": obj.get("version_first_seen_at"),
                "source_artifact_known_at": obj.get("source_artifact_known_at"),
                "receipt_response_completed_at": receipt.get("response_completed_at"),
                "qualification": obj.get("qualification"),
                "identity_status": payload.get("identity_status"),
                "origin_path_in_trial": str(self.object_path(item["member_sha"])),
            }
            entries.append(entry)
            rows.append(
                {
                    "slice_id": slice_id,
                    "kind": "flash-news-fulltext",
                    "source": "sina-7x24",
                    "source_document_id": entry["source_document_id"],
                    "title": entry["title"],
                    "semantic_sha256": entry["semantic_sha256"],
                    "published_at": entry["published_at"],
                    "published_precision": entry["published_precision"],
                    "version_first_seen_at": entry["version_first_seen_at"],
                    "receipt_response_completed_at": entry["receipt_response_completed_at"],
                    "first_seen_at": entry["first_seen_at"],
                    "path": str(final_worker / "content" / slice_id / "normalized.json"),
                    "content_sha256": content_sha,
                    "source_version_sha256": item["member_sha"],
                    "summary_at": entry["version_first_seen_at"],
                }
            )

        rows.sort(
            key=lambda row: (
                row.get("published_at") or "",
                str(row.get("source_document_id") or ""),
            )
        )

        manifest = {
            "schema": SCHEMA_MANIFEST,
            "package_note": (
                "r4 daily-validation window package; complete deduplicated "
                "window closure, no layer quotas"
            ),
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "result_date": result_date,
            "batch": batch,
            "window": {
                "start_exclusive": effective_start.isoformat(),
                "end_inclusive": end.isoformat(),
                "whole_window_repair": repaired,
            },
            "clock_classes": {
                "source_time": "published_at (vendor-stated, precision per entry)",
                "trial_receive_time": (
                    "first_seen_at / version_first_seen_at / "
                    "receipt_response_completed_at (collector clocks)"
                ),
                "package_time": clocks["started_at_utc"],
            },
            "license_use": (
                "RAW_TRIAL_ONLY internal trial use; bytes remain "
                "machine-consumable locally; no redistribution"
            ),
            "counts": {
                "total": len(entries),
                "sina_flash": len(entries),
                "dedup_verified": (
                    "exact semantic digest first, normalized-title near "
                    "duplicates second; prior frozen batches of the same result date "
                    "act as winners for cross-batch dedup"
                ),
            },
            "selection_stats": dict(
                admit_stats,
                exact_semantic_dups_removed=dedup_stats["exact_semantic_dups_removed"],
                near_dups_removed=dedup_stats["near_dups_removed"],
                prior_batch_representatives=len(prior),
                final_rows=len(rows),
            ),
            "dropped_detail": dedup_stats["dropped_detail"][:400],
            "entries": entries,
        }
        (worker / "MANIFEST.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1))

        result = {
            "schema": SCHEMA_OWNER,
            "task": TASK,
            "round": ROUND,
            "result_date": result_date,
            "batch": batch,
            "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
            "decision": DECISION,
            "body_entry": {
                "flash": "normalized.json payload.body",
                "relative_paths_resolve_from": str(final_worker),
            },
            "window": {
                "result_date": result_date,
                "signal_date": signal_date or effective_start.date().isoformat(),
                "prev_trade_session": prev_trade_session,
                "next_trade_session": next_trade_session,
                "start_exclusive": effective_start.isoformat(),
                "end_inclusive": end.isoformat(),
                "whole_window_repair": repaired,
                "counts": {"flash-news-fulltext": len(rows)},
                "rows": rows,
            },
            "coverage": {
                "window_is_complete_closure": True,
                "coverage_latest_first_seen": coverage,
                "coverage_verified_at_utc": clocks["started_at_utc"],
            },
            "selection_stats": manifest["selection_stats"],
            "gaps": [],
            "handling": {
                "use": "RAW_TRIAL_ONLY / #759 daily validation supply",
                "post_20261201_period_marking": (
                    "source objects carrying period POST_20261201_UNQUALIFIED are preserved as-is"
                ),
            },
            "manifest": {
                "path": str(final_worker / "MANIFEST.json"),
                "sha256": sha_file(worker / "MANIFEST.json"),
            },
            "semantic_binding": {
                "method": SEMANTIC_BIND_NOTE,
                "code_sha256": self.code_sha256,
                "config_sha256": self.config_sha256,
                "config_file_sha256_bytes": self.config_file_sha256,
                "verified_entries": len(entries),
                "mismatched_entries": 0,
            },
        }
        (worker / "RESULT.json").write_text(json.dumps(result, ensure_ascii=False, indent=1))

        # fixed order: every package member incl. RESULT.json is frozen first;
        # SHA256SUMS covers all of them; the owner receipt is written afterwards
        # and binds the complete list, so checksum_count includes RESULT.json.
        checksums = []
        for path in sorted(worker.rglob("*")):
            if path.is_file() and path.name != "SHA256SUMS":
                checksums.append((sha_file(path), str(path.relative_to(worker))))
        checksums.sort(key=lambda row: row[1])
        with open(worker / "SHA256SUMS", "w") as fh:
            for digest, rel in checksums:
                fh.write(f"{digest}  {rel}\n")
        checksum_manifest = sha_file(worker / "SHA256SUMS")

        owner = dict(result)
        owner["owner_review"] = {
            "checksum_manifest_sha256": checksum_manifest,
            "checksum_count": len(checksums),
            "require_item_bound": True,
            "checksum_scope": (
                "SHA256SUMS covers every frozen package member including RESULT.json; "
                "the owner receipt is written after the complete list and binds its digest"
            ),
        }
        owner["worker"] = {
            "root": str(final_worker),
            "result_sha256": sha_file(worker / "RESULT.json"),
            "task": TASK,
        }
        (tmp_root / "P10-OWNER-RETURN.json").write_text(
            json.dumps(owner, ensure_ascii=False, indent=1)
        )

        verify = self.verify_members(tmp_root)
        if verify is not True:
            shutil.rmtree(tmp_root, ignore_errors=True)
            return {
                "status": "error",
                "payload": {"error": "PACKAGE_MEMBER_VERIFY_FAILED", "detail": verify},
                "exit_code": 2,
            }

        clocks["elapsed_seconds"] = round(time.monotonic() - started, 3)
        clocks["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
        os.replace(tmp_root, batch_root)
        post = self.verify_package(batch_root)
        if post is not True:
            shutil.rmtree(batch_root, ignore_errors=True)
            return {
                "status": "error",
                "payload": {"error": "PACKAGE_VERIFY_FAILED", "detail": post},
                "exit_code": 2,
            }
        owner_final = json.loads((batch_root / "P10-OWNER-RETURN.json").read_bytes())
        payload = self.cli_payload(
            owner_final, result_date, batch, effective_start, end, batch_root, False, clocks
        )
        return {"status": "ready", "payload": payload, "exit_code": 0, "reused": False}

    def verify_members(self, root: Path):
        """Pre-publish check: SHA256SUMS member digests and owner decision."""
        try:
            worker = root / "worker"
            sums = {}
            for line in (worker / "SHA256SUMS").read_text().splitlines():
                digest, rel = line.split("  ", 1)
                sums[rel] = digest
            for rel, digest in sums.items():
                path = worker / rel
                if not path.exists():
                    return "missing member " + rel
                if sha_file(path) != digest:
                    return "digest mismatch " + rel
            owner = json.loads((root / "P10-OWNER-RETURN.json").read_bytes())
            if owner.get("decision") != DECISION:
                return "decision mismatch"
            return True
        except Exception as exc:
            return type(exc).__name__ + ": " + str(exc)[:120]

    def verify_package(self, root: Path):
        try:
            worker = root / "worker"
            sums = {}
            for line in (worker / "SHA256SUMS").read_text().splitlines():
                digest, rel = line.split("  ", 1)
                sums[rel] = digest
            for rel, digest in sums.items():
                path = worker / rel
                if not path.exists():
                    return "missing member " + rel
                if sha_file(path) != digest:
                    return "digest mismatch " + rel
            owner = json.loads((root / "P10-OWNER-RETURN.json").read_bytes())
            if owner.get("decision") != DECISION:
                return "decision mismatch"
            rows = (owner.get("window") or {}).get("rows") or []
            for row in rows:
                path = Path(row["path"])
                if not path.exists():
                    return "row path missing " + row["path"]
                if sha_file(path) != row["content_sha256"]:
                    return "row content mismatch " + row["slice_id"]
            return True
        except Exception as exc:
            return type(exc).__name__ + ": " + str(exc)[:120]

    def cli_payload(
        self,
        owner: dict,
        result_date: str,
        batch: str,
        start: datetime,
        end: datetime,
        batch_root: Path,
        reused: bool,
        clocks: dict,
    ) -> dict:
        owner_path = batch_root / "P10-OWNER-RETURN.json"
        rows = (owner.get("window") or {}).get("rows") or []
        return {
            "status": "ready",
            "result_date": result_date,
            "batch": batch,
            "start_exclusive": start.isoformat(),
            "end_inclusive": end.isoformat(),
            "rows": len(rows),
            "owner_manifest": str(owner_path),
            "owner_manifest_sha256": sha_file(owner_path) if owner_path.exists() else None,
            "reused_existing": reused,
            "clocks": clocks,
        }


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trial-root", type=Path, required=True)
    parser.add_argument("--out-root", type=Path, required=True)
    parser.add_argument("--result-date", required=True)
    parser.add_argument("--start-exclusive", required=True)
    parser.add_argument("--end-inclusive", required=True)
    parser.add_argument("--batch", required=True)
    parser.add_argument("--code-sha256", required=True)
    parser.add_argument("--config-sha256", required=True)
    parser.add_argument("--config-file-sha256", required=True)
    parser.add_argument("--producer-code-revision", required=True)
    parser.add_argument("--signal-date", default="")
    parser.add_argument("--prev-trade-session", default="")
    parser.add_argument("--next-trade-session", default="")
    parser.add_argument("--whole-window", action="store_true")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv if argv is not None else sys.argv[1:])
    builder = WindowBuilder(
        trial_root=args.trial_root,
        out_root=args.out_root,
        code_sha256=args.code_sha256,
        config_sha256=args.config_sha256,
        config_file_sha256=args.config_file_sha256,
        producer_code_revision=args.producer_code_revision,
    )
    start = datetime.fromisoformat(args.start_exclusive)
    end = datetime.fromisoformat(args.end_inclusive)
    outcome = builder.build(
        args.result_date,
        args.batch,
        start,
        end,
        signal_date=args.signal_date,
        prev_trade_session=args.prev_trade_session,
        next_trade_session=args.next_trade_session,
        whole_window=args.whole_window,
    )
    print(json.dumps(outcome["payload"], ensure_ascii=False))
    return outcome["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
