"""Run the pinned CN01 astock Daily collector and publish a verified package."""

from __future__ import annotations

import argparse
import errno
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import sleep
from zoneinfo import ZoneInfo

from quanthus import tdx_presence

def _validated_node_id() -> str:
    """Canonical node id, validated before any path is derived from it."""

    value = os.environ.get("QUANTHUS_NODE", "cn01")
    if not re.fullmatch(r"[a-z0-9-]{1,32}", value):
        raise ValueError("QUANTHUS_NODE_INVALID")
    return value


CALENDAR = Path("/srv/quanthus/data/source/calendar/ref_trading_calendar.parquet")
DAILY = Path("/srv/quanthus/data/daily")
WORK = Path("/srv/quanthus/work")
LOCK = Path("/srv/quanthus/run/astock-daily/collect.lock")
TDX_LOCK = Path("/srv/quanthus/run/astock-daily/tdx.lock")
RECEIPTS = Path("/srv/quanthus/receipts") / f"{_validated_node_id()}-daily-collection"
TDX_PRESENCE_ROOT = RECEIPTS / "tdx-presence"
_SHANGHAI = ZoneInfo("Asia/Shanghai")
_MAX_ROUNDS = 11  # initial pass plus ten retries across the whole day
_TDX_MAX_ROUNDS = 21  # TDX-positive 1d failures can use the full 17:30-21:00 window


def _int_env(name: str, default: int, minimum: int, maximum: int) -> int:
    value = os.environ.get(name)
    if value is None:
        return default
    try:
        parsed = int(value)
    except ValueError:
        raise ValueError(f"{name}_INVALID") from None
    if not minimum <= parsed <= maximum:
        raise ValueError(f"{name}_OUT_OF_RANGE")
    return parsed


def retry_wait() -> timedelta:
    return timedelta(seconds=_int_env("ASTOCK_RETRY_WAIT_SECONDS", 600, 1, 7200))


def batch_size() -> int:
    return _int_env("ASTOCK_BATCH_SIZE", 128, 1, 128)


def batch_width(request_count: int, size: int) -> int:
    """Zero-padding width for batch directory names, stable within one run."""

    batches = max(1, (request_count + size - 1) // size)
    return max(3, len(str(batches - 1)))


def batch_memory() -> str:
    megabytes = _int_env("ASTOCK_BATCH_MEMORY_MB", 512, 128, 2048)
    return f"{megabytes}m"


def batch_cpus() -> str:
    millis = _int_env("ASTOCK_BATCH_CPU_MILLIS", 1000, 100, 4000)
    return f"{millis / 1000:g}"


def batch_timeouts() -> tuple[float, float]:
    """Outer docker CLI timeout and the inner fetch-batch timeout share one budget."""

    seconds = float(_int_env("ASTOCK_BATCH_TIMEOUT_SECONDS", 180, 30, 900))
    return seconds + 5.0, seconds * 1.0


def tdx_timeout() -> float:
    return float(_int_env("ASTOCK_TDX_TIMEOUT_SECONDS", 180, 30, 900))


def batch_pace() -> float:
    """Minimum wall-clock seconds per batch slot within a round."""

    return float(_int_env("ASTOCK_BATCH_PACE_SECONDS", 0, 0, 3600))


def _time_env(name: str, default: str) -> time:
    value = os.environ.get(name, default)
    match = re.fullmatch(r"([0-9]{2}):([0-9]{2})", value)
    if not match:
        raise ValueError(f"{name}_INVALID")
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        raise ValueError(f"{name}_INVALID")
    return time(hour, minute)


def collection_window() -> tuple[time, time]:
    """Scheduled collection start and cutoff in Asia/Shanghai wall-clock time."""

    # The default follows the measured BaoStock daily publication window:
    # 2026-12-09 1d rows first appeared at 17:26 Asia/Shanghai, so 17:35
    # leaves a small margin instead of burning the first round on EMPTY.
    start = _time_env("ASTOCK_COLLECTION_START", "17:35")
    cutoff = _time_env("ASTOCK_COLLECTION_CUTOFF", "21:00")
    if start >= cutoff:
        raise ValueError("ASTOCK_COLLECTION_WINDOW_INVALID")
    return start, cutoff


def node_id() -> str:
    """Canonical node id for receipt paths and event identities."""

    return _validated_node_id()


_CN01_ROSTER_SIZE = 5225


class BatchCleanupError(RuntimeError):
    pass


def is_market_open(calendar: Path, market_date: str) -> bool:
    try:
        import pyarrow.parquet as pq

        rows = pq.read_table(calendar, columns=["exchange", "trade_date", "is_open"]).to_pylist()
    except (ImportError, OSError, ValueError) as exc:
        raise ValueError(f"TRADING_CALENDAR_UNAVAILABLE {calendar}: {exc}") from exc
    flags = {}
    for row in rows:
        exchange = row["exchange"]
        if exchange not in ("SSE", "SZSE") or str(row["trade_date"]) != market_date:
            continue
        flag = row["is_open"]
        if exchange in flags or not isinstance(flag, int) or flag not in (0, 1):
            raise ValueError(f"TRADING_CALENDAR_INVALID {market_date}: {exchange}")
        flags[exchange] = flag
    # CN01's shared A-share calendar also exists in its SSE-only representation.
    if "SSE" not in flags:
        raise ValueError(f"TRADING_CALENDAR_DATE_MISSING {market_date}")
    if flags.get("SZSE", flags["SSE"]) != flags["SSE"]:
        raise ValueError(f"TRADING_CALENDAR_DISAGREES {market_date}")
    return bool(flags["SSE"])


def sha(path: Path) -> str:
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def write_json(path: Path, value: dict | list) -> None:
    with path.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(value, sort_keys=True) + "\n")


