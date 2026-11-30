from __future__ import annotations

import gzip
import json
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from quanthus.p10_724_daily_chain import (
    CHAIN,
    DAILY,
    ChainError,
    DailyChain,
    Retryable,
    calendar_sessions,
    qualified_daily,
    verify_p12_publication,
)
from quanthus.p10_724_daily_data import BONUS, CASH, SHANGHAI, TRANSFER
from quanthus.p10_724_daily_sources import BASE_TABLES
from quanthus.pipelines.securities_warehouse.base22 import file_sha

DAY = date(2026, 11, 27)
NEXT = date(2026, 11, 30)
KNOWN = "2026-08-02T12:00:00+08:00"
CUT = datetime(2026, 11, 27, 22, 30, tzinfo=SHANGHAI)
VENUE = "venue_8c0bd9088a0dc88f28e5e7fa8efdce87"


def save(p, data):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data))
    return p


def read(p):
    return json.loads(p.read_bytes())


def stamp(hour, minute):
    return datetime(2026, 11, 27, hour, minute, tzinfo=SHANGHAI)


class Clock:
    def __init__(self):
        self.now = stamp(21, 59)

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += timedelta(seconds=seconds)


def calendar(tmp, *, skip_mapping=False):
    start = DAY - timedelta(days=110)
    opens = [
        str(d)
        for i in range((NEXT - start).days + 1)
        if (d := start + timedelta(days=i)).weekday() < 5
    ]
    venue = {
        "status": "AVAILABLE",
        "sessions": opens,
        "next_session": {str(DAY): "2026-12-01" if skip_mapping else str(NEXT)},
    }
    root = tmp / "forward"
    descriptor = save(
        root / "v1/descriptor.json",
        {
            "schema_version": "quanthus.forward-calendar.v1",
            "version": "v1",
            "coverage": {"start": str(start), "end": str(NEXT)},
            "venues": {"SSE": venue, "SZSE": venue},
        },
    )
    save(
        root / "CURRENT_FORWARD_CALENDAR.json",
        {
            "schema_version": "quanthus.forward-calendar-pointer.v1",
            "version": "v1",
            "descriptor": "v1/descriptor.json",
            "descriptor_sha256": file_sha(descriptor),
            "published_at": KNOWN,
            "available_at": KNOWN,
        },
    )
    return root


def listing(i):
    return {
        "security_id": f"security_{i}",
        "listing_id": f"listing_{i}",
        "venue_id": VENUE,
        "listing_code": f"00000{i}",
        "knowledge_from": KNOWN,
        "effective_from": "2026-01-01",
        "board_code": "MAIN",
        "listing_currency": "CNY",
    }


