"""One date-bound systemd job for the #724 post-close handoff."""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import gzip
import io
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from quanthus.p10_724_daily_data import (
    SHANGHAI,
    build_coverage,
    build_limits,
    instant,
    json_object,
)
from quanthus.p10_724_daily_sources import bind_sources, checked, history_open_days
from quanthus.pipelines.securities_warehouse.base22 import file_sha
from quanthus.pipelines.securities_warehouse.base_build_inputs import canonical, member

CHAIN = "quanthus.p10.724.daily-chain.v1"
DAILY = "cn02_base24_daily_cycle_v1"
DAILY_QUALIFIED = "QUALIFIED_1D_NATIVE5M"
DAILY_CLOSED = "AUTHORITATIVE_CLOSED_EVENT_SOURCE_READY"
INDEPENDENT_CORE = {"CORE_READY_5M_HELD_SOURCE_QUALITY", "CORE_READY_5M_FAILED"}
FINAL_STATES = {"PUBLISHED", "ALREADY_PUBLISHED"}
ATTEMPT_CAP = 3


class ChainError(ValueError):
    """A qualified stage could not be reached in this date's window."""


class Retryable(ChainError):
    """The upstream attempt may be resumed within the same bound."""


def _write(path: Path, body: bytes, *, replace: bool = False) -> None:
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with temp.open("xb") as stream:
        stream.write(body)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        if not replace and path.exists():
            if path.read_bytes() != body:
                raise ChainError(f"published member changed: {path.name}")
        else:
            os.replace(temp, path)
            descriptor = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
    finally:
        temp.unlink(missing_ok=True)


def _save(path: Path, value: Any, *, replace: bool = False) -> None:
    _write(path, canonical(value) + b"\n", replace=replace)


def _child(parent: Path, candidate: Path) -> Path:
    if not candidate.is_absolute() or not candidate.is_relative_to(parent):
        raise ChainError("declared member is outside its approved root")
    if candidate == parent:
        raise ChainError("member path must be below its approved root")
    return member(parent, candidate.relative_to(parent).as_posix())


def _bound(path: Path, expected: str) -> None:
    checked(path, expected)


def _time(day: date, clock: str) -> datetime:
    return instant(f"{day.isoformat()}T{clock}+08:00")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def calendar_sessions(root: Path, day: date, observed: datetime) -> list[date] | None:
    """Read the existing P10 forward-calendar product and its two venue maps."""
    pointer_path = member(root, "CURRENT_FORWARD_CALENDAR.json")
    pointer_digest = file_sha(pointer_path)
    pointer = json_object(pointer_path)
    if pointer.get("schema_version") != "quanthus.forward-calendar-pointer.v1":
        raise ChainError("forward calendar pointer schema differs")
    if max(instant(pointer["published_at"]), instant(pointer["available_at"])) > observed:
        raise ChainError("forward calendar is newer than the allowed observation clock")
    descriptor_path = member(root, pointer["descriptor"])
    _bound(descriptor_path, pointer["descriptor_sha256"])
    descriptor = json_object(descriptor_path)
    _bound(descriptor_path, pointer["descriptor_sha256"])
    _bound(pointer_path, pointer_digest)
    if (
        descriptor.get("schema_version") != "quanthus.forward-calendar.v1"
        or descriptor["version"] != pointer["version"]
    ):
        raise ChainError("forward calendar descriptor differs from its pointer")
    first, last = (date.fromisoformat(descriptor["coverage"][side]) for side in ("start", "end"))
    if not first <= day <= last:
        raise ChainError("target date outside authority of the forward calendar")
    venues = [descriptor["venues"].get(name, {}) for name in ("SSE", "SZSE")]
    if any(item.get("status") != "AVAILABLE" or not item.get("sessions") for item in venues):
        raise ChainError("forward calendar needs both Shanghai and Shenzhen")
    sessions, other = ([date.fromisoformat(item) for item in venue["sessions"]] for venue in venues)
    if sessions != other or sessions != sorted(set(sessions)):
        raise ChainError("forward calendar venue sessions disagree or repeat")
    if sessions[0] < first or sessions[-1] > last:
        raise ChainError("forward calendar session falls outside its declared coverage")
    if day not in sessions:
        return None
    i = sessions.index(day)
    if len(sessions) <= i + 1:
        raise ChainError("forward calendar has no qualified next trading session")
    if any(venue["next_session"].get(str(day)) != str(sessions[i + 1]) for venue in venues):
        raise ChainError("forward calendar mapping skips or disagrees on the next session")
    return sessions