def atomic_json(path: Path, value: dict) -> None:
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        name = Path(tmp.name)
        try:
            json.dump(value, tmp, sort_keys=True)
            tmp.write("\n")
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(name, path)
        finally:
            name.unlink(missing_ok=True)


def now() -> datetime:
    return datetime.now(_SHANGHAI)


def wait_until(target: datetime) -> None:
    while (remaining := (target - now()).total_seconds()) > 0:
        sleep(min(remaining, 60))


def read_codes(roster: Path, expected_sha: str) -> tuple[str, ...]:
    content = roster.read_bytes()
    if hashlib.sha256(content).hexdigest() != expected_sha:
        raise ValueError("ROSTER_SHA_MISMATCH")
    document = json.loads(content)
    securities = document["securities"]
    if not isinstance(securities, (list, dict)):
        raise ValueError("INVALID_ROSTER")
    codes = []
    for security in securities:
        value = security.strip().lower()
        if re.fullmatch(r"[0-9]{6}", value):
            venue = "sh" if value.startswith("6") else "sz"
        else:
            a, dot, b = value.partition(".")
            venue, value = (a, b) if a in ("sh", "sz") else (b, a)
            if not dot or venue not in ("sh", "sz") or not re.fullmatch(r"[0-9]{6}", value):
                raise ValueError("INVALID_SECURITY")
        codes.append(f"{venue}.{value}")
    if len(set(codes)) != len(codes) or len(codes) != _CN01_ROSTER_SIZE:
        raise ValueError("ROSTER_COUNT_OR_DUPLICATE")
    return tuple(sorted(codes))