def source_artifacts(tmp):
    base = tmp / "base"
    maps = tmp / "h1"
    actions = tmp / "actions"
    shared = {
        "roster": [listing(i) for i in range(1, 6)],
        "regimes": [
            {
                "knowledge_from": KNOWN,
                "effective_from": "2020-01-01",
                "board_code": "SZ_main",
                "security_status": None,
                "venue_id": VENUE,
                "regime_type": "PERCENT_LIMIT",
                "upper_limit_ratio": "0.1",
                "lower_limit_ratio": "0.1",
            }
        ],
        "status_intervals": [],
        "adjustment_factors": [
            {
                "adjustment_method": "PROVIDER_ADJUST_FACTOR",
                "security_id": listing(i)["security_id"],
                "knowledge_from": KNOWN,
                "anchor_date": "2026-08-01",
                "effective_from": "2026-08-01",
                "effective_to": None,
            }
            for i in range(1, 6)
        ],
        "actions": [
            {
                "action_status": "IMPLEMENTED",
                "action_type": "CASH_DIVIDEND",
                "corporate_action_id": f"action_{i}",
                "security_id": f"security_{i}",
                "ex_date": ex,
                "knowledge_from": known,
                "announced_at": "2026-11-23T14:00:00+08:00",
                "source_artifact_sha256": "sha256:" + "a" * 64,
                "source_record_id": f"source_{i}",
            }
            for i, ex, known in (
                (1, "2026-11-26", KNOWN),
                (2, "2026-11-27", KNOWN),
                (4, str(NEXT), KNOWN),
                (5, "2026-11-27", "2026-11-28T01:00:00+08:00"),
            )
        ],
        "terms": [
            {
                "knowledge_from": KNOWN,
                "corporate_action_id": f"action_{i}",
                "term_type": "CASH_AMOUNT_PER_SHARE",
                "currency": "CNY",
                "amount_per_share": "0.015",
            }
            for i in (1, 4, 5)
        ],
    }
    entries = []
    tables = {}
    for role, name in BASE_TABLES.items():
        rel = f"payload/{name}/selected.json"
        p = save(base / rel, shared[role])
        entries.append({"path": rel, "sha256": file_sha(p), "size_bytes": p.stat().st_size})
        tables[name] = {"members": [[rel, file_sha(p), p.stat().st_size, "READABLE", None]]}
    manifest = save(base / "manifest.json", {"files": entries})
    save(maps / "BASE-MEMBERS.json", {"manifest_sha256": file_sha(manifest), "tables": tables})
    register = save(actions / "events.json", [])
    save(
        actions / "index.json",
        {
            "schema_version": "quanthus.p10.724.action-register-receipt.v1",
            "observed_at": stamp(19, 1).isoformat(),
            "negative_coverage": {"start": "2026-07-01", "end": str(DAY)},
            "member": {"path": register.name, "sha256": file_sha(register)},
        },
    )
    p1 = save(
        actions / "p1.json",
        [{"stock_code": "000005", "effective_date": str(DAY), "reason_code": "FROZEN_P1"}],
    )
    return {
        "base_root": str(base),
        "h1_root": str(maps),
        "action_root": str(actions),
        "action_register": {"receipt": "index.json"},
        "pit_exceptions": {"path": p1.name, "sha256": file_sha(p1)},
    }


def commit_daily(cfg, *, completed_at=None, status="QUALIFIED_1D_NATIVE5M"):
    completed_at = completed_at or stamp(21, 0)
    job = Path(cfg["daily_root"])
    run = job / "T-attempt"
    core = run / "core"
    rel = f"payload/dwd_security_bar/market_date={DAY}/member.json"
    base_sha = file_sha(Path(cfg["sources"]["base_root"]) / "manifest.json")
    bars = save(
        core / rel,
        [
            {
                "interval_size": "1d",
                "price_basis": "none",
                "currency": "CNY",
                "listing_id": f"listing_{i}",
                # DWD bars have no security_id. The date is the exclusive end.
                "observation_end": "2026-11-28T00:00:00+08:00",
                "knowledge_from": stamp(18, 25).isoformat(),
                "close": "3.14",
                "record_source": "test-provider",
            }
            for i in range(1, 6)
        ],
    )
    manifest = save(
        core / "manifest.json",
        {
            "market_date": str(DAY),
            "product_scope": "daily-core-v1",
            "consumable_intervals": ["1d"],
            "base": {"manifest_sha256": base_sha},
            "files": [{"path": rel, "sha256": file_sha(bars)}],
        },
    )
    core_sha = file_sha(manifest)
    (core / "READY").write_text(core_sha + "\n")
    value = {
        "kind": DAILY,
        "status": status,
        "market_date": str(DAY),
        "completed_at": completed_at.isoformat(),
        "core": str(core),
        "core_manifest_sha256": core_sha,
        "base_manifest_sha256": base_sha,
    }
    receipt = save(run / "receipt.json", value)
    save(run / "READY", {"receipt_sha256": file_sha(receipt)})
    save(run / "core-receipt.json", {**value, "status": "CORE_READY_5M_PENDING"})
    save(job / "DATES.json", {"kind": DAILY, "dates": {str(DAY): value}})
    save(
        Path(cfg["sources"]["h1_root"]) / "DAILY-MEMBERS.json",
        {"entries": {str(DAY): {"core_manifest": {"sha256": core_sha}}}},
    )
    return core_sha