def qualified_daily(root: Path, day: date, cutoff: datetime, observed: datetime) -> dict[str, Any]:
    """Read the exact production index, committed receipt and core READY bytes."""
    try:
        index = json_object(root / "DATES.json")
    except FileNotFoundError as exc:
        raise Retryable("same-date Daily index has not arrived") from exc
    if index.get("kind") != DAILY:
        raise ChainError("Daily index contract differs")
    indexed = index["dates"].get(str(day))
    if not indexed or indexed.get("status") not in INDEPENDENT_CORE | {DAILY_QUALIFIED}:
        raise Retryable("same-date Daily has no QUALIFIED receipt")
    if indexed.get("kind") != DAILY or indexed.get("market_date") != str(day):
        raise ChainError("Daily index points to a different date")
    timestamp = instant(indexed["completed_at"])
    if timestamp.astimezone(SHANGHAI).date() != day or timestamp > observed:
        raise ChainError("Daily completion clock outside the current date")
    timeliness = "ON_TIME" if timestamp <= cutoff else "LATE"
    core = _child(root, Path(indexed["core"]))
    try:
        if indexed["status"] == DAILY_QUALIFIED:
            receipt = core.parent / "receipt.json"
            marker = json_object(core.parent / "READY")
            receipt_sha = marker["receipt_sha256"]
            _bound(receipt, receipt_sha)
            if json_object(receipt) != indexed:
                raise ChainError("Daily index disagrees with the committed receipt")
        else:
            # The warehouse keeps 1d/core independent of an optional 5m failure.
            # Its original core receipt and its own READY marker are still required.
            receipt = core.parent / "core-receipt.json"
            receipt_sha = file_sha(receipt)
            declared_core = json_object(receipt)
            fields = ("kind", "market_date", "core", "core_manifest_sha256", "base_manifest_sha256")
            if any(declared_core.get(k) != indexed.get(k) for k in fields):
                raise ChainError("Daily index disagrees with the independent core receipt")
            _bound(receipt, receipt_sha)
    except FileNotFoundError as exc:
        raise Retryable("same-date Daily commit is incomplete") from exc
    manifest = core / "manifest.json"
    _bound(manifest, indexed["core_manifest_sha256"])
    described = json_object(manifest)
    if (
        described.get("market_date") != str(day)
        or described.get("product_scope") != "daily-core-v1"
        or described.get("consumable_intervals") != ["1d"]
        or described.get("base", {}).get("manifest_sha256") != indexed["base_manifest_sha256"]
        or member(core, "READY").read_text().strip() != indexed["core_manifest_sha256"]
    ):
        raise ChainError("Daily core date, READY or parent does not match receipt")
    members = [
        {
            "relative": item["path"],
            "path": str(member(core, item["path"])),
            "sha256": item["sha256"],
        }
        for item in described["files"]
    ]
    if not any("dwd_security_bar" in Path(item["relative"]).parts for item in members):
        raise ChainError("Daily core lost its security-bar member")
    return {
        "receipt": str(receipt),
        "receipt_sha256": receipt_sha,
        "core_manifest_sha256": indexed["core_manifest_sha256"],
        "base_manifest_sha256": indexed["base_manifest_sha256"],
        "core_root": str(core),
        "completed_at": indexed["completed_at"],
        "timeliness": timeliness,
        "daily_status": indexed["status"],
        "members": members,
    }


def _reject_conflicting_publication(receipt: dict[str, Any]) -> None:
    for slot in ("input_block", "error"):
        error = receipt.get(slot)
        if not isinstance(error, dict):
            continue
        detail = str(error.get("detail") or "")
        if error.get("reason_code") == "PACKAGE_EXISTS_DIFFERS" or any(
            text in detail for text in ("different package", "reuse refused")
        ):
            raise ChainError("P12 same-date package conflict: " + detail)


def _parquet_payload(output: list[dict[str, Any]]) -> bytes:
    import pyarrow as pa
    import pyarrow.parquet as pq

    stream = io.BytesIO()
    pq.write_table(pa.Table.from_pylist(output), stream)
    return stream.getvalue()


