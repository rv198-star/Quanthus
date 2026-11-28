"""F1 base-manifest native identity compat acceptance matrix.

Round f1-read-compat-dev1-succ6-r1 (ruling aaf507ec).  The byte-verified
Base 2.5.1 manifest carries NO top-level package_id; its native identity is
kind + version + content_digest + business_through.  Positive proof: the
pinned real bytes pass the probe (MATCH).  Negative matrix: wrong kind /
wrong version / malformed content_digest / missing native fields / tampered
digest / non-object / unreadable / other-kind-without-package_id all keep
their typed refusals - semantics never weakened.  The legacy package_id
synthetic shape stays accepted (regression floor).
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

from quanthus.p12_history.source_pins import SourceMap
from tests.unit.test_p12_history import _segA_chain_fixture

NATIVE_SOURCE = Path("/tmp/h1map-prep/synthtree/base-root/manifest.json")
NATIVE_SHA256 = "sha256:8cd966be87fce02168c54e77c23e05f491c4afb204c4cbace42a2024eee1cdef"


def _redigest(p: Path) -> str:
    return "sha256:" + hashlib.sha256(p.read_bytes()).hexdigest()


def _write_native(smap, files, body: dict | None = None) -> dict:
    """Write the real pinned manifest bytes (or a mutation) as the base link
    and rebind the declared digest honestly."""
    if body is None:
        shutil.copyfile(NATIVE_SOURCE, files["base"])
    else:
        files["base"].write_text(json.dumps(body))
    smap._base_doc["manifest_sha256"] = _redigest(files["base"])
    return json.loads(files["base"].read_text())


def _chain_base_status(smap) -> dict:
    chain = SourceMap.manifest_chain(smap)
    return next(c for c in chain if c["artifact"] == "base_manifest")


def _native_body() -> dict:
    return json.loads(NATIVE_SOURCE.read_text())


# ---------------------------------------------------------------------------
# positive: the pinned real bytes pass with the native contract
# ---------------------------------------------------------------------------


def test_native_pinned_bytes_match(tmp_path):
    """The actual pinned Base 2.5.1 manifest bytes (sha256 8cd966be, no
    top-level package_id) probe MATCH through the native identity contract -
    kind exact literal, version 2.5.1, content_digest in the sha256:hex
    71-char shape, business_through non-blank."""
    assert NATIVE_SOURCE.is_file(), "the byte-verified pinned manifest must exist"
    assert _redigest(NATIVE_SOURCE) == NATIVE_SHA256
    body = _native_body()
    assert "package_id" not in body, "the native manifest carries no package_id"
    smap, files = _segA_chain_fixture(tmp_path)
    _write_native(smap, files)
    rec = _chain_base_status(smap)
    assert rec["status"] == "MATCH", json.dumps(rec, default=str)
    assert rec["declared_sha256"] == NATIVE_SHA256
    assert rec["actual_sha256"] == NATIVE_SHA256


def test_legacy_package_id_shape_still_accepted(tmp_path):
    """Regression floor: the pre-existing synthetic package_id shape keeps
    its original acceptance - the compat is additive, never a narrowing of
    what already passed."""
    smap, files = _segA_chain_fixture(tmp_path)
    rec = _chain_base_status(smap)
    assert rec["status"] == "MATCH", json.dumps(rec, default=str)


# ---------------------------------------------------------------------------
# negative matrix: native contract violations stay typed refusals
# ---------------------------------------------------------------------------


def test_native_kind_exact_literal_required(tmp_path):
    """kind must be the EXACT quanthus_dwd_base_bundle_v1 literal.  A wrong
    or absent kind falls through to the original package_id contract, which
    the package_id-less body fails - other manifests never inherit the
    compat."""
    for bad_kind in ("quanthus_dwd_base_bundle_v2", "base_bundle", None):
        smap, files = _segA_chain_fixture(tmp_path)
        body = _native_body()
        if bad_kind is None:
            del body["kind"]
        else:
            body["kind"] = bad_kind
        _write_native(smap, files, body)
        rec = _chain_base_status(smap)
        assert rec["status"] == "CONTENT_MISSING_IDENTITY_FIELD", (bad_kind, rec)
        assert rec["missing_field"] == "package_id"


def test_native_version_scoped_to_proven_2_5_1(tmp_path):
    """The compat is scoped to the proven version family: a native-kind
    manifest of another version is refused even when every other field is
    well-formed."""
    for bad_version in ("2.5.2", "3.0.0", ""):
        smap, files = _segA_chain_fixture(tmp_path)
        body = _native_body()
        body["version"] = bad_version
        _write_native(smap, files, body)
        rec = _chain_base_status(smap)
        if bad_version == "":
            # blank version fails the non-blank identity check first
            assert rec["status"] == "CONTENT_IDENTITY_VALUE_INVALID", rec
            assert rec["invalid_field"] == "version"
        else:
            assert rec["status"] == "CONTENT_IDENTITY_VALUE_INVALID", rec
            assert rec["invalid_field"] == "version"
            assert rec["actual_value"] == bad_version


def test_native_version_missing_named_fault(tmp_path):
    smap, files = _segA_chain_fixture(tmp_path)
    body = _native_body()
    del body["version"]
    _write_native(smap, files, body)
    rec = _chain_base_status(smap)
    assert rec["status"] == "CONTENT_MISSING_IDENTITY_FIELD"
    assert rec["missing_field"] == "version"


def test_native_content_digest_shape_enforced(tmp_path):
    """content_digest must be the exact sha256:<64 lowercase hex> form
    (71 characters).  Uppercase hex, wrong length, missing prefix, blank or
    non-string all fail as typed value faults."""
    good = _native_body()["content_digest"]
    mutations = {
        "uppercase": "sha256:" + good[7:].upper(),
        "short": "sha256:" + good[7:30],
        "no_prefix": good[7:],
        "blank": "",
        "non_string": 42,
    }
    for name, bad in mutations.items():
        smap, files = _segA_chain_fixture(tmp_path)
        body = _native_body()
        body["content_digest"] = bad
        _write_native(smap, files, body)
        rec = _chain_base_status(smap)
        assert rec["status"] == "CONTENT_IDENTITY_VALUE_INVALID", (name, rec)
        assert rec["invalid_field"] == "content_digest"
    smap, files = _segA_chain_fixture(tmp_path)
    body = _native_body()
    del body["content_digest"]
    _write_native(smap, files, body)
    rec = _chain_base_status(smap)
    assert rec["status"] == "CONTENT_MISSING_IDENTITY_FIELD"
    assert rec["missing_field"] == "content_digest"


def test_native_business_through_required_nonblank(tmp_path):
    smap, files = _segA_chain_fixture(tmp_path)
    body = _native_body()
    del body["business_through"]
    _write_native(smap, files, body)
    rec = _chain_base_status(smap)
    assert rec["status"] == "CONTENT_MISSING_IDENTITY_FIELD"
    assert rec["missing_field"] == "business_through"
    for bad in ("", "   ", None):
        smap, files = _segA_chain_fixture(tmp_path)
        body = _native_body()
        body["business_through"] = bad
        _write_native(smap, files, body)
        rec = _chain_base_status(smap)
        assert rec["status"] == "CONTENT_IDENTITY_VALUE_INVALID", (bad, rec)
        assert rec["invalid_field"] == "business_through"


# ---------------------------------------------------------------------------
# negative matrix: pre-existing fault families unchanged
# ---------------------------------------------------------------------------


def test_tampered_bytes_sha_mismatch_unchanged(tmp_path):
    """A byte-level tamper keeps the original SHA_MISMATCH fault - the
    declared/actual digest comparison is untouched by the compat."""
    smap, files = _segA_chain_fixture(tmp_path)
    shutil.copyfile(NATIVE_SOURCE, files["base"])
    raw = bytearray(files["base"].read_bytes())
    raw[100] ^= 0xFF
    files["base"].write_bytes(bytes(raw))
    # declared digest kept pinned to the original honest bytes
    smap._base_doc["manifest_sha256"] = NATIVE_SHA256
    rec = _chain_base_status(smap)
    assert rec["status"] == "SHA_MISMATCH"


def test_nonobject_and_malformed_bodies_unchanged(tmp_path):
    smap, files = _segA_chain_fixture(tmp_path)
    files["base"].write_text("[]")
    smap._base_doc["manifest_sha256"] = _redigest(files["base"])
    rec = _chain_base_status(smap)
    assert rec["status"] == "CONTENT_NON_OBJECT"
    smap, files = _segA_chain_fixture(tmp_path)
    files["base"].write_text("{ not valid json")
    smap._base_doc["manifest_sha256"] = _redigest(files["base"])
    rec = _chain_base_status(smap)
    assert rec["status"] == "CONTENT_MALFORMED_JSON"


def test_unreadable_file_unchanged(tmp_path):
    smap, files = _segA_chain_fixture(tmp_path)
    files["base"].unlink()
    rec = _chain_base_status(smap)
    assert rec["status"] == "UNREADABLE"


def test_native_kind_still_needs_valid_digest(tmp_path):
    """Native shape acceptance never bypasses the hash layer: honest native
    bytes with a WRONG declared digest are SHA_MISMATCH, not MATCH."""
    smap, files = _segA_chain_fixture(tmp_path)
    _write_native(smap, files)
    smap._base_doc["manifest_sha256"] = "sha256:" + "0" * 64
    rec = _chain_base_status(smap)
    assert rec["status"] == "SHA_MISMATCH"


def test_native_package_id_present_irrelevant(tmp_path):
    """A native-kind manifest that happens to carry a package_id too is
    still judged by the native contract (the stricter path) - the extra key
    neither rescues malformed native fields nor is required."""
    smap, files = _segA_chain_fixture(tmp_path)
    body = _native_body()
    body["package_id"] = "standard-base-2.5.1-8cd966be87fc"
    body["content_digest"] = "garbage"
    _write_native(smap, files, body)
    rec = _chain_base_status(smap)
    assert rec["status"] == "CONTENT_IDENTITY_VALUE_INVALID"
    assert rec["invalid_field"] == "content_digest"
    # and the same body with valid native fields passes even with the extra key
    smap, files = _segA_chain_fixture(tmp_path)
    body = _native_body()
    body["package_id"] = "standard-base-2.5.1-8cd966be87fc"
    _write_native(smap, files, body)
    rec = _chain_base_status(smap)
    assert rec["status"] == "MATCH", json.dumps(rec, default=str)


# ---------------------------------------------------------------------------
# exact pin binding (P10 owner-return 41740bc0, 宁严勿宽)
# ---------------------------------------------------------------------------


def test_exact_content_digest_pin_required(tmp_path):
    """A well-formed sha256:hex content_digest naming any other value than
    the proven release pin (1d0e4bd5...) is refused - format alone is never
    enough."""
    smap, files = _segA_chain_fixture(tmp_path)
    body = _native_body()
    body["content_digest"] = "sha256:" + "a" * 64
    _write_native(smap, files, body)
    rec = _chain_base_status(smap)
    assert rec["status"] == "CONTENT_IDENTITY_VALUE_INVALID"
    assert rec["invalid_field"] == "content_digest"
    assert rec["actual_value"] == "sha256:" + "a" * 64


def test_exact_materialization_sha_pin_required(tmp_path):
    """materialization_sha256 pins the exact proven member digest
    (f93e001c...) - foreign or missing values refuse distinctly."""
    smap, files = _segA_chain_fixture(tmp_path)
    body = _native_body()
    body["materialization_sha256"] = "sha256:" + "b" * 64
    _write_native(smap, files, body)
    rec = _chain_base_status(smap)
    assert rec["status"] == "CONTENT_IDENTITY_VALUE_INVALID"
    assert rec["invalid_field"] == "materialization_sha256"
    smap, files = _segA_chain_fixture(tmp_path)
    body = _native_body()
    del body["materialization_sha256"]
    _write_native(smap, files, body)
    rec = _chain_base_status(smap)
    assert rec["status"] == "CONTENT_MISSING_IDENTITY_FIELD"
    assert rec["missing_field"] == "materialization_sha256"
    smap, files = _segA_chain_fixture(tmp_path)
    body = _native_body()
    body["materialization_sha256"] = "sha256:zzz"
    _write_native(smap, files, body)
    rec = _chain_base_status(smap)
    assert rec["status"] == "CONTENT_IDENTITY_VALUE_INVALID"
    assert rec["invalid_field"] == "materialization_sha256"


def test_exact_business_through_pin_required(tmp_path):
    """business_through pins the proven range exactly - a non-blank but
    different date is refused."""
    smap, files = _segA_chain_fixture(tmp_path)
    body = _native_body()
    body["business_through"] = "2026-11-30"
    _write_native(smap, files, body)
    rec = _chain_base_status(smap)
    assert rec["status"] == "CONTENT_IDENTITY_VALUE_INVALID"
    assert rec["invalid_field"] == "business_through"
    assert rec["actual_value"] == "2026-11-30"


def test_scan_identity_shape_only(tmp_path):
    """scan_identity is digest-shape validated (P10 BM-G2: verifiable only
    against the pair-audit chain, not independently) - a malformed value
    refuses, a well-formed foreign digest passes, and absence is tolerated
    as an auxiliary key."""
    smap, files = _segA_chain_fixture(tmp_path)
    body = _native_body()
    body["scan_identity"] = "not-a-digest"
    _write_native(smap, files, body)
    rec = _chain_base_status(smap)
    assert rec["status"] == "CONTENT_IDENTITY_VALUE_INVALID"
    assert rec["invalid_field"] == "scan_identity"
    # well-formed but different value passes (no exact pin on scan_identity)
    smap, files = _segA_chain_fixture(tmp_path)
    body = _native_body()
    body["scan_identity"] = "sha256:" + "c" * 64
    _write_native(smap, files, body)
    rec = _chain_base_status(smap)
    assert rec["status"] == "MATCH", json.dumps(rec, default=str)
    # absent scan_identity tolerated (auxiliary, pair-audit-bound)
    smap, files = _segA_chain_fixture(tmp_path)
    body = _native_body()
    del body["scan_identity"]
    _write_native(smap, files, body)
    rec = _chain_base_status(smap)
    assert rec["status"] == "MATCH", json.dumps(rec, default=str)


def test_p10_pin_values_match_native_source():
    """Positive anchor: the pinned manifest bytes carry exactly the P10
    owner-return values - content_digest 1d0e4bd5, materialization f93e001c,
    business_through 2026-10-31, version 2.5.1, kind exact."""
    body = _native_body()
    assert body["kind"] == "quanthus_dwd_base_bundle_v1"
    assert body["version"] == "2.5.1"
    assert body["content_digest"] == (
        "sha256:1d0e4bd5fbf40bf2876883faf82b98fd81e95a93a82b9d23d248759a38b3f692"
    )
    assert body["materialization_sha256"] == (
        "sha256:f93e001c666367113d6e0e6aa1150e247b4d477edc2284e908fd092f57bd1514"
    )
    assert body["scan_identity"] == (
        "sha256:62a36a1816525a6c2a964e37381a93eb59b9ba1f6884096bda3430d915e11470"
    )
    assert body["business_through"] == "2026-10-31"


def test_core_and_other_links_contracts_unchanged(tmp_path):
    """Scope containment: the compat touches ONLY the base_manifest link.
    core/dates/std links without their own identity fields keep their
    original CONTENT_MISSING_IDENTITY_FIELD semantics."""
    smap, files = _segA_chain_fixture(tmp_path)
    files["core"].write_text(json.dumps({"kind": "quanthus_dwd_base_bundle_v1"}))
    smap._daily_entries["2026-11-24"]["core_manifest"]["sha256"] = _redigest(files["core"])
    chain = SourceMap.manifest_chain(smap)
    core_rec = next(c for c in chain if c["artifact"] == "core_manifest:2026-11-24")
    assert core_rec["status"] == "CONTENT_MISSING_IDENTITY_FIELD"
    assert core_rec["missing_field"] == "package_id"