def setup(tmp):
    calendar(tmp)
    formal = save(tmp / "formal.json", {"schema_version": "fixture-template"})
    return save(
        tmp / "config.json",
        {
            "schema": CHAIN,
            "deployment_mode": "isolated",
            "daily_root": str(tmp / "daily"),
            "run_root": str(tmp / "chain"),
            "p12_root": str(tmp / "p12"),
            "forward_calendar_root": str(tmp / "forward"),
            "sources": source_artifacts(tmp),
            "producer": {"launcher": "/test/launcher", "deployment": "/test/deployment"},
            "p12": {
                "coverage_registration_root": str(tmp / "registered"),
                "formal_runner_config": str(formal),
                "formal_runner_config_sha256": file_sha(formal),
                "python": "/test/python",
                "code_root": "/test/p12-code",
                "account_mode": "simulation",
                "account_id": "test-account",
                "sidecar_root": "/test/sidecar",
            },
        },
    )


def register_coverage(cfg, chain, core_sha):
    d2 = chain.run_dir / "D2-COVERAGE.json.gz"
    root = Path(cfg["p12"]["coverage_registration_root"]) / str(DAY)
    signed = save(root / "signed.json", {"signed_original": {"original_sha256": file_sha(d2)}})
    save(root / "coverage-publication-receipt.json", {"authoritative_version": "v1"})
    save(
        root / "coverage-registration.json",
        {
            "batch": {
                "batch_id": "fixture-batch",
                "market_date": str(DAY),
                "decision_cutoff": CUT.isoformat(),
                "h1": {"core_manifest_sha256": core_sha},
                "member_root": {"root": str(root)},
            },
            "entries": [
                {
                    "version": {
                        "signed_version": "v1",
                        "original_location": signed.name,
                        "original_sha256": file_sha(signed),
                    }
                }
            ],
        },
    )


def publication(root, core_sha, clock):
    producing = "test-publisher-id"
    p = save(
        root / f"daily-packages/{DAY}.json",
        {
            "market_date": str(DAY),
            "published_at": clock().isoformat(),
            "package_id": f"p12-daily-{DAY}",
            "published_by_run_id": producing,
            "input_evidence": {"manifest_sha256": core_sha},
            "decision_set": {"source_id": "test-runner", "market_date": str(DAY), "decisions": []},
        },
    )
    save(root / "publisher-registry.json", {"sources": {"test-runner": {str(DAY): file_sha(p)}}})
    receipt = {
        "status": "PUBLISHED",
        "account_id": "test-account",
        "market_date": str(DAY),
        "run_id": producing,
        "package": {"package_id": f"p12-daily-{DAY}", "file_sha256": file_sha(p)},
        "evaluation_receipt": {"evaluated_count": 1, "evaluated_universe": ["000003"]},
    }
    save(root / f"daily-runs/{producing}.json", receipt)
    return receipt


def test_calendar_exact_coverage_and_closed_day(tmp_path):
    ca = calendar(tmp_path)
    sessions = calendar_sessions(ca, DAY, CUT)
    assert sessions[sessions.index(DAY) + 1] == NEXT
    assert calendar_sessions(ca, date(2026, 11, 28), CUT) is None
    missing = calendar(tmp_path, skip_mapping=True)
    with pytest.raises(ValueError, match="skips"):
        calendar_sessions(missing, DAY, CUT)