def _receipt_identity_sha256(proof: dict) -> str:
    # astock binds a receipt to the sha256 of its canonical request document
    # serialized with sorted keys, compact separators and ASCII escaping.
    data = json.dumps(proof, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    return hashlib.sha256(data).hexdigest()


def _bind_receipt(path: Path, row: dict, receipt: Path, root: Path) -> None:
    """Bind one cited receipt to this batch's evidence namespace and request."""

    batch = path.parent.name
    if not re.fullmatch(r"batch-[0-9]{3,}", batch):
        raise ValueError("BATCH_RECEIPT_MISMATCH")
    try:
        rel = receipt.relative_to(root.resolve())
    except ValueError:
        raise ValueError("BATCH_RECEIPT_MISMATCH") from None
    parts = rel.parts
    in_batch = len(parts) >= 3 and parts[0] == batch and parts[1] == "evidence"
    in_attempt = (
        len(parts) >= 5 and parts[0] == "attempts" and re.fullmatch(r"round-[0-9]+", parts[1])
        and parts[2] == batch and parts[3] == "evidence"
    )
    if not in_batch and not in_attempt:
        raise ValueError("BATCH_RECEIPT_MISMATCH")
    if not receipt.is_file() or receipt.stat().st_size > 64 * 1024:
        raise ValueError("BATCH_RECEIPT_MISMATCH")
    try:
        proof = json.loads(receipt.read_bytes())
    except (OSError, ValueError, UnicodeDecodeError):
        raise ValueError("BATCH_RECEIPT_MISMATCH") from None
    want = row["request"]
    proof_request = proof.get("request") if isinstance(proof, dict) else None
    if (
        proof.get("schema") != "baostock-receipt.v2"
        or not isinstance(proof_request, dict)
        or proof_request.get("provider") != "baostock"
        or (proof_request.get("code"), proof_request.get("date"), proof_request.get("frequency"))
        != (want["code"], want["date"], want["frequency"])
        or proof.get("status") != row["status"]
        or proof.get("request_identity_sha256") != _receipt_identity_sha256(proof_request)
    ):
        raise ValueError("BATCH_RECEIPT_MISMATCH")


def verify_batch(path: Path, requested: list[dict], root: Path, *, allow_failed: bool = False) -> Counter:
    reply = json.loads(path.read_bytes())
    rows = reply.get("results")
    if reply.get("schema") != "baostock-batch-output.v1" or not isinstance(rows, list):
        raise ValueError("BATCH_OUTPUT_INVALID")
    expected = {(r["code"], r["date"], r["frequency"]) for r in requested}
    counts: Counter = Counter()
    for row in rows:
        request = row["request"]
        key = request["code"], request["date"], request["frequency"]
        if key not in expected:
            raise ValueError("BATCH_IDENTITY_MISMATCH")
        expected.remove(key)
        status = row["status"]
        records = row["records"]
        allowed = ("SUCCESS", "EMPTY", "FAILED") if allow_failed else ("SUCCESS", "EMPTY")
        if (status not in allowed or not isinstance(records, list)
                or bool(records) != (status == "SUCCESS")):
            raise ValueError("BATCH_HAS_FAILED_OR_INVALID_ROWS")
        if status == "FAILED" and not allow_failed:
            raise ValueError("BATCH_HAS_FAILED_OR_INVALID_ROWS")
        receiptless = row.get("receipt") is None
        if receiptless:
            # Batch-level failures (timeout, worker or evidence errors) are
            # serialized upstream with no per-request receipt. That shape is
            # only legitimate for FAILED rows with no records and no hash.
            if status != "FAILED" or records or row.get("receipt_sha256") is not None:
                raise ValueError("BATCH_RECEIPT_MISMATCH")
        else:
            rel = Path(row["receipt"]).relative_to("/job")
            receipt = (root / rel).resolve()
            if (not receipt.is_relative_to(root.resolve())
                    or sha(receipt) != row["receipt_sha256"]):
                raise ValueError("BATCH_RECEIPT_MISMATCH")
            _bind_receipt(path, row, receipt, root)
        counts[status] += 1
    if expected:
        raise ValueError("BATCH_MISSING_RESULTS")
    return counts


def docker_command(*arguments: str) -> list[str]:
    """Resolve the container CLI invocation for this deployment shape.

    The host runner uses sudo because agentdock is not in the docker group.
    The compose orchestrator runs with the docker socket mounted and group
    access instead, so it sets ASTOCK_DOCKER=docker.
    """

    return os.environ.get("ASTOCK_DOCKER", "sudo -n docker").split() + list(arguments)


def stop_batch(name: str) -> None:
    try:
        stop = subprocess.run(
            docker_command("rm", "-f", name),
            capture_output=True, check=False, timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BatchCleanupError(f"BATCH_CONTAINER_STOP_FAILED: {name}") from exc
    if stop.returncode and b"No such container" not in (stop.stderr or b""):
        raise BatchCleanupError(f"BATCH_CONTAINER_STOP_FAILED: {name}")


def _tdx_paths(market_date: str) -> tuple[Path, Path, Path]:
    directory = TDX_PRESENCE_ROOT / market_date.replace("-", "")
    return directory, directory / "evidence.json", directory / "tdx-package.zip"


def load_tdx_presence(market_date: str, codes: tuple[str, ...]) -> tdx_presence.TdxEvidence | None:
    directory, evidence, package = _tdx_paths(market_date)
    del directory
    return tdx_presence.load(evidence, package, market_date, codes)


def download_tdx_presence(
    root: Path, image: str, market_date: str, codes: tuple[str, ...],
) -> tdx_presence.TdxEvidence:
    directory = root
    directory.mkdir(parents=True, exist_ok=True)
    codes_path = directory / "codes.json"
    evidence_path = directory / "evidence.json"
    package_path = directory / "tdx-package.zip"
    if codes_path.exists():
        codes_path.unlink()
    write_json(codes_path, list(codes))
    name = f"{directory.name}-tdx"
    try:
        run = subprocess.run([
            *docker_command("run", "--rm", "--name", name),
            "--pull=never", "--network=host", "--user", f"{os.geteuid()}:{os.getegid()}",
            "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--pids-limit=64", "--memory", batch_memory(), "--cpus", batch_cpus(),
            "--mount", f"type=bind,src={directory},dst=/job",
            image, "-m", "astock.tdx", "presence", "--market-date", market_date,
            "--codes-json", "/job/codes.json", "--package", "/job/tdx-package.zip",
            "--evidence", "/job/evidence.json",
        ], capture_output=True, text=True, check=False, timeout=tdx_timeout())
    except subprocess.TimeoutExpired as exc:
        stop_batch(name)
        raise ValueError("TDX_DOWNLOAD_TIMEOUT") from exc
    (directory / "stdout.json").write_text(run.stdout or "", encoding="utf-8")
    (directory / "stderr.log").write_text(run.stderr or "", encoding="utf-8")
    if run.returncode:
        raise ValueError(f"TDX_DOWNLOAD_FAILED:{run.returncode}")
    evidence = tdx_presence.load(evidence_path, package_path, market_date, codes)
    if evidence is None:
        raise ValueError("TDX_EVIDENCE_INVALID")
    return evidence


def _request_key(request: dict) -> tuple[str, str, str]:
    return request["code"], request["date"], request["frequency"]


def _rows_from_verified(path: Path, requested: list[dict], root: Path) -> dict[tuple[str, str, str], dict]:
    verify_batch(path, requested, root, allow_failed=True)
    payload = json.loads(path.read_bytes())
    return {_request_key(row["request"]): row for row in payload["results"]}


def _write_canonical_batch(
    root: Path, batch_number: int, requested: list[dict], rows: dict[tuple[str, str, str], dict],
    width: int = 3,
) -> None:
    ordered = [rows[_request_key(request)] for request in requested if _request_key(request) in rows]
    directory = root / f"batch-{batch_number:0{width}d}"
    directory.mkdir(parents=True, exist_ok=True)
    atomic_json(directory / "stdout.json", {
        "schema": "baostock-batch-output.v1", "results": ordered,
    })


def collect_pending(
    root: Path, image: str, market_date: str, codes: tuple[str, ...],
    evidence: tdx_presence.TdxEvidence | None,
    *, cutoff: datetime | None = None, round_number: int = 1,
) -> Counter:
    """Collect unresolved rows only, retaining successful rows across rounds."""

    requests = [
        {"code": code, "date": market_date, "frequency": frequency}
        for code in codes for frequency in ("1d", "5m")
    ]
    all_counts: Counter = Counter()
    attempts_root = root / "attempts" / f"round-{round_number:02d}"
    attempts_root.mkdir(parents=True, exist_ok=True)
    pending_count = 0
    size = batch_size()
    width = batch_width(len(requests), size)
    outer_timeout, inner_timeout = batch_timeouts()
    pace = batch_pace()
    # Pacing constrains only real container dispatches: a slot starts when the
    # previous dispatch slot started plus pace, so a fast batch absorbs into
    # its slot and a slow batch overflows naturally. Slots without a request
    # never advance the clock and cost nothing.
    slot_start = now()
    for offset in range(0, len(requests), size):
        full_batch = requests[offset:offset + size]
        batch_number = offset // size
        canonical = root / f"batch-{batch_number:0{width}d}" / "stdout.json"
        rows: dict[tuple[str, str, str], dict] = {}
        if canonical.is_file():
            rows = _rows_from_verified(canonical, full_batch, root)
        pending = [
            request for request in full_batch
            if tdx_presence.should_retry(
                request["code"], request["frequency"],
                rows[_request_key(request)]["status"] if _request_key(request) in rows else None,
                evidence, round_number=round_number, normal_rounds=_MAX_ROUNDS,
            )
        ]
        if pending:
            if cutoff is not None and (cutoff - now()).total_seconds() < 1:
                break
            if pace > 0:
                # Sleep in bounded chunks so a long pace still responds to the
                # cutoff within a minute instead of overrunning the window.
                while _in_window(cutoff):
                    remaining_window = (
                        float("inf") if cutoff is None else (cutoff - now()).total_seconds()
                    )
                    delay = min((slot_start - now()).total_seconds(), 60.0, remaining_window)
                    if delay <= 0:
                        break
                    sleep(delay)
                if not _in_window(cutoff):
                    break
            attempt = attempts_root / f"batch-{batch_number:0{width}d}"
            (attempt / "evidence").mkdir(parents=True, exist_ok=True)
            write_json(attempt / "requests.json", pending)
            pending_output = attempt / "stdout.json"
            name = f"{root.name}-tdx-r{round_number}-b{batch_number}"
            remaining = outer_timeout if cutoff is None else min(outer_timeout, (cutoff - now()).total_seconds())
            if remaining < 1:
                break
            try:
                with pending_output.open("xb") as out, (attempt / "stderr.log").open("xb") as err:
                    run = subprocess.run([
                        *docker_command("run", "--rm", "--name", name),
                        "--pull=never", "--network=host",
                        "--user", f"{os.geteuid()}:{os.getegid()}", "--read-only",
                        "--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit=64",
                        "--memory", batch_memory(), "--cpus", batch_cpus(),
                        "--mount", f"type=bind,src={root},dst=/job",
                        image, "-m", "astock.baostock_lane", "fetch-batch",
                        "--requests-json", f"/job/{attempt.relative_to(root) / 'requests.json'}",
                        "--evidence-dir", f"/job/{attempt.relative_to(root) / 'evidence'}",
                        "--timeout", str(int(min(inner_timeout, max(1.0, remaining - 5)))),
                    ], stdout=out, stderr=err, check=False, timeout=remaining)
                if run.returncode and not pending_output.stat().st_size:
                    raise ValueError(f"BATCH_FAILED: {attempt.name}")
                returned = _rows_from_verified(pending_output, pending, root)
                rows.update(returned)
            except subprocess.TimeoutExpired:
                stop_batch(name)
                print(f"BATCH_TIMEOUT: {attempt.name}", file=sys.stderr)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                print(f"BATCH_NOT_ACCEPTED: {attempt.name}: {exc}", file=sys.stderr)
            slot_start += timedelta(seconds=pace)
        if rows:
            _write_canonical_batch(root, batch_number, full_batch, rows, width)
        all_counts.update(row["status"] for row in rows.values())
        for row in rows.values():
            if row["status"] != "EMPTY":
                continue
            # An EMPTY row is final only when TDX explains it: the security
            # was absent from the market that day or suspended with zero
            # turnover. Suspended securities still produce a 1d tradestatus=0
            # row, so a legitimate EMPTY only exists for securities missing
            # from the market entirely. Every unexplained EMPTY - priced,
            # unclassified, or collected without any evidence - means the
            # vendor has not posted yet; it blocks completion permanently
            # rather than letting a partial release masquerade as complete.
            # A TDX outage therefore degrades to retries and a loud cutoff
            # failure instead of silently publishing empty data.
            explained = (
                evidence is not None
                and evidence.entries.get(row["request"]["code"]) in ("ABSENT", "PRESENT_ZERO")
            )
            if not explained:
                all_counts["_BLOCKED_EMPTY"] += 1
        pending_count += sum(
            1 for request in full_batch
            if tdx_presence.should_retry(
                request["code"], request["frequency"],
                rows[_request_key(request)]["status"] if _request_key(request) in rows else None,
                evidence, round_number=round_number, normal_rounds=_MAX_ROUNDS,
            )
        )
    all_counts["_PENDING"] = pending_count
    return all_counts


def publish(work: Path, daily: Path, summary: dict, *, cutoff: datetime | None = None) -> Path:
    if (summary["total_requests"] <= 0
            or summary["success"] + summary["empty"] != summary["total_requests"]):
        raise ValueError("DAILY_NOT_COMPLETE")
    package = work / "package"
    if package.exists():
        shutil.rmtree(package)  # Rebuild only an interrupted, unpublished envelope.
    package.mkdir()
    summary_path = package / "collection-summary.json"
    write_json(summary_path, summary)
    members = {
        path.relative_to(work).as_posix(): {"sha256": sha(path), "bytes": path.stat().st_size}
        for path in sorted(work.glob("batch-*/stdout.json"))
    }
    if not members:
        raise ValueError("NO_BATCH_MEMBERS")
    manifest = package / "manifest.json"
    write_json(manifest, {
        "schema": "astock-daily-package-v1",
        "market_date": summary["market_date"], "scope": "full", "run_id": work.name,
        "image": summary["image"], "source_revision": summary["source_revision"],
        "inputs": {
            "roster_sha256": summary["roster_sha256"],
            "node": node_id(),
            "batch_size": batch_size(),
            "batch_timeout_seconds": _int_env("ASTOCK_BATCH_TIMEOUT_SECONDS", 180, 30, 900),
        },
        "collection_summary": summary_path.name, "collection_summary_sha256": sha(summary_path),
        "members": members,
    })
    digest = sha(manifest)
    (work / "README.md").write_text(f"{node_id()} Astock Daily. See package/manifest.json.\n")
    (work / "chang.log").write_text(f"{summary['finished_at']} sealed {digest}\n")
    checksums = {
        "package/manifest.json": digest, "package/collection-summary.json": sha(summary_path),
    }
    checksums.update({key: meta["sha256"] for key, meta in members.items()})
    with (work / "SHA256SUMS").open("w", encoding="ascii") as checks:
        for name, expected in checksums.items():
            if sha(work / name) != expected:
                raise ValueError("RELEASE_MEMBER_CHANGED")
            checks.write(f"{expected}  {name}\n")

    current = daily / "current" / "CURRENT.json"
    old = json.loads(current.read_bytes()) if current.exists() else None
    if old is not None and old.get("schema") != "quanthus.astock-daily-current.v1":
        raise ValueError("CURRENT_NOT_OWNED_BY_ASTOCK")
    release = daily / "releases" / work.name
    if release.exists():
        # A verified copy fallback can be interrupted mid-copy, leaving a
        # partial release behind. The sealed workdir is the authority: an
        # incomplete or mismatched copy is diagnostic data, not a release,
        # so it is rebuilt instead of blocking publication forever. A
        # complete release can never reach this point because the workdir
        # that produced it was already removed.
        partial = release.with_name(release.name + ".partial")
        shutil.rmtree(partial, ignore_errors=True)
        release.rename(partial)
        print(f"RELEASE_PARTIAL_RENAMED: {partial}", file=sys.stderr)
    ready = package / "READY"
    ready.write_text(digest + "\n", encoding="ascii")
    if cutoff is not None and now() >= cutoff:
        ready.unlink()
        raise ValueError("DAILY_CUTOFF_REACHED")
    # work and releases usually share the data device, but compose mounts them
    # as separate bind volumes, which makes rename fail with EXDEV inside the
    # container. Fall back to a verified copy only in that case: every member
    # must match its sealed checksum before the original work is removed, so
    # an interrupted copy leaves the complete sealed workdir untouched.
    try:
        work.rename(release)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        shutil.copytree(work, release)
        root = release.resolve()
        for line in (release / "SHA256SUMS").read_text(encoding="ascii").splitlines():
            expected, name = line.split(None, 1)
            member = (release / name.strip()).resolve()
            if not member.is_relative_to(root) or sha(member) != expected:
                shutil.rmtree(release)
                raise ValueError("RELEASE_COPY_MEMBER_MISMATCH") from None
        shutil.rmtree(work)

    if old is None or old["market_date"] <= summary["market_date"]:
        pointer = {
            "schema": "quanthus.astock-daily-current.v1",
            "market_date": summary["market_date"], "release": f"releases/{release.name}",
            "manifest_sha256": digest,
        }
        atomic_json(current, pointer)
    return release


def summary_for(work: Path, args: argparse.Namespace, market_date: str,
                counts: Counter, total: int) -> dict:
    return {
        "status": "SUCCESS", "market_date": market_date, "scope": "full",
        "run_id": work.name, "total_requests": total,
        "success": counts["SUCCESS"], "empty": counts["EMPTY"], "failed": 0,
        "image": args.image, "source_revision": args.source_revision,
        "roster_sha256": args.roster_sha256, "finished_at": now().isoformat(),
    }


def notify_failure(event: Path) -> None:
    runtime = Path(__file__).resolve().parent
    try:
        result = subprocess.run([
            sys.executable, "-I", str(runtime / "vendor_credentials.py"), "--provider", "resend",
            "--", sys.executable, "-I", str(runtime / "p10_operational_mail.py"),
            "--cn01-daily-failure", "--event", str(event),
        ], check=False, timeout=50)
        if result.returncode == 0:
            return
    except (OSError, subprocess.TimeoutExpired):
        pass
    print(f"DAILY_FAILURE_MAIL_UNCONFIRMED event={event}", file=sys.stderr)


def record_cutoff_failure(
    args: argparse.Namespace, market_date: str, cutoff: datetime, rounds: int,
) -> None:
    wait_until(cutoff)
    run_id = f"daily-{market_date}-{node_id()}-astock"
    event = RECEIPTS / "events" / (run_id + ".json")
    event.parent.mkdir(parents=True, exist_ok=True)
    if not event.exists():
        atomic_json(event, {
            "kind": "p10-container-job-event-v1", "role": "daily", "status": "failed",
            "run_id": run_id, "market_date": market_date,
            "reason": "ASTOCK_DAILY_CUTOFF",
            "observed_at": now().isoformat(), "pipeline_revision": args.source_revision,
            "manifests": [], "execution_authorized": False,
        })
    print(f"DAILY_CUTOFF market_date={market_date} rounds={rounds} event={event}", file=sys.stderr)
    notify_failure(event)


def verified_release(release: Path, identity: dict) -> bool:
    if not release.exists():
        return False
    manifest = release / "package" / "manifest.json"
    ready = manifest.with_name("READY")
    # Missing pieces are exactly what an interrupted copy leaves behind;
    # the sealed workdir rebuilds instead of trusting the fragment. Present
    # but inconsistent pieces are corruption and fail loudly.
    if not manifest.is_file() or not ready.is_file():
        return False
    if ready.read_text().strip() != sha(manifest):
        raise ValueError("EXISTING_RELEASE_NOT_VERIFIED")
    record = json.loads(manifest.read_bytes())
    if (
        {key: record.get(key) for key in ("market_date", "image", "source_revision")}
        != {key: identity[key] for key in ("market_date", "image", "source_revision")}
        or record["inputs"]["roster_sha256"] != identity["roster_sha256"]
    ):
        raise ValueError("EXISTING_RELEASE_INPUT_CHANGED")
    # READY alone cannot prove completeness: an interrupted copy fallback
    # copies package/ before the batches, so a partial release can carry a
    # fully consistent manifest and READY while missing data members. Every
    # member sealed in SHA256SUMS must verify before this release is reused.
    checksums = release / "SHA256SUMS"
    if not checksums.is_file():
        # No ledger at all means the copy never finished its first phase;
        # the sealed workdir rebuilds it, so this is not a release.
        return False
    lines = checksums.read_text(encoding="ascii").splitlines()
    entries = {}
    for line in lines:
        expected, name = line.split(None, 1)
        entries[name.strip()] = expected
    # A truncated ledger cannot vouch for missing members: its path set
    # must exactly match the sealed set - both batch members from the
    # manifest and the package ledger files themselves.
    wanted = {"package/manifest.json", "package/collection-summary.json"}
    wanted.update(record["members"])
    if set(entries) != wanted:
        return False
    # The ledger is only as trustworthy as its anchor: every entry must
    # match the digest sealed inside the READY-verified manifest, so a
    # member damaged together with its ledger line cannot pass.
    anchored = {
        "package/manifest.json": sha(manifest),
        "package/collection-summary.json": record["collection_summary_sha256"],
    }
    anchored.update({key: meta["sha256"] for key, meta in record["members"].items()})
    if entries != anchored:
        raise ValueError("EXISTING_RELEASE_NOT_VERIFIED")
    incomplete = False
    root = release.resolve()
    for name, expected in entries.items():
        member = (release / name).resolve()
        if not member.is_relative_to(root):
            raise ValueError("EXISTING_RELEASE_NOT_VERIFIED")
        if not member.is_file():
            # Absent members are exactly what an interrupted copy leaves
            # behind; the run rebuilds instead of trusting the fragment.
            incomplete = True
            continue
        if sha(member) != expected:
            raise ValueError("EXISTING_RELEASE_NOT_VERIFIED")
    return not incomplete


def scheduled_tdx_download(args: argparse.Namespace, market_date: str) -> Path:
    codes = read_codes(args.roster, args.roster_sha256)
    directory, evidence_path, package_path = _tdx_paths(market_date)
    existing = tdx_presence.load(evidence_path, package_path, market_date, codes)
    if existing is not None:
        return evidence_path
    # The download shares one directory per day: an overlapping second call
    # could rewrite the first call's codes.json before its container reads
    # it, so the fixed container name alone never serialized the input. The
    # dedicated lock covers the whole transaction from input write to
    # evidence validation; a waiter revalidates the cache first, so when the
    # predecessor finished the second call downloads nothing.
    TDX_LOCK.parent.mkdir(parents=True, exist_ok=True)
    with TDX_LOCK.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        existing = tdx_presence.load(evidence_path, package_path, market_date, codes)
        if existing is not None:
            return evidence_path
        download_tdx_presence(directory, args.image, market_date, codes)
    return evidence_path


def _wait_retry_at(state: dict, cutoff: datetime | None) -> None:
    if not state["retry_at"]:
        return
    target = datetime.fromisoformat(state["retry_at"])
    wait_until(target if cutoff is None else min(cutoff, target))


def _in_window(cutoff: datetime | None) -> bool:
    return cutoff is None or now() < cutoff


def collection_loop(
    args: argparse.Namespace, market_date: str, work: Path, *, cutoff: datetime | None,
) -> Path | None:
    """Retry rounds shared by scheduled and manual runs. cutoff=None means unbounded."""

    identity = {
        "market_date": market_date, "image": args.image, "source_revision": args.source_revision,
        "roster_sha256": args.roster_sha256,
    }
    release = DAILY / "releases" / work.name
    if verified_release(release, identity):
        return release
    work.mkdir(exist_ok=True)
    checkpoint = work / "retry.json"
    state = (
        json.loads(checkpoint.read_bytes()) if checkpoint.exists()
        else {"identity": identity, "rounds": 0, "retry_at": None, "in_progress": False}
    )
    if state["identity"] != identity or not 0 <= state["rounds"] <= _TDX_MAX_ROUNDS:
        raise ValueError("DAILY_RETRY_CHECKPOINT_CONFLICT")
    if state["in_progress"]:
        state.update(in_progress=False, retry_at=(now() + retry_wait()).isoformat())
        atomic_json(checkpoint, state)
    highest_attempt = 0
    attempts_dir = work / "attempts"
    if attempts_dir.is_dir():
        for entry in attempts_dir.iterdir():
            match = re.fullmatch(r"round-([0-9]+)", entry.name)
            if match and entry.is_dir():
                highest_attempt = max(highest_attempt, int(match.group(1)))
    if state["rounds"] < highest_attempt:
        # A supported checkpoint reset must never reuse an attempt namespace
        # that still holds an interrupted round's partial output.
        state["rounds"] = highest_attempt
    try:
        codes = read_codes(args.roster, args.roster_sha256) if _in_window(cutoff) else ()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"DAILY_ROSTER_UNAVAILABLE: {exc}", file=sys.stderr)
        codes = ()
    if state.get("unsafe_to_resume"):
        codes = ()
    if codes and not (TDX_PRESENCE_ROOT / market_date.replace("-", "") / "evidence.json").exists():
        print(f"TDX_PRESENCE_UNAVAILABLE market_date={market_date}", file=sys.stderr)
    # The budget conflict check must use the evidence-amplified budget, not
    # the bare one: rounds consumed by amplified retries are only excessive
    # when no verified package actually exists.
    initial_evidence = load_tdx_presence(market_date, codes) if codes else None
    max_rounds = (
        _TDX_MAX_ROUNDS
        if initial_evidence is not None and initial_evidence.has_priced
        else _MAX_ROUNDS
    )
    if state["rounds"] > max_rounds:
        raise ValueError("DAILY_RETRY_CHECKPOINT_CONFLICT")
    while codes and state["rounds"] < max_rounds and _in_window(cutoff):
        _wait_retry_at(state, cutoff)
        if not _in_window(cutoff):
            break
        # Presence evidence is loaded once per round: a node that starts
        # before the TDX package lands picks it up in a later round, and a
        # wrong or missing package only ever costs ordinary-budget retries.
        tdx_evidence = load_tdx_presence(market_date, codes)
        if tdx_evidence is not None and tdx_evidence.has_priced:
            max_rounds = _TDX_MAX_ROUNDS
        # An interrupted dispatch still consumes its allocation.
        state.update(rounds=state["rounds"] + 1, in_progress=True)
        atomic_json(checkpoint, state)
        try:
            counts = collect_pending(work, args.image, market_date, codes, tdx_evidence,
                                     cutoff=cutoff, round_number=state["rounds"])
            complete = (
                counts["SUCCESS"] + counts["EMPTY"] - counts["_BLOCKED_EMPTY"] == len(codes) * 2
            )
            if _in_window(cutoff) and complete:
                return publish(work, DAILY, summary_for(work, args, market_date, counts,
                                                        len(codes) * 2), cutoff=cutoff)
            if counts["_PENDING"] == 0:
                break
        except BatchCleanupError as exc:
            state.update(in_progress=False, unsafe_to_resume=True)
            atomic_json(checkpoint, state)
            print(f"DAILY_ROUND_FAILED round={state['rounds']}: {exc}", file=sys.stderr)
            break
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"DAILY_ROUND_FAILED round={state['rounds']}: {exc}", file=sys.stderr)
            if verified_release(release, identity):
                return release
        state.update(in_progress=False, retry_at=(now() + retry_wait()).isoformat())
        atomic_json(checkpoint, state)
    return None


