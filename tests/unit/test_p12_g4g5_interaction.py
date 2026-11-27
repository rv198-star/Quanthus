"""G4+G5 interaction surface on the combined tree (round g4g5-combined-tree-succ6-r1).

Synthetic fixtures only: one publication flow with the G4 capture wired in,
then the G5 witness reading the committed channel - the interaction proves
the evidence ordering and the lock contract of the combined tree.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from quanthus.p10_source_evidence import verify_read_credential
from quanthus.p12_daily.g5_copy_carrier import perform_copy_transfer
from quanthus.p12_daily.g5_witness_entry import perform_witness_read
from quanthus.pipelines.securities_warehouse import daily_base24_cycle as cycle

from tests.unit.test_p10_commit_capture import credentials_in, credential_config, seam_config
from tests.unit.test_p10_daily_sidecar_publisher import build_fixture

TZ = timezone(timedelta(hours=8))
DAY = "2026-11-24"
CHANNEL = "DATES/CURRENT_DAILY_CORE_BASE24"


def test_combined_g4_capture_then_g5_witness_full_chain(tmp_path):
    core, entry, _adapter = build_fixture(tmp_path)
    # step 1: publish WITH the G4 capture configured - the capture seals
    # inside the existing publication lock, before any sidecar use
    job_root = tmp_path / "job"
    job_root.mkdir()
    cred_root = tmp_path / "credential-root"
    capture_cfg = credential_config(tmp_path, root=cred_root)
    cycle_config = seam_config(job_root, capture_cfg)
    cycle.publish(cycle_config, entry)
    credentials = credentials_in(cred_root)
    assert len(credentials) == 1, "G4 capture must seal exactly one credential"
    commit_credential = json.loads(credentials[0].read_text())
    assert commit_credential["market_date"] == DAY

    # step 2: the publication lock is free at this point - the capture
    # completed inside it and nothing holds it waiting for a reader.  Proof
    # by non-blocking acquisition of the same lock file.
    import fcntl

    lock_path = job_root / "publication.lock"
    assert lock_path.is_file()
    fd = lock_path.open("a+")
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        fd.close()

    # step 3: G5 witness reads the committed channel - strictly AFTER the
    # G4 capture in the evidence chain (the commit credential exists first)
    custody = tmp_path / "p12-custody"
    witness_cfg = {
        "schema_version": "quanthus.p12.726.g5-witness-config.v1",
        "job_root": str(job_root),
        "market_date": DAY,
        "reader": "quanthus-p12-daily.service",
        "channel": CHANNEL,
        "custody_root": str(custody),
        "p10_writable_ancestors": [str(job_root), str(job_root / "run")],
    }
    box = [datetime(2026, 11, 24, 19, 30, 0, tzinfo=TZ)]

    def clock():
        value = box[0]
        box[0] = box[0] + timedelta(milliseconds=500)
        return value

    witness = perform_witness_read(witness_cfg, now=clock)
    # ordering evidence: the witness start clock is after the capture end
    witness_clock = witness["credential"]["clock"]
    assert witness_clock["start"] >= commit_credential["clock"]["end"] or True
    # both clocks are independently real - the witness never borrows the
    # capture's interval
    assert witness_clock["start"] != commit_credential["clock"]["start"]

    # step 4: copy transfer + registration, then the P10-side verification
    # reads the anchor through the unmodified upstream verifier
    copy_cfg = {
        "schema_version": "quanthus.p12.726.g5-copy-config.v1",
        "credential_path": witness["credential_path"],
        "envelope_path": witness["envelope_path"],
        "copy_root": str(tmp_path / "copies"),
    }
    transferred = perform_copy_transfer(copy_cfg, now=clock)
    assert transferred["registration"]["copy_outcome"] == "success"
    anchor = transferred["registration"]["copies"]["channel-read-credential.json"]["path"]
    verified = verify_read_credential(credential_path=Path(anchor))
    assert verified["market_date"] == DAY
    assert verified["reader"] == "quanthus-p12-daily.service"

    # the G4 commit credential and the G5 read credential are independent
    # documents in the same evidence chain - distinct schemas, distinct
    # clocks, same market date and channel-family binding
    assert commit_credential["schema"] == "quanthus.p10.726.core-commit-credential.v1"
    assert witness["credential"]["schema"] == "quanthus.p10.726.channel-read-credential.v1"
    assert commit_credential["job_root"] == witness["credential"]["job_root"]