def verify_p12_publication(
    root: Path,
    day: date,
    account: str,
    core_sha: str,
    receipt: dict[str, Any],
    observed_at: datetime,
) -> dict[str, Any]:
    """Check the pinned P12 package-store shape, producing receipt and registry."""
    if receipt.get("status") not in FINAL_STATES:
        raise ChainError("P12 did not publish a package")
    run_id = receipt["run_id"]
    if not isinstance(run_id, str) or Path(run_id).name != run_id:
        raise ChainError("invalid P12 run identifier")
    run_path = member(root, f"daily-runs/{run_id}.json")
    if json_object(run_path) != receipt:
        raise ChainError("P12 stdout does not bind the persisted run receipt")
    if receipt["market_date"] != str(day) or receipt["account_id"] != account:
        raise ChainError("P12 receipt is not bound to the intended date and account")
    declared = receipt["package"]
    path = member(root, f"daily-packages/{day}.json")
    _bound(path, declared["file_sha256"])
    package = json_object(path)
    decision = package["decision_set"]
    source_id = decision["source_id"]
    if (
        package["market_date"] != str(day)
        or decision["market_date"] != str(day)
        or package["package_id"] != declared["package_id"]
        or package["input_evidence"]["manifest_sha256"] != core_sha
        or instant(package["published_at"]) > observed_at
    ):
        raise ChainError("P12 package date, source or publish clock differs")
    registry = json_object(member(root, "publisher-registry.json"))
    if registry["sources"].get(source_id, {}).get(str(day)) != declared["file_sha256"]:
        raise ChainError("P12 published source registry lacks the same-date package digest")
    producing_id = package["published_by_run_id"]
    if not isinstance(producing_id, str) or Path(producing_id).name != producing_id:
        raise ChainError("P12 package lacks a valid producing run identifier")
    producing_path = member(root, f"daily-runs/{producing_id}.json")
    producing = json_object(producing_path)
    if (
        producing["status"] != "PUBLISHED"
        or producing["market_date"] != str(day)
        or producing["account_id"] != account
        or producing["package"]["file_sha256"] != declared["file_sha256"]
        or receipt["status"] == "PUBLISHED"
        and producing_id != run_id
    ):
        raise ChainError("P12 original publication is unbound")
    retractions = member(root, "daily-packages/retractions.jsonl")
    if retractions.exists() and any(
        json.loads(line).get("market_date") == str(day)
        for line in retractions.read_bytes().splitlines()
        if line
    ):
        raise ChainError("P12 package has a same-date retraction")
    evaluation = producing.get("evaluation_receipt") or {}
    evaluated = evaluation.get("evaluated_count") or 0
    exclusions = producing.get("exclusions") or []
    decisions = decision.get("decisions") or []
    entries = [row for row in decisions if row.get("entry")]
    if declared.get("entry_plan_count", 0) != len(entries):
        raise ChainError("P12 entry counter disagrees with its package")
    if entries and any(not item["entry"].get("price_bound") for item in entries):
        raise ChainError("P12 entry plan has no bound price")
    if not entries and not (
        evaluated > 0
        or exclusions
        and all(item.get("security_code") and item.get("reason_code") for item in exclusions)
    ):
        raise ChainError("P12 receipt has no evaluated scope, entry, or evidenced exclusions")
    return {
        "path": str(path),
        "sha256": declared["file_sha256"],
        "run_receipt": str(run_path),
        "run_receipt_sha256": file_sha(run_path),
        "producing_receipt": str(producing_path),
        "producing_receipt_sha256": file_sha(producing_path),
        "published_at": package["published_at"],
        "evaluated": evaluated,
        "entries": len(entries),
        "exclusions": len(exclusions),
    }


def _stage_member(path: Path, payload: bytes) -> dict[str, str]:
    _write(path, payload)
    return {"path": str(path), "sha256": file_sha(path)}