def test_chain_recovery_dependencies_cutoff_and_same_day_restart(tmp_path, monkeypatch):
    path = setup(tmp_path)
    cfg = read(path)
    clock = Clock()
    chain = DailyChain(path, DAY, now=clock, sleep=clock.sleep)
    called = []
    sha = None

    def fake_run(command, stage, stop, label=""):
        nonlocal sha
        called.append((stage, clock(), label))
        assert clock() < stop
        if stage == "daily" and command[1] == "daily":
            raise Retryable("test daily first attempt failed")
        if stage == "daily":
            assert command[1] == "recovery" and str(DAY) in command
            sha = commit_daily(cfg, completed_at=clock())
            return b"{}"
        assert "--decision-cutoff" in command
        assert (chain.run_dir / "D4-LIMITS.parquet").is_file()
        if not label:
            return b'{"status":"PRECHECK"}'
        assert clock() == CUT
        clock.sleep(2)
        root = Path(cfg["p12_root"])
        receipt = publication(root, sha, clock)
        registration = Path(cfg["p12"]["coverage_registration_root"]) / str(DAY)
        receipt["source_closure"] = {
            "consumption_evidence": {
                "formal_action_coverage": {
                    "original_sha256": file_sha(chain.run_dir / "D2-COVERAGE.json.gz"),
                    "batch_id": "fixture-batch",
                    "registration": {"original_sha256": file_sha(registration / "signed.json")},
                }
            }
        }
        save(root / f"daily-runs/{receipt['run_id']}.json", receipt)
        return json.dumps(receipt).encode()

    monkeypatch.setattr(chain, "_exec", fake_run)
    assert chain.run("acquire")["status"] == "DAILY_READY"
    assert (chain.run_dir / "cutoff-alert.json").is_file()
    original = chain._p12

    def register_then_run(qualified, d2, d4):
        register_coverage(cfg, chain, sha)
        return original(qualified, d2, d4)

    monkeypatch.setattr(chain, "_p12", register_then_run)
    assert chain.run("derive")["status"] == "COMPLETE"
    assert [item[0] for item in called] == ["daily", "daily", "p12", "p12"]
    state = read(chain.state_path)
    assert state["attempts"] == {"daily": 2, "d2": 1, "d4": 1, "p12": 1}
    d2 = json.loads(gzip.decompress(Path(state["success"]["d2"]["path"]).read_bytes()))
    assert [row["scan_state"] for row in d2] == [
        "verified_event",
        "unknown",
        "verified_none",
        "verified_none",
        "unknown",
    ]
    assert json.loads(d2[0]["scan_detail"]["events"][0]["terms"])[CASH] == "0.015"
    assert set(json.loads(d2[0]["scan_detail"]["events"][0]["terms"])) >= {CASH, BONUS, TRANSFER}
    assert d2[1]["scan_detail"]["reason"] == "implemented_action_lacks_bound_terms"
    assert d2[-1]["scan_detail"]["reason"] == "p1_exception_in_window"
    d4 = pq.read_table(state["success"]["d4"]["path"]).to_pylist()
    r = next(row for row in d4 if row["listing_code"] == "000004")
    assert r["reference_price"] == "3.125"
    assert (r["upper_limit"], r["lower_limit"]) == ("3.44", "2.81")
    assert all(row["exec_open"] is None and row["execution_date"] == str(NEXT) for row in d4)
    assert read(chain.run_dir / "P12-VERIFIED.json")["timeliness"] == "LATE"
    d2_sha = state["success"]["p12"]["sha256"]
    assert chain.run("derive")["status"] == "COMPLETE"
    assert len(called) == 4
    assert read(chain.state_path)["success"]["p12"]["sha256"] == d2_sha
    Path(state["success"]["p12"]["path"]).write_text("{}")
    with pytest.raises(ValueError, match="digest mismatch"):
        chain.run("derive")


def test_retry_allowance_persists_and_binds_exact_date(tmp_path, monkeypatch):
    path = setup(tmp_path)
    cfg = read(path)
    clock = Clock()
    c = DailyChain(path, DAY, now=clock, sleep=clock.sleep)
    clock.now = stamp(17, 30)
    attempts = []

    def fail(command, *_):
        attempts.append(command[1])
        raise Retryable("upstream failed")

    monkeypatch.setattr(c, "_exec", fail)
    with pytest.raises(ValueError, match="retry allowance"):
        c.run("acquire")
    with pytest.raises(ValueError, match="retry allowance"):
        c.run("acquire")
    assert attempts == ["daily", "recovery", "recovery"]
    alerts = list(c.run_dir.glob("*alert.json"))
    assert len(alerts) == 1
    alert = read(alerts[0])
    assert alert["observed_at"] == stamp(17, 32).isoformat()
    assert alert["terminal_failure"]["stage"] == "daily"
    assert "retry allowance" in alert["terminal_failure"]["reason"]
    commit_daily(cfg)
    index = Path(cfg["daily_root"]) / "DATES.json"
    v = read(index)
    v["dates"][str(DAY)]["market_date"] = "2026-11-26"
    save(index, v)
    with pytest.raises(ValueError, match="different date"):
        qualified_daily(Path(cfg["daily_root"]), DAY, CUT, clock())


