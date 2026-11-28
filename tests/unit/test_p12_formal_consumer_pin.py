"""Formal consumer pin finalization acceptance (round enablement-finalization-dev1-succ6-r1).

Two surfaces must resolve the same formal pin end-to-end
(runtime_identity.resolve_pinned_v2_loader constant chain and
e5_admission_assembly.release_environment_facts manifest chain), the pin
rejection matrix fails closed on every mutation, and the frozen
historical_replay artifact stays byte-stable outside the resolution chain.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from quanthus.policy import find_project_root
from quanthus.product_daily.contracts import ProductDailyError
from quanthus.product_daily.recommendation.runtime_identity import (
    CONSUMER_BINDING_V2,
    consumer_identity_v2,
    resolve_pinned_v2_loader,
)

ROOT = find_project_root()
FORMAL_PATH = "config/research/r11/d1b-20261124/p12-consumer.daily-advice-package.formal.v2.json"
REPLAY_PATH = "config/research/r11/d1b-20261124/p12-consumer.daily-advice-package.v2.json"
# Round coverage-repin-dev1-succ6-r1: the formal pin repins to the adopted
# coverage-admission semantic anchor (binding_version 4.0.0-93e27e81); the
# eight closure files are byte-identical against the prior pin so only the
# source revision references move.
FORMAL_SOURCE_COMMIT = "93e27e811bfc10d62b6c864d35f3ca814583b763"
FORMAL_SOURCE_TREE = "539577d94683bf71d21ab50b744c0a33dd3168b0"


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --- 1. two surfaces resolve the same formal pin -----------------------------------------------


def test_constant_and_manifest_reference_the_same_formal_file():
    assert CONSUMER_BINDING_V2 == FORMAL_PATH
    manifest = json.loads(
        (ROOT / "config/research/r11/d1b-20261124/release-manifest.v2.json").read_text()
    )
    binding = manifest["release_bindings"]["consumer"]
    assert binding["path"] == FORMAL_PATH
    # input_closure must name the bound consumer file per release_contract validation
    assert manifest["input_closure"]["consumer_binding_v2"] == binding["path"]
    # the manifest sha256 reference matches the finalized pin file's actual bytes
    assert binding["sha256"] == "sha256:" + _sha256_file(ROOT / FORMAL_PATH)


def test_end_to_end_loader_and_environment_facts_resolve_one_pin():
    """Both resolution surfaces yield the same pin identity: file path, byte
    sha256, source commit/tree and purpose."""
    binding = consumer_identity_v2(ROOT)
    assert binding["pin_state"] == "bound"
    assert binding["purpose"] == "formal_daily"
    assert binding["mode"] == "simulation"
    assert binding["source_commit"] == FORMAL_SOURCE_COMMIT
    assert binding["source_tree"] == FORMAL_SOURCE_TREE

    from quanthus.product_daily.recommendation.release_contract import load_verified_release
    from quanthus.p12_paper.e5_admission_assembly import release_environment_facts

    verified = load_verified_release(ROOT, "p11-d1b-fixed-rule-20261124-v2", pending_is_failure=False)
    facts = release_environment_facts(verified, ROOT)
    assert facts["consumer_pin_sha256"] == "sha256:" + _sha256_file(ROOT / FORMAL_PATH)
    assert facts["consumer_source_commit"] == binding["source_commit"]
    assert facts["consumer_source_tree"] == binding["source_tree"]


def test_eight_closure_files_byte_verified_at_formal_consumer_tree():
    """The pin's per-file sha256 map matches the actual blob bytes of the
    pinned semantic commit read straight from the git object store - this
    check is HEAD-position independent and proves pin validity regardless of
    which worktree happens to be checked out."""
    binding = consumer_identity_v2(ROOT)
    assert len(binding["source_files_sha256"]) == 8
    for rel, expected in sorted(binding["source_files_sha256"].items()):
        blob = subprocess.check_output(
            ["git", "show", binding["source_commit"] + ":" + rel], cwd=ROOT
        )
        actual = hashlib.sha256(blob).hexdigest()
        assert actual == expected, f"pin closure file drifted: {rel}"


# --- 2. rejection matrix: every pin mutation fails closed ---------------------------------------


def _validate_copy(tmp_path: Path, mutate) -> None:
    original = json.loads((ROOT / FORMAL_PATH).read_text())
    mutant = mutate(json.loads(json.dumps(original)))
    target = tmp_path / "pin-mutant.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(mutant, indent=1), encoding="utf-8")
    import quanthus.product_daily.recommendation.runtime_identity as ri

    # consumer_identity_v2 reads the constant path relative to root; mirror the
    # mutant at the same relative location inside a scratch root.
    scratch = tmp_path / "scratch"
    rel = Path(ri.CONSUMER_BINDING_V2)
    mirror = scratch / rel
    mirror.parent.mkdir(parents=True, exist_ok=True)
    mirror.write_bytes(target.read_bytes())
    with pytest.raises(ProductDailyError, match="consumer_binding_invalid"):
        consumer_identity_v2(scratch)


def test_rejects_wrong_purpose_empty(tmp_path):
    def mutate(doc):
        doc["purpose"] = ""
        return doc
    _validate_copy(tmp_path, mutate)


def test_rejects_wrong_purpose_missing(tmp_path):
    def mutate(doc):
        doc.pop("purpose")
        return doc
    _validate_copy(tmp_path, mutate)


def test_rejects_wrong_mode(tmp_path):
    def mutate(doc):
        doc["mode"] = "production"
        return doc
    _validate_copy(tmp_path, mutate)


def test_rejects_non_full40hex_source_commit(tmp_path):
    def mutate(doc):
        doc["source_commit"] = "b1b5cebd"  # short form is not a canonical pin
        return doc
    _validate_copy(tmp_path, mutate)


def test_rejects_file_digest_malformed(tmp_path):
    """Identity layer: a digest that is not canonical hex64 fails closed."""
    def mutate(doc):
        key = "src/quanthus/p12_daily/decision_loader.py"
        doc["source_files_sha256"][key] = "zz" + "0" * 62
        return doc
    _validate_copy(tmp_path, mutate)


def test_rejects_file_digest_mismatch_at_consumer_root(tmp_path):
    """Byte layer: a well-formed but wrong digest passes identity validation
    yet fails closed when the consumer root bytes are compared - the
    byte-verification gate in resolve_p12_consumer_root is the enforcement
    point, exactly as test_pinned_loader_refuses_byte_drift proves from the
    other direction."""
    original = json.loads((ROOT / FORMAL_PATH).read_text())
    mutant = json.loads(json.dumps(original))
    key = "src/quanthus/p12_daily/decision_loader.py"
    mutant["source_files_sha256"][key] = "0" * 64
    import quanthus.product_daily.recommendation.runtime_identity as ri
    from quanthus.product_daily.recommendation.runtime_identity import resolve_p12_consumer_root
    scratch = tmp_path / "scratch3"
    mirror = scratch / ri.CONSUMER_BINDING_V2
    mirror.parent.mkdir(parents=True, exist_ok=True)
    mirror.write_text(json.dumps(mutant, indent=1), encoding="utf-8")
    binding = consumer_identity_v2(scratch)
    assert binding["pin_state"] == "bound"
    with pytest.raises(ProductDailyError, match="consumer_release_mismatch"):
        resolve_p12_consumer_root(scratch, binding, override=str(ROOT))


def test_rejects_unbound_pin_state(tmp_path):
    def mutate(doc):
        doc["pin_state"] = "pending"
        return doc
    # pending pins do not raise consumer_binding_invalid at identity level -
    # they refuse at the loader resolution gate instead.
    original = json.loads((ROOT / FORMAL_PATH).read_text())
    mutant = json.loads(json.dumps(original))
    mutant["pin_state"] = "pending"
    import quanthus.product_daily.recommendation.runtime_identity as ri
    scratch = tmp_path / "scratch2"
    mirror = scratch / ri.CONSUMER_BINDING_V2
    mirror.parent.mkdir(parents=True, exist_ok=True)
    mirror.write_text(json.dumps(mutant, indent=1), encoding="utf-8")
    # identity reads fine structurally, but resolution must refuse
    with pytest.raises(ProductDailyError, match="consumer_unavailable"):
        resolve_pinned_v2_loader(scratch)


def test_valid_formal_daily_identity_passes_validation():
    """Positive control: the real formal pin validates - purpose is declared
    and admitted as a non-empty string per the binding contract."""
    binding = consumer_identity_v2(ROOT)
    assert binding["purpose"] == "formal_daily"
    assert binding["pin_state"] == "bound"
    assert len(binding["source_commit"]) == 40


# --- 3. frozen replay artifact coexistence -------------------------------------------------------


def test_replay_pin_artifact_byte_frozen_and_outside_resolution():
    """The historical_replay artifact keeps its original bytes and is never
    the file the release chain resolves."""
    replay = json.loads((ROOT / REPLAY_PATH).read_text())
    assert replay["purpose"] == "historical_replay"
    assert replay["binding_version"] == "2.0.0-a676de97"
    assert replay["source_commit"] == "a676de9782c85b30a2e7d4a18d4ee5abc88a3906"
    assert _sha256_file(ROOT / REPLAY_PATH) == (
        "ba7bbd0930d77a7f23d30858b985343d3bc48d789bbbc4d77330aa1ce827a0c0"
    )
    assert CONSUMER_BINDING_V2 != REPLAY_PATH
    # same eight-file closure digests: the formal pin carries them verbatim
    formal = json.loads((ROOT / FORMAL_PATH).read_text())
    assert formal["source_files_sha256"] == replay["source_files_sha256"]

