"""Shared formal action-coverage input fixture builders.

Round coverage-admission-fix-dev1-succ6-r1.  Synthetic artifacts in the
p12.formal-coverage-input.v1 shape (P11 consumption convention v1 / P10 supply
field map): identity/applicability semantics mirror the October three-security
signed family (same register/issuer-artifact style) while remaining fully
synthetic - no real supply bytes are ever read or fabricated.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, time, timedelta
from pathlib import Path


def _sha(obj) -> str:
    return "sha256:" + hashlib.sha256(
        json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def weekday_sessions(n: int, end: date) -> list[date]:
    out: list[date] = []
    day = end
    while len(out) < n:
        if day.weekday() < 5:
            out.append(day)
        day -= timedelta(days=1)
    return sorted(out)


DEFAULT_SECURITY = {
    "security_code": "600000",
    "security_id": "security-600000",
    "listing_id": "listing-600000",
    "venue_id": "SSE",
}

# Coverage states used across the matrix: the fixture's proven clock sits
# inside the qualified same-day window (16:00+08 - after H1 member knowledge
# and before the 22:30+08 purpose cutoff).
def _proven(market_date: date) -> str:
    tz8 = timezone8()
    return datetime.combine(market_date, time(16, 0), tz8).isoformat()


def timezone8():
    from datetime import timezone as _tz

    return _tz(timedelta(hours=8))


def window_sessions(market_date: date) -> dict:
    """Authoritative scan/returns windows matching the H1 fixture calendar."""
    days = weekday_sessions(330, market_date)
    idx = days.index(market_date)
    scan = [days[idx - 1], market_date]
    start = max(0, idx - 60)
    returns = days[start : idx + 1]
    return {
        "scan": scan,
        "returns": returns,
        "scan_sessions": [
            {"session_id": "cal-" + d.isoformat(), "date": d.isoformat()} for d in scan
        ],
        "returns_sessions": [
            {"session_id": "cal-" + d.isoformat(), "date": d.isoformat()} for d in returns
        ],
    }


def make_window(market_date: date, wname: str, *, state: str,
                events=None, register: str = "reg-syn-600000",
                refs=None, proven_at: str | None = None,
                negative_closure: bool = True, pending=None) -> dict:
    win = window_sessions(market_date)
    sessions = win["scan_sessions"] if wname == "scan_two_session" else win["returns_sessions"]
    out = {
        "event_state": state,
        "sessions": sessions,
        "events": list(events or ()),
        "refs": list(refs or (
            {
                "member": "signed/coverage/600000/" + wname + ".json",
                "row_ref": wname + ":600000:" + market_date.isoformat(),
                "sha256": "sha256:" + hashlib.sha256(
                    ("ref-" + wname + "-600000").encode()
                ).hexdigest(),
            },
        )),
    }
    if state in ("verified_none", "verified_event"):
        out["register_id"] = register
        out["proven_at"] = proven_at or _proven(market_date)
    if state == "verified_none" and negative_closure:
        out["negative_closure"] = {
            "authority": "signed-negative-closure-v1",
            "scope": wname,
        }
    if state in ("unknown", "unresolved"):
        out["pending"] = dict(pending or {"missing": "coverage material absent"})
    return out


def make_coverage_doc(market_date: date, *, cutoff: datetime, core_sha256: str,
                      securities=None, pool_sha256: str | None = None,
                      batch_id: str = "syn-batch-1") -> dict:
    """Build one synthetic coverage input artifact body.

    securities: list of dicts with keys security_code/security_id/listing_id/
    venue_id/scan/returns (window state specs per make_window) - callers pass
    make_window outputs or None to omit a window record entirely.
    """
    pool_rows = []
    for spec in securities or [dict(DEFAULT_SECURITY)]:
        row = {
            "security_code": spec["security_code"],
            "security_id": spec["security_id"],
            "listing_id": spec["listing_id"],
            "venue_id": spec["venue_id"],
            "windows": {},
        }
        for wname in ("scan_two_session", "returns_61_session"):
            win_spec = spec.get(wname, "verified_none")
            if win_spec is None:
                continue
            if isinstance(win_spec, str):
                row["windows"][wname] = make_window(
                    market_date, wname, state=win_spec,
                    register="reg-syn-" + spec["security_code"],
                )
            else:
                row["windows"][wname] = win_spec
        pool_rows.append(row)
    return {
        "schema_version": "p12.formal-coverage-input.v1",
        "signed_original": {
            "coverage_id": "syn-coverage-600000-v1",
            "signer": "p10.signed-action-coverage.synthetic",
            "signed_version": "1.0.0",
            "original_location": "synthetic://coverage/original",
            "original_sha256": "sha256:" + hashlib.sha256(b"synthetic-original").hexdigest(),
            "member_register_version": "syn-register-v1",
            "revision_basis": "synthetic fixture - no real revisions",
        },
        "batch_binding": {
            "batch_id": batch_id,
            "market_date": market_date.isoformat(),
            "decision_cutoff": cutoff.isoformat(),
            "pool_sha256": pool_sha256 or _sha({"pool": [s["security_code"] for s in (securities or [dict(DEFAULT_SECURITY)])]}),
            "h1": {
                "core_manifest_sha256": core_sha256,
                "source_id": "p10-daily-core-base24",
                "source_version": "daily-core-v1",
            },
        },
        "pool": pool_rows,
    }


def write_coverage_artifact(tmp_path: Path, market_date: date, *, cutoff: datetime,
                            core_sha256: str, securities=None, name: str = "coverage-input.json",
                            pool_sha256: str | None = None,
                            batch_id: str = "syn-batch-1") -> dict:
    doc = make_coverage_doc(
        market_date, cutoff=cutoff, core_sha256=core_sha256,
        securities=securities, pool_sha256=pool_sha256, batch_id=batch_id,
    )
    path = tmp_path / name
    body = (json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True) + chr(10)).encode()
    path.write_bytes(body)
    return {
        "path": path,
        "sha256": "sha256:" + hashlib.sha256(body).hexdigest(),
        "doc": doc,
    }


def write_coverage_config(tmp_path: Path, base_cfg: dict, *, market_date: date,
                          cutoff: datetime, core_sha256: str,
                          securities=None, mode: str = "verified_none",
                          batch_id: str = "syn-batch-1") -> dict:
    """Write the coverage artifact + a config copy binding it; return config."""
    spec = _mode_securities(mode, market_date) if securities is None else securities
    artifact = write_coverage_artifact(
        tmp_path, market_date, cutoff=cutoff, core_sha256=core_sha256,
        securities=spec, batch_id=batch_id,
    )
    cfg = dict(base_cfg)
    cfg["coverage_input"] = {
        "path": str(artifact["path"]),
        "sha256": artifact["sha256"],
    }
    return cfg


def _mode_securities(mode: str, market_date: date):
    base = dict(DEFAULT_SECURITY)
    if mode == "verified_none":
        return [base]
    if mode == "unknown_scan":
        row = dict(base)
        row["scan_two_session"] = make_window(
            market_date, "scan_two_session", state="unknown",
        )
        return [row]
    if mode == "verified_event_scan":
        row = dict(base)
        row["scan_two_session"] = make_window(
            market_date, "scan_two_session", state="verified_event",
            events=[{"effective_date": (market_date - timedelta(days=1)).isoformat(), "kind": "cash_dividend"}],
        )
        return [row]
    return [base]


# --- registration-carrier fixture builders (combined acceptance checklist) ---

def _canon(obj) -> str:
    return "sha256:" + hashlib.sha256(
        json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def _vis_interval(kind: str, cutoff: datetime, market_date: date) -> dict:
    """One visibility interval for a chain entry; empty dict = unknown."""
    tz8 = timezone8()
    day16 = datetime.combine(market_date, time(16, 0), tz8)
    day1630 = datetime.combine(market_date, time(16, 30), tz8)
    after = cutoff + timedelta(minutes=15)
    if kind == "visible":
        return {"start": day16.isoformat(), "end": day1630.isoformat()}
    if kind == "visible_late":
        # visible only AFTER the cutoff: the revise/withdraw never replaces
        # the in-cutoff version.
        return {"start": after.isoformat(), "end": (after + timedelta(minutes=30)).isoformat()}
    if kind == "crossing":
        return {
            "start": (cutoff - timedelta(hours=2)).isoformat(),
            "end": after.isoformat(),
        }
    if kind == "not_yet":
        return {"start": after.isoformat(), "end": (after + timedelta(minutes=30)).isoformat()}
    return {}


def write_coverage_registration(
    tmp_path: Path, market_date: date, *, cutoff: datetime, core_sha256: str,
    securities=None, batch_id: str = "syn-batch-1",
    artifact_name: str = "coverage-input.json",
    visibility: str = "visible",
    doc_override=None,
    extra_versions=None,
    receipt_overrides=None,
) -> dict:
    """Build the versioned batch root + append index + publication receipt.

    Layout per the combined acceptance registration contract: the coverage
    input artifact lives INSIDE the batch member root with a manifest
    inventory; the append index (quanthus.p12.726.coverage-registration.v1)
    pins the artifact bytes and the member-root manifest; the authoritative
    publication receipt anchors batch scope/authoritative version/index head.

    visibility: visible (ends before cutoff) | not_yet (starts after cutoff)
    | crossing (straddles cutoff) | unknown (no visible interval).
    """
    tz8 = timezone8()
    securities = securities if securities is not None else [dict(DEFAULT_SECURITY)]
    doc = make_coverage_doc(
        market_date, cutoff=cutoff, core_sha256=core_sha256,
        securities=securities, batch_id=batch_id,
    )
    if doc_override is not None:
        doc_override(doc)
    root = tmp_path / "coverage-batch"
    root.mkdir(parents=True, exist_ok=True)
    artifact_body = (json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True) + chr(10)).encode()
    artifact_path = root / artifact_name
    artifact_path.write_bytes(artifact_body)
    artifact_sha = "sha256:" + hashlib.sha256(artifact_body).hexdigest()

    manifest = {
        "files": [
            {
                "path": artifact_name,
                "sha256": artifact_sha,
                "size_bytes": len(artifact_body),
            }
        ]
    }
    manifest_body = (json.dumps(manifest, sort_keys=True) + chr(10)).encode()
    manifest_path = root / "manifest.json"
    manifest_path.write_bytes(manifest_body)
    manifest_sha = "sha256:" + hashlib.sha256(manifest_body).hexdigest()

    day16 = datetime.combine(market_date, time(16, 0), tz8)
    day1630 = datetime.combine(market_date, time(16, 30), tz8)
    after = cutoff + timedelta(minutes=15)
    before_start = cutoff - timedelta(hours=2)
    if visibility == "visible":
        vis = {"start": day16.isoformat(), "end": day1630.isoformat()}
    elif visibility == "not_yet":
        vis = {"start": after.isoformat(), "end": (after + timedelta(minutes=30)).isoformat()}
    elif visibility == "crossing":
        vis = {"start": before_start.isoformat(), "end": after.isoformat()}
    else:
        vis = {}

    entries = [
        {
            "ordinal": 1,
            "event": "PUBLISH",
            "previous_ordinal": None,
            "version": {
                "signed_version": doc["signed_original"]["signed_version"],
                "original_location": artifact_name,
                "original_sha256": artifact_sha,
            },
            "publication": {
                "published_at": {"start": day16.isoformat()},
                "visible_at": vis,
            },
        }
    ]
    # extra_versions: list of dicts {name, mutate_doc, visibility, event,
    # withdraws} appended as REVISE/WITHDRAW chain entries ordinals 2..n.
    # Each REVISE writes its own artifact inside the member root and the
    # manifest inventory is rebuilt to carry every registered original.
    inventory_paths = [artifact_name]
    previous = 1
    for i, spec in enumerate(extra_versions or ()):
        ordinal = i + 2
        event = spec.get("event", "REVISE")
        entry = {
            "ordinal": ordinal,
            "event": event,
            "previous_ordinal": previous,
            "publication": {
                "published_at": {"start": spec.get("published_at", day1630.isoformat())},
                "visible_at": _vis_interval(spec.get("visibility", "visible"), cutoff, market_date),
            },
        }
        if event == "WITHDRAW":
            entry["withdraws_ordinal"] = spec.get("withdraws", previous)
        else:
            vdoc = make_coverage_doc(
                market_date, cutoff=cutoff, core_sha256=core_sha256,
                securities=securities, batch_id=batch_id,
            )
            mut = spec.get("mutate_doc")
            if mut is not None:
                mut(vdoc)
            vdoc["signed_original"]["signed_version"] = spec.get(
                "signed_version", "1.0." + str(ordinal - 1)
            )
            vname = spec.get("name", "coverage-input-v" + str(ordinal) + ".json")
            vbody = (json.dumps(vdoc, ensure_ascii=False, indent=1, sort_keys=True) + chr(10)).encode()
            (root / vname).write_bytes(vbody)
            vsha = "sha256:" + hashlib.sha256(vbody).hexdigest()
            inventory_paths.append(vname)
            entry["version"] = {
                "signed_version": vdoc["signed_original"]["signed_version"],
                "original_location": vname,
                "original_sha256": vsha,
            }
            if spec.get("pin_override") is not None:
                entry["version"]["original_sha256"] = spec["pin_override"]
        entries.append(entry)
        previous = ordinal
    # Rebuild the manifest inventory over every registered original.
    manifest = {
        "files": [
            {
                "path": name,
                "sha256": "sha256:" + hashlib.sha256((root / name).read_bytes()).hexdigest(),
                "size_bytes": len((root / name).read_bytes()),
            }
            for name in inventory_paths
        ]
    }
    manifest_body = (json.dumps(manifest, sort_keys=True) + chr(10)).encode()
    manifest_path.write_bytes(manifest_body)
    manifest_sha = "sha256:" + hashlib.sha256(manifest_body).hexdigest()
    head = _canon(entries[-1])
    index_doc = {
        "schema_version": "quanthus.p12.726.coverage-registration.v1",
        "coverage_id": doc["signed_original"]["coverage_id"],
        "batch": {
            "batch_id": batch_id,
            "market_date": market_date.isoformat(),
            "decision_cutoff": cutoff.isoformat(),
            "pool_sha256": doc["batch_binding"]["pool_sha256"],
            "h1": {
                "core_manifest_sha256": core_sha256,
                "source_id": "p10-daily-core-base24",
                "source_version": "daily-core-v1",
            },
            "member_root": {
                "root": str(root),
                "manifest": {"path": str(manifest_path), "sha256": manifest_sha},
            },
        },
        "entries": entries,
    }
    index_path = tmp_path / "coverage-registration.json"
    index_body = (json.dumps(index_doc, ensure_ascii=False, indent=1, sort_keys=True) + chr(10)).encode()
    index_path.write_bytes(index_body)

    receipt_doc = {
        "batch_id": batch_id,
        "authoritative_version": doc["signed_original"]["signed_version"],
        "index_head_sha256": head,
        "cutoff": cutoff.isoformat(),
    }
    for key, value in (receipt_overrides or {}).items():
        receipt_doc[key] = value
    receipt_path = tmp_path / "coverage-publication-receipt.json"
    receipt_path.write_text(json.dumps(receipt_doc, indent=1) + chr(10))

    return {
        "root": root,
        "artifact_path": artifact_path,
        "artifact_sha256": artifact_sha,
        "manifest_path": manifest_path,
        "manifest_sha256": manifest_sha,
        "index_path": index_path,
        "index_doc": index_doc,
        "head_digest": head,
        "receipt_path": receipt_path,
        "receipt_doc": receipt_doc,
        "doc": doc,
        "entries": entries,
    }


def registration_cfg_fragment(reg: dict) -> dict:
    return {
        "registration": {
            "index_path": str(reg["index_path"]),
            "batch_id": reg["index_doc"]["batch"]["batch_id"],
            "publication_receipt_path": str(reg["receipt_path"]),
        }
    }


def write_coverage_config(tmp_path: Path, base_cfg: dict, *, market_date: date,
                          cutoff: datetime, core_sha256: str,
                          securities=None, mode: str = "verified_none",
                          batch_id: str = "syn-batch-1",
                          visibility: str = "visible") -> dict:
    """Write the registration carrier + a config copy binding it; return config."""
    spec = _mode_securities(mode, market_date) if securities is None else securities
    reg = write_coverage_registration(
        tmp_path, market_date, cutoff=cutoff, core_sha256=core_sha256,
        securities=spec, batch_id=batch_id, visibility=visibility,
    )
    cfg = dict(base_cfg)
    cfg["coverage_input"] = registration_cfg_fragment(reg)
    cfg["_registration"] = reg
    return cfg