def test_independent_core_uses_core_receipt_and_late_clock(tmp_path):
    path = setup(tmp_path)
    cfg = read(path)
    commit_daily(cfg, completed_at=stamp(22, 31), status="CORE_READY_5M_HELD_SOURCE_QUALITY")
    daily = qualified_daily(Path(cfg["daily_root"]), DAY, CUT, stamp(22, 32))
    assert daily["timeliness"] == "LATE" and daily["receipt"].endswith("core-receipt.json")


def test_package_verification_rejects_missing_evaluation_registry_or_same_day_bytes(tmp_path):
    core = "sha256:" + "c" * 64
    clock = Clock()
    r = publication(tmp_path, core, clock)
    assert verify_p12_publication(tmp_path, DAY, "test-account", core, r, clock())["evaluated"] == 1
    run = tmp_path / f"daily-runs/{r['run_id']}.json"
    r["evaluation_receipt"] = {}
    save(run, r)
    with pytest.raises(ValueError, match="no evaluated scope"):
        verify_p12_publication(tmp_path, DAY, "test-account", core, r, clock())
    save(tmp_path / "publisher-registry.json", {"sources": {}})
    with pytest.raises(ValueError, match="source registry"):
        verify_p12_publication(tmp_path, DAY, "test-account", core, r, clock())


def test_existing_closed_day_warehouse_supply_still_runs(tmp_path, monkeypatch):
    path = setup(tmp_path)
    cfg = read(path)
    root = tmp_path / "event-releases"
    cfg["producer"]["closed_event_root"] = str(root)
    save(path, cfg)
    closed = date(2026, 11, 28)
    now = datetime(2026, 11, 28, 17, 30, tzinfo=SHANGHAI)
    chain = DailyChain(path, closed, now=lambda: now)
    called = []

    def close_event(argv, *_):
        assert argv[1] == "daily" and argv[-1] == str(closed)
        called.append(argv)
        release = save(root / str(closed) / "release.json", {"kind": "test-event-source"})
        save(
            Path(cfg["daily_root"]) / "DATES.json",
            {
                "kind": DAILY,
                "dates": {
                    str(closed): {
                        "kind": DAILY,
                        "market_date": str(closed),
                        "status": "AUTHORITATIVE_CLOSED_EVENT_SOURCE_READY",
                        "price_provider_requests": 0,
                        "event_source": str(release.parent),
                        "event_manifest_sha256": file_sha(release),
                    }
                },
            },
        )
        return b"{}"

    monkeypatch.setattr(chain, "_exec", close_event)
    assert chain.run("acquire")["closed_delivery"]["event_manifest_sha256"]
    assert chain.run("derive") == {"market_date": str(closed), "status": "NON_TRADING_DAY"}
    assert len(called) == 1 and not (chain.run_dir / "D2-COVERAGE.json.gz").exists()


def test_p12_nonzero_publication_and_nonzero_conflict_are_refused(tmp_path, monkeypatch):
    cfg = setup(tmp_path)
    c = DailyChain(cfg, DAY, now=lambda: stamp(22, 31), sleep=lambda _: time.sleep(0.005))
    c.run_dir.mkdir(parents=True)
    c.state = {"attempts": {"p12": 1}, "success": {}}
    monkeypatch.setattr(c, "_p12_process_options", lambda _: {})

    def exec_nonzero(body, label):
        script = f"import sys;print({json.dumps(body)!r});sys.exit(1)"
        return c._exec([sys.executable, "-c", script], "p12", stamp(23, 0), label)

    with pytest.raises(Retryable, match="p12 process exited 1"):
        exec_nonzero({"status": "PUBLISHED"}, "-published")
    with pytest.raises(ChainError, match="same-date package conflict") as exc:
        exec_nonzero(
            {"status": "FAILED", "error": {"reason_code": "PACKAGE_EXISTS_DIFFERS"}},
            "-conflict",
        )
    assert not isinstance(exc.value, Retryable)