class DailyChain:
    def __init__(
        self,
        config: Path,
        day: date,
        *,
        now: Callable[[], datetime] = _now,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.config_path = config
        self.config = json_object(config)
        self.config_sha = file_sha(config)
        if self.config.get("schema") != CHAIN or self.config.get("deployment_mode") != "isolated":
            raise ChainError("only the candidate's isolated chain configuration is admitted")
        self.day, self.now, self.sleep = day, now, sleep
        self.alert_at = _time(day, self.config.get("alert_at", "22:00:00"))
        self.cutoff = _time(day, self.config.get("decision_cutoff", "22:30:00"))
        self.end = _time(day, self.config.get("operation_end", "23:30:00"))
        if not self.alert_at < self.cutoff < self.end:
            raise ChainError("daily alert, cutoff and P12 publish times are out of order")
        run_root = Path(self.config["run_root"])
        self.daily_root = Path(self.config["daily_root"])
        self.p12_root = Path(self.config["p12_root"])
        if not all(path.is_absolute() for path in (run_root, self.daily_root, self.p12_root)):
            raise ChainError("absolute isolated roots required")
        run_root, self.daily_root, self.p12_root = (
            p.resolve() for p in (run_root, self.daily_root, self.p12_root)
        )
        if any(
            output.is_relative_to(input_root) or input_root.is_relative_to(output)
            for output in (run_root, self.p12_root)
            for input_root in (
                self.daily_root,
                *(
                    Path(self.config["sources"][key]).resolve()
                    for key in ("base_root", "h1_root", "action_root")
                ),
            )
        ):
            raise ChainError("chain write roots overlap source roots")
        self.run_dir = run_root / str(day)
        self.state_path = self.run_dir / "state.json"

    def _save_state(self) -> None:
        _save(self.state_path, self.state, replace=True)

    def _alert(self, stage: str, *, failure: str | None = None) -> None:
        if "p12" in self.state["success"]:
            return
        if failure is None and (stage == "p12-precheck" or self.now() < self.alert_at):
            return
        target = self.run_dir / "cutoff-alert.json"
        observed = self.now().isoformat()
        summary = (
            json_object(target)
            if target.exists()
            else {
                "market_date": str(self.day),
                "pending_stage": stage,
                "observed_at": observed,
                "cutoff": self.cutoff.isoformat(),
                "recipient_role": "P10 data-line Owner",
            }
        )
        if failure is not None:
            summary["terminal_failure"] = {"stage": stage, "at": observed, "reason": failure}
        elif target.exists():
            return
        _save(target, summary, replace=True)
        print(json.dumps(summary, sort_keys=True), file=sys.stderr, flush=True)

    def _wait_until(self, moment: datetime, stage: str) -> None:
        while (seconds := (moment - self.now()).total_seconds()) > 0:
            self._alert(stage)
            self.sleep(min(seconds, 5))

    def _p12_process_options(self, stage: str) -> dict[str, Any]:
        if stage != "p12":
            return {}
        repo = Path(self.config["p12"]["code_root"])
        if not repo.is_absolute() or not (repo / "src/quanthus/p12_daily/daily_job.py").is_file():
            raise ChainError("P12 module is unavailable in the pinned code root")
        return {
            "cwd": repo,
            "env": {**os.environ, "PYTHONPATH": str(repo / "src"), "PYTHONDONTWRITEBYTECODE": "1"},
        }

    def _exec(self, command: list[str], stage: str, stop: datetime, label: str = "") -> bytes:
        if not command or not all(isinstance(value, str) and value for value in command):
            raise ChainError(f"{stage} command is absent")
        attempt = self.state["attempts"][stage]
        stdout = self.run_dir / f"{stage}-{attempt}{label}.stdout"
        stderr = self.run_dir / f"{stage}-{attempt}{label}.stderr"
        with (
            stdout.open("xb") as out,
            stderr.open("xb") as err,
            subprocess.Popen(
                command,
                stdout=out,
                stderr=err,
                start_new_session=True,
                **self._p12_process_options(stage),
            ) as process,
        ):
            while process.poll() is None:
                self._alert(stage)
                remaining = (stop - self.now()).total_seconds()
                if remaining <= 0:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGTERM)
                        try:
                            process.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            os.killpg(process.pid, signal.SIGKILL)
                    raise ChainError(f"{stage} crossed its deadline")
                self.sleep(min(2, remaining))
            if process.returncode != 0:
                if stage == "p12":
                    with contextlib.suppress(json.JSONDecodeError, UnicodeDecodeError):
                        error_receipt = json.loads(stdout.read_bytes())
                        if isinstance(error_receipt, dict):
                            _reject_conflicting_publication(error_receipt)
                raise Retryable(f"{stage} process exited {process.returncode}")
        return stdout.read_bytes()

    def _stage(
        self, name: str, stop: datetime, operation: Callable[[int], dict[str, Any]]
    ) -> dict[str, Any]:
        if name in self.state["success"]:
            saved = self.state["success"][name]
            if name in {"d2", "d4", "p12"}:
                _bound(Path(saved["path"]), saved["sha256"])
            if name == "p12":
                proof = json_object(Path(saved["path"]))["publication"]
                receipt = json_object(Path(proof["run_receipt"]))
                checked = verify_p12_publication(
                    self.p12_root,
                    self.day,
                    self.config["p12"]["account_id"],
                    self.state["success"]["daily"]["core_manifest_sha256"],
                    receipt,
                    self.now(),
                )
                if checked != proof:
                    raise ChainError("persisted P12 proof differs from the published files")
            return saved
        while self.state["attempts"].get(name, 0) < ATTEMPT_CAP and self.now() < stop:
            self._alert(name)
            count = self.state["attempts"].get(name, 0) + 1
            self.state["attempts"][name] = count
            self._save_state()  # A restarted service cannot reset its retry allowance.
            try:
                result = operation(count)
            except Retryable as exc:
                self.state["last_error"] = str(exc)
                self._save_state()
                remaining = (stop - self.now()).total_seconds()
                if count < ATTEMPT_CAP and remaining > 60:
                    self._wait_until(self.now() + timedelta(seconds=60), name)
                    continue
                break
            if self.now() >= stop:
                raise ChainError(f"{name} finished outside its deadline")
            self.state["success"][name] = result
            self._save_state()
            return result
        raise ChainError(f"{name} unavailable within its retry allowance")

    def _closed(self) -> dict[str, Any]:
        try:
            index = json_object(self.daily_root / "DATES.json")
        except FileNotFoundError as exc:
            raise Retryable("same-date closed-day delivery has not arrived") from exc
        entry = index.get("dates", {}).get(str(self.day), {})
        if (
            index.get("kind") != DAILY
            or entry.get("kind") != DAILY
            or entry.get("market_date") != str(self.day)
            or entry.get("status") != DAILY_CLOSED
            or entry.get("price_provider_requests") != 0
        ):
            raise Retryable("same-date closed-day delivery has not arrived")
        source = Path(entry["event_source"])
        approved = Path(self.config["producer"]["closed_event_root"])
        release = _child(approved, source / "release.json")
        _bound(release, entry["event_manifest_sha256"])
        return {
            "market_date": str(self.day),
            "status": DAILY_CLOSED,
            "event_manifest": str(release),
            "event_manifest_sha256": entry["event_manifest_sha256"],
        }

    def _daily(self, attempt: int, *, closed: bool = False) -> dict[str, Any]:
        def ready() -> dict[str, Any]:
            if closed:
                return self._closed()
            return qualified_daily(self.daily_root, self.day, self.cutoff, self.now())

        with contextlib.suppress(Retryable):
            return ready()
        # Reuse the audited daily/recovery launcher with an explicit date
        # and its existing date writer lock. No timing wrapper calls P12.
        argv = self.config["producer"]
        action = "daily" if attempt == 1 else "recovery"
        command = [
            argv["launcher"],
            action,
            "--deployment",
            argv["deployment"],
            "--day",
            str(self.day),
        ]
        # The launcher might have committed output before failing its final step.
        with contextlib.suppress(Retryable):
            self._exec(command, "daily", self.end)
        return ready()

    def _p12(
        self, qualified: dict[str, Any], d2: dict[str, Any], d4: dict[str, Any]
    ) -> dict[str, Any]:
        contract = self.config["p12"]
        if contract["account_mode"] != "simulation":
            raise ChainError("P12 account must be the designated simulation account")
        registration_root = Path(contract["coverage_registration_root"])
        reg = member(registration_root, f"{self.day}/coverage-registration.json")
        pub = member(registration_root, f"{self.day}/coverage-publication-receipt.json")
        template = Path(contract["formal_runner_config"])
        _bound(template, contract["formal_runner_config_sha256"])
        try:
            coverage = json_object(reg)
            publication = json_object(pub)
        except FileNotFoundError as exc:
            raise Retryable(
                "same-date signed D2 registration and publication receipt are unavailable"
            ) from exc
        batch_id = coverage["batch"]["batch_id"]
        current = publication["authoritative_version"]
        entries = [
            entry["version"]
            for entry in coverage["entries"]
            if (entry.get("version") or {}).get("signed_version") == current
        ]
        if len(entries) != 1:
            raise ChainError("D2 publication does not select a unique signed version")
        batch = coverage["batch"]
        if (
            batch["market_date"] != str(self.day)
            or instant(batch["decision_cutoff"]) != self.cutoff
            or batch["h1"]["core_manifest_sha256"] != qualified["core_manifest_sha256"]
        ):
            raise ChainError("registered D2 has a different date, cutoff or Core")
        root = Path(batch["member_root"]["root"])
        if not root.is_relative_to(registration_root):
            raise ChainError("signed D2 batch is outside the configured registration root")
        original_path = member(root, entries[0]["original_location"])
        _bound(original_path, entries[0]["original_sha256"])
        original = json_object(original_path)
        if original["signed_original"]["original_sha256"] != d2["sha256"]:
            raise ChainError("same-date signed D2 does not bind the chain's coverage bytes")
        config = json_object(template)
        config["coverage_input"] = {
            "registration": {
                "index_path": str(reg),
                "batch_id": batch_id,
                "publication_receipt_path": str(pub),
            }
        }
        config["harness_output_dir"] = str(self.run_dir / "p12-harness")
        config["repo_root"] = contract["code_root"]
        effective = self.run_dir / "p12-runner.json"
        _save(effective, config)
        command = [
            contract["python"],
            "-m",
            "quanthus.p12_daily.daily_job",
            "--market-date",
            str(self.day),
            "--state-dir",
            str(self.p12_root),
            "--job-root",
            str(self.daily_root),
            "--calendar-root",
            self.config["forward_calendar_root"],
            "--account",
            contract["account_id"],
            "--account-mode",
            "simulation",
            "--runner",
            "p11-formal-history",
            "--formal-runner-config",
            str(effective),
            "--raw-history-root",
            self.config["sources"]["h1_root"],
            "--raw-history-base-root",
            self.config["sources"]["base_root"],
            "--sidecar-root",
            contract["sidecar_root"],
            "--evidence-dir",
            str(self.run_dir / "p12-evidence"),
            "--decision-cutoff",
            self.cutoff.isoformat(),
        ]

        def read_reply(label: str = "") -> dict[str, Any]:
            try:
                result = json.loads(self._exec(command, "p12", self.end, label))
            except json.JSONDecodeError as exc:
                raise Retryable("P12 returned no readable publish receipt") from exc
            if not isinstance(result, dict):
                raise ChainError("P12 response is not a run receipt")
            return result

        receipt = read_reply()
        if receipt.get("status") == "PRECHECK" and self.now() < self.cutoff:
            self._wait_until(self.cutoff, "p12-precheck")
            receipt = read_reply("-cutoff")
        status = receipt.get("status")
        if status not in FINAL_STATES:
            block = receipt.get("input_block") or {}
            detail = str(block.get("detail") or "")
            _reject_conflicting_publication(receipt)
            raise Retryable(f"P12 returned {status}: {detail}")
        observed = self.now()
        accepted = verify_p12_publication(
            self.p12_root,
            self.day,
            contract["account_id"],
            qualified["core_manifest_sha256"],
            receipt,
            observed,
        )
        producing = json_object(Path(accepted["producing_receipt"]))
        formal_coverage = (
            producing.get("source_closure", {})
            .get("consumption_evidence", {})
            .get("formal_action_coverage", {})
        )
        if (
            formal_coverage.get("original_sha256") != d2["sha256"]
            or formal_coverage.get("batch_id") != batch_id
            or formal_coverage.get("registration", {}).get("original_sha256")
            != entries[0]["original_sha256"]
        ):
            raise ChainError("P12 publication did not consume this exact signed D2 registration")
        result = {
            "status": status,
            "verified_at": observed.isoformat(),
            "cutoff": self.cutoff.isoformat(),
            "timeliness": "ON_TIME" if observed <= self.cutoff else "LATE",
            "d2_sha256": d2["sha256"],
            "d4_sha256": d4["sha256"],
            "publication": accepted,
        }
        return _stage_member(self.run_dir / "P12-VERIFIED.json", canonical(result) + b"\n")

    def run(self, phase: str = "all") -> dict[str, Any]:
        now = self.now()
        if now.astimezone(SHANGHAI).date() != self.day or now >= self.end:
            raise ChainError("outside the current date and its operating window")
        sessions = calendar_sessions(
            Path(self.config["forward_calendar_root"]), self.day, min(now, self.cutoff)
        )
        if sessions is None and phase != "acquire":
            return {"market_date": str(self.day), "status": "NON_TRADING_DAY"}
        self.run_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (self.run_dir / "chain.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return {"market_date": str(self.day), "status": "DATE_WRITER_ALREADY_ACTIVE"}
            base = {"schema": CHAIN, "market_date": str(self.day), "config_sha256": self.config_sha}
            self.state = (
                json_object(self.state_path)
                if self.state_path.exists()
                else {
                    **base,
                    "attempts": {},
                    "success": {},
                }
            )
            if any(self.state.get(k) != value for k, value in base.items()):
                raise ChainError("same-date chain already uses another immutable configuration")
            try:
                if sessions is None:
                    self.state["active_stage"] = "daily"
                    closed = self._stage(
                        "daily", self.end, lambda attempt: self._daily(attempt, closed=True)
                    )
                    if closed != self._closed():
                        raise ChainError("closed-day source changed after admission")
                    return {
                        "market_date": str(self.day),
                        "status": "NON_TRADING_DAY",
                        "closed_delivery": closed,
                    }
                return self._run_stages(sessions, phase)
            except (KeyError, TypeError, ValueError, OSError) as exc:
                self._alert(self.state.get("active_stage", "daily"), failure=str(exc))
                raise
            finally:
                if sessions is not None:
                    self._alert(self.state.get("active_stage", "daily"))

    def _run_stages(self, sessions: list[date], phase: str) -> dict[str, Any]:
        self.state["active_stage"] = "daily"
        if phase == "derive" and "daily" not in self.state["success"]:
            raise ChainError("acquisition has not completed")
        qualified = self._stage("daily", self.end, self._daily)
        current = qualified_daily(self.daily_root, self.day, self.cutoff, self.now())
        if current != qualified:
            raise ChainError("committed Daily changed since chain admission")
        if phase == "acquire":
            return {"market_date": str(self.day), "status": "DAILY_READY"}

        if sessions.index(self.day) < 60:
            past = history_open_days(self.config["sources"], qualified, self.day, self.cutoff)
            sequenced = sorted(set(past + sessions))
            if sequenced.index(self.day) < 60:
                raise ChainError("61 governed historical sessions are unavailable")
            sessions = sequenced

        loaded = None

        def derive(_: int, stage: str) -> dict[str, Any]:
            nonlocal loaded
            if loaded is None:
                try:
                    loaded = bind_sources(
                        self.config["sources"], qualified, sessions, self.day, self.cutoff
                    )
                except FileNotFoundError as exc:
                    raise Retryable(
                        "required H1 or action source member unavailable: " + str(exc)
                    ) from exc
            digest, data, bars, archive_coverage = loaded
            if stage == "d2":
                output = build_coverage(data, self.day, sessions, self.cutoff, archive_coverage)
                member_info = _stage_member(
                    self.run_dir / "D2-COVERAGE.json.gz", gzip.compress(canonical(output), mtime=0)
                )
            else:
                output = build_limits(data, bars, self.day, sessions, self.cutoff)
                member_info = _stage_member(
                    self.run_dir / "D4-LIMITS.parquet", _parquet_payload(output)
                )
            return {
                **member_info,
                "market_date": str(self.day),
                "source_selection_sha256": digest,
                "core_manifest_sha256": qualified["core_manifest_sha256"],
                "count": len(output),
            }

        self.state["active_stage"] = "d2"
        d2 = self._stage("d2", self.end, lambda count: derive(count, "d2"))
        self.state["active_stage"] = "d4"
        d4 = self._stage("d4", self.end, lambda count: derive(count, "d4"))
        if d4["source_selection_sha256"] != d2["source_selection_sha256"]:
            raise ChainError("D2 and D4 selected different Base/H1 inputs")
        self.state["active_stage"] = "p12"
        self._stage("p12", self.end, lambda _: self._p12(qualified, d2, d4))
        return {"market_date": str(self.day), "status": "COMPLETE", "state": str(self.state_path)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--phase", choices=("acquire", "derive", "all"), default="all")
    args = parser.parse_args()
    day = datetime.now(SHANGHAI).date()
    try:
        result = DailyChain(args.config, day).run(args.phase)
    except (KeyError, TypeError, ValueError, OSError) as exc:
        print(
            json.dumps({"status": "HELD", "market_date": str(day), "reason": str(exc)}),
            file=sys.stderr,
        )
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