def manual_collection(args: argparse.Namespace, market_date: str) -> Path | None:
    """Dated backfill with the same targeted retries and resume as scheduled runs.

    There is no wall-clock window and no failure notification: the operator
    watches a manual run. Rounds are still bounded by the same budgets and
    the work directory is stable per date, so re-running the command resumes
    verified batches instead of starting over.
    """

    day = date.fromisoformat(market_date)
    work = WORK / f"astock-daily-{day:%Y%m%d}-manual"
    release = collection_loop(args, market_date, work, cutoff=None)
    if release is not None:
        return release
    print(f"DAILY_MANUAL_INCOMPLETE market_date={market_date}", file=sys.stderr)
    return None


def scheduled_collection(args: argparse.Namespace, market_date: str) -> Path | None:
    day = date.fromisoformat(market_date)
    start_time, cutoff_time = collection_window()
    begin = datetime.combine(day, start_time, tzinfo=_SHANGHAI)
    cutoff = datetime.combine(day, cutoff_time, tzinfo=_SHANGHAI)
    if now() < begin:
        raise ValueError("DAILY_BEFORE_COLLECTION_WINDOW")
    work = WORK / f"astock-daily-{day:%Y%m%d}-scheduled"
    release = collection_loop(args, market_date, work, cutoff=cutoff)
    if release is not None:
        return release
    checkpoint = work / "retry.json"
    rounds = 0
    try:
        rounds = json.loads(checkpoint.read_bytes())["rounds"] if checkpoint.exists() else 0
    except (OSError, ValueError, KeyError, TypeError):
        rounds = 0
    record_cutoff_failure(args, market_date, cutoff, rounds)
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--market-date", required=True, help="scheduled or YYYY-MM-DD for backfill")
    parser.add_argument("--calendar", type=Path, default=CALENDAR)
    parser.add_argument("--roster", type=Path, required=True)
    parser.add_argument("--roster-sha256", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--source-revision", required=True)
    parser.add_argument("--tdx-only", action="store_true",
                        help="download and verify the TDX presence package, then exit")
    args = parser.parse_args(argv)
    try:
        market_date = args.market_date
        scheduled = market_date == "scheduled"
        if scheduled:
            market_date = now().date().isoformat()
        if date.fromisoformat(market_date).isoformat() != market_date:
            raise ValueError("INVALID_MARKET_DATE")
        if not is_market_open(args.calendar, market_date):
            print(f"SKIPPED_NON_TRADING_DAY market_date={market_date}")
            return 0
        if not re.fullmatch(r"(?:[^\s@]+@)?sha256:[0-9a-f]{64}", args.image):
            raise ValueError("PINNED_IMAGE_REQUIRED")
        if not re.fullmatch(r"[0-9a-f]{40}", args.source_revision):
            raise ValueError("PINNED_SOURCE_REVISION_REQUIRED")
        os.umask(0o077)
        LOCK.parent.mkdir(exist_ok=True)
        if args.tdx_only:
            # The presence download is deliberately outside the collection
            # lock: on a slow backup node collection still holds the lock
            # when the 16:23 timer fires, and a rejected download strands
            # every suspended EMPTY row until cutoff. Downloads are
            # idempotent - validated evidence short-circuits, writes are
            # atomic, and the fixed container name rejects a concurrent
            # second attempt - so the extra lock never protected anything.
            print(scheduled_tdx_download(args, market_date))
            return 0
        with LOCK.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if scheduled:
                release = scheduled_collection(args, market_date)
                if release is None:
                    return 1
            else:
                release = manual_collection(args, market_date)
                if release is None:
                    return 1
        print(release)
        return 0
    except (OSError, ValueError, KeyError, TypeError, AttributeError, BatchCleanupError) as exc:
        print(f"astock_daily_failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
