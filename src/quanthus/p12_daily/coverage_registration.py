"""Coverage registration: versioned batch root + append index (round
coverage-admission-fix-dev1-succ6-r1, combined acceptance checklist 84aabc65).

Authority chain: product ruling merged into the combined acceptance
checklist - coverage registration rides a versioned batch root located by an
append index quanthus.p12.726.coverage-registration.v1; the authoritative
publication receipt anchors the same-batch scope, the actual-cutoff
authoritative version and the index head digest (three bindings fixed
together); index ordinals follow the P11 calibration (positive integers,
unique, strictly increasing - increasingness is NOT gapless continuity: a
skipped ordinal is not detectable as a violation, completeness anchors on
the external authoritative publication receipt, never on ordinal
continuity); coverage originals and the G5 witness pin their own digests
separately, never cross-bound.

The as-of selection semantics reuse the h1-sidecar verified semantics
verbatim (consumer_sidecar.resolve_sidecar_record), carrying its acceptance
boundary: a REVISE/WITHDRAW visible only after the cutoff never replaces the
in-cutoff version; the version visible at the cutoff being a WITHDRAW is
refused as WITHDRAWN_VERSION; unknown/crossing visibility, a broken chain,
an ordinal violation, or an unverifiable authoritative state all fail closed
through the input gate (history_inputs_unavailable family) - never inferred,
never defaulted.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Mapping

from quanthus.shared.fact_contracts import FactError

REGISTRATION_SCHEMA = "quanthus.p12.726.coverage-registration.v1"
REGISTRATION_UNAVAILABLE = "coverage_registration_unavailable"

EVENT_PUBLISH = "PUBLISH"
EVENT_REVISE = "REVISE"
EVENT_WITHDRAW = "WITHDRAW"
VALID_EVENTS = (EVENT_PUBLISH, EVENT_REVISE, EVENT_WITHDRAW)


def _fail(message: str) -> None:
    raise FactError(REGISTRATION_UNAVAILABLE, message)


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        _fail(label + " must be a non-empty string")
    return value


def _sha256(value: Any, label: str) -> str:
    body = _text(value, label)
    if body.startswith("sha256:"):
        body = body[7:]
    if len(body) != 64 or any(c not in "0123456789abcdef" for c in body.lower()):
        _fail(label + " is not a sha256 digest")
    return "sha256:" + body.lower()


def _isoinstant(value: Any, label: str) -> datetime:
    if isinstance(value, datetime):
        out = value
    elif isinstance(value, str):
        raw = value[:-1] + "+00:00" if value.endswith("Z") else value
        try:
            out = datetime.fromisoformat(raw)
        except ValueError:
            _fail(label + " must be an ISO datetime")
            raise AssertionError("unreachable")
    else:
        _fail(label + " must be an ISO datetime")
        raise AssertionError("unreachable")
    if out.tzinfo is None or out.tzinfo.utcoffset(out) is None:
        _fail(label + " must be timezone-aware")
    return out


def canonical_digest(obj: Any) -> str:
    body = json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str)
    return "sha256:" + hashlib.sha256(body.encode("utf-8")).hexdigest()


def _clock_interval(node: Any, label: str) -> tuple:
    """A start/end clock interval, both timezone-aware; absent inputs fail."""
    if not isinstance(node, Mapping):
        _fail(label + " must be a start/end clock object")
    start = node.get("start")
    end = node.get("end")
    if start is None or end is None:
        _fail(label + " requires both start and end")
    return (_isoinstant(start, label + ".start"), _isoinstant(end, label + ".end"))


@dataclass(frozen=True)
class IndexEntry:
    """One append-only registration event."""

    ordinal: int
    event: str
    version: Any  # Mapping absent on WITHDRAW
    publication: Any
    previous_ordinal: int | None
    withdraws_ordinal: int | None
    raw: Any

    @property
    def original_location(self) -> str | None:
        if self.version is None:
            return None
        return str(self.version.get("original_location") or "")

    @property
    def original_sha256(self) -> str | None:
        if self.version is None:
            return None
        return str(self.version.get("original_sha256") or "")

    @property
    def signed_version(self) -> str | None:
        if self.version is None:
            return None
        return str(self.version.get("signed_version") or "")


@dataclass(frozen=True)
class RegistrationIndex:
    """The parsed, integrity-checked registration index document."""

    schema_version: str
    coverage_id: str
    batch: Any
    entries: tuple
    head_digest: str
    index_sha256: str
    path: Any

    @property
    def batch_id(self) -> str:
        return str(self.batch.get("batch_id") or "")


def parse_registration_index(
    doc: Mapping, *, path, index_sha256: str
) -> RegistrationIndex:
    """Strictly validate the registration index document; fail-closed.

    Ordinal discipline per the P11 calibration: positive integers, unique,
    strictly increasing in append order.  A skipped ordinal is NOT a
    violation (undetectable) - completeness anchors on the authoritative
    publication receipt, never on ordinal continuity.  Chain integrity
    follows the h1-sidecar linearization semantics: exactly one root, every
    non-root naming an existing predecessor, no forks, no cycles, no orphans.
    """
    if not isinstance(doc, Mapping):
        _fail("registration index root must be an object")
    if doc.get("schema_version") != REGISTRATION_SCHEMA:
        _fail(
            "schema_version must be " + REGISTRATION_SCHEMA + ", got "
            + repr(doc.get("schema_version"))
        )
    coverage_id = _text(doc.get("coverage_id"), "coverage_id")
    batch = doc.get("batch")
    if not isinstance(batch, Mapping):
        _fail("batch must be an object")
    for key in ("batch_id", "market_date", "decision_cutoff"):
        _text(batch.get(key), "batch." + key)
    h1 = batch.get("h1")
    if not isinstance(h1, Mapping):
        _fail("batch.h1 must be an object")
    _sha256(h1.get("core_manifest_sha256"), "batch.h1.core_manifest_sha256")
    member_root = batch.get("member_root")
    if not isinstance(member_root, Mapping):
        _fail("batch.member_root must be an object")
    _text(member_root.get("root"), "batch.member_root.root")
    manifest_ref = member_root.get("manifest")
    if not isinstance(manifest_ref, Mapping):
        _fail("batch.member_root.manifest must be an object")
    _text(manifest_ref.get("path"), "batch.member_root.manifest.path")
    _sha256(manifest_ref.get("sha256"), "batch.member_root.manifest.sha256")

    raw_entries = doc.get("entries")
    if not isinstance(raw_entries, list) or not raw_entries:
        _fail("entries must be a non-empty list")
    entries: list = []
    seen_ordinals: set = set()
    last_ordinal = 0
    for i, raw in enumerate(raw_entries):
        label = "entries[%d]" % i
        if not isinstance(raw, Mapping):
            _fail(label + " must be an object")
        ordinal = raw.get("ordinal")
        if type(ordinal) is not int or ordinal < 1:
            _fail(label + ".ordinal must be a positive integer")
        if ordinal in seen_ordinals:
            _fail(label + ".ordinal " + str(ordinal) + " is duplicated")
        if ordinal <= last_ordinal:
            _fail(
                label + ".ordinal " + str(ordinal) + " is not strictly "
                "increasing after " + str(last_ordinal)
            )
        seen_ordinals.add(ordinal)
        last_ordinal = ordinal
        event = _text(raw.get("event"), label + ".event")
        if event not in VALID_EVENTS:
            _fail(label + ".event " + repr(event) + " is not a valid event type")
        version = raw.get("version")
        if event in (EVENT_PUBLISH, EVENT_REVISE):
            if not isinstance(version, Mapping):
                _fail(label + ".version must be an object for " + event)
            _text(version.get("signed_version"), label + ".version.signed_version")
            _text(version.get("original_location"), label + ".version.original_location")
            _sha256(version.get("original_sha256"), label + ".version.original_sha256")
        withdraws = raw.get("withdraws_ordinal")
        if event == EVENT_WITHDRAW:
            if type(withdraws) is not int or withdraws < 1:
                _fail(label + ".withdraws_ordinal must be a positive integer")
        previous = raw.get("previous_ordinal")
        if previous is not None and (type(previous) is not int or previous < 1):
            _fail(label + ".previous_ordinal must be a positive integer when present")
        publication = raw.get("publication")
        if not isinstance(publication, Mapping):
            _fail(label + ".publication must be an object")
        entries.append(
            IndexEntry(
                ordinal=ordinal,
                event=event,
                version=dict(version) if isinstance(version, Mapping) else None,
                publication=dict(publication),
                previous_ordinal=previous,
                withdraws_ordinal=withdraws if event == EVENT_WITHDRAW else None,
                raw=dict(raw),
            )
        )
    # Chain integrity (sidecar linearization semantics): exactly one root,
    # single-successor, no cycles, no orphans.  Ordinals must agree with the
    # chain topology (predecessor always strictly earlier).
    by_ordinal = {e.ordinal: e for e in entries}
    roots = [e for e in entries if e.previous_ordinal is None]
    if len(roots) != 1:
        _fail(
            "registration chain has " + str(len(roots))
            + " roots; exactly one publish root is required"
        )
    successor: dict = {}
    for e in entries:
        if e.previous_ordinal is not None:
            if e.previous_ordinal not in by_ordinal:
                _fail(
                    "entries ordinal " + str(e.ordinal) + " names predecessor "
                    + str(e.previous_ordinal) + " absent from the index; a "
                    "missing-predecessor registration is a broken chain"
                )
            if e.previous_ordinal >= e.ordinal:
                _fail(
                    "entries ordinal " + str(e.ordinal) + " names predecessor "
                    + str(e.previous_ordinal) + " that is not strictly earlier; "
                    "the ordinal order contradicts the chain topology"
                )
            if e.previous_ordinal in successor:
                _fail(
                    "registration chain forks at ordinal " + str(e.previous_ordinal)
                    + "; two entries share one predecessor"
                )
            successor[e.previous_ordinal] = e.ordinal
        if e.withdraws_ordinal is not None and e.withdraws_ordinal not in by_ordinal:
            _fail(
                "entries ordinal " + str(e.ordinal) + " withdraws ordinal "
                + str(e.withdraws_ordinal) + " absent from the index"
            )
    terminals = [e.ordinal for e in entries if e.ordinal not in successor]
    if len(terminals) != 1:
        _fail(
            "registration chain has " + str(len(terminals))
            + " terminals; a fork or orphan breaks the single append line"
        )
    chain: list = []
    seen: set = set()
    key = roots[0].ordinal
    while key is not None:
        if key in seen:
            _fail("registration chain cycles back onto ordinal " + str(key))
        seen.add(key)
        chain.append(by_ordinal[key])
        key = successor.get(key)
    if len(chain) != len(entries):
        _fail(
            "registration chain leaves " + str(len(entries) - len(chain))
            + " orphan entries outside the single append line"
        )
    head = canonical_digest(dict(chain[-1].raw))
    return RegistrationIndex(
        schema_version=REGISTRATION_SCHEMA,
        coverage_id=coverage_id,
        batch=dict(batch),
        entries=tuple(chain),
        head_digest=head,
        index_sha256=index_sha256,
        path=path,
    )


def load_registration_index(path) -> RegistrationIndex:
    path = Path(path)
    if not path.is_file():
        _fail("registration index file does not exist: " + str(path))
    try:
        raw_bytes = path.read_bytes()
        doc = json.loads(raw_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        _fail("registration index is not parseable JSON: " + str(exc))
    digest = "sha256:" + hashlib.sha256(raw_bytes).hexdigest()
    return parse_registration_index(doc, path=path, index_sha256=digest)



# --- as-of visibility resolution (h1-sidecar verified semantics) ------------


def visibility_as_of(entry: IndexEntry, at: datetime) -> str:
    """One registration event's channel-visibility verdict as of the cutoff.

    Verbatim reuse of the sidecar semantics: an event whose publication
    could not have committed before its own published_at lower bound is
    not_yet; a consumer-channel visible interval whose END is at or before
    the cutoff is visible; an interval the cutoff falls inside is crossing
    (ambiguous - never resolved by guessing); missing visibility evidence is
    unknown.  The event-level publication.visible_at interval is the
    authoritative evidence for this schema.
    """
    published = entry.publication.get("published_at")
    if isinstance(published, Mapping):
        pub_start = published.get("start")
        if pub_start is not None:
            try:
                if _isoinstant(pub_start, "published_at.start") > at:
                    return "not_yet"
            except FactError:
                return "unknown"
    visible = entry.publication.get("visible_at")
    if not isinstance(visible, Mapping) or visible.get("start") is None or visible.get("end") is None:
        return "unknown"
    try:
        start = _isoinstant(visible["start"], "visible_at.start")
        end = _isoinstant(visible["end"], "visible_at.end")
    except FactError:
        return "unknown"
    if start <= at < end:
        return "crossing"
    if end <= at:
        return "visible"
    return "not_yet"


def select_version_as_of(index: RegistrationIndex, cutoff: datetime) -> dict:
    """Select the coverage version visible as of the decision cutoff.

    Sidecar-verbatim as-of semantics: a REVISE/WITHDRAW visible only after
    the cutoff never replaces the in-cutoff version; the last version
    visible at the cutoff is selected; a selected WITHDRAW is refused
    (WITHDRAWN_VERSION); unknown or crossing visibility on ANY chain entry
    is fail-closed; no visible version at the cutoff is NO_VISIBLE_VERSION.
    The returned evidence names the selection basis so the same-resolution
    audit recomputes it.
    """
    if cutoff.tzinfo is None or cutoff.utcoffset() is None:
        _fail("decision_cutoff for registration as-of selection must carry a timezone")
    blocked = []
    last_visible = None
    verdicts = []
    for entry in index.entries:
        verdict = visibility_as_of(entry, cutoff)
        verdicts.append(
            {
                "ordinal": entry.ordinal,
                "event": entry.event,
                "verdict": verdict,
            }
        )
        if verdict in ("crossing", "unknown"):
            blocked.append(verdict)
        elif verdict == "visible":
            last_visible = entry
    if blocked:
        _fail(
            "coverage registration chain carries entries whose channel "
            "visibility is " + "+".join(sorted(set(blocked)))
            + " as of cutoff " + cutoff.isoformat()
            + "; ambiguous visibility is fail-closed (ordinals "
            + ",".join(str(v["ordinal"]) for v in verdicts if v["verdict"] in ("crossing", "unknown"))
            + ")"
        )
    if last_visible is None:
        _fail(
            "no coverage version was channel-visible as of cutoff "
            + cutoff.isoformat() + "; NO_VISIBLE_VERSION is fail-closed"
        )
    selected = last_visible
    if selected.event == EVENT_WITHDRAW:
        _fail(
            "the coverage version visible at cutoff " + cutoff.isoformat()
            + " is a whole-version WITHDRAW (WITHDRAWN_VERSION): ordinal "
            + str(selected.ordinal) + " withdraws ordinal "
            + str(selected.withdraws_ordinal)
            + "; a withdrawn version is refused and never replaced"
        )
    if selected.version is None:
        _fail(
            "the coverage entry visible at cutoff carries no version body "
            "(ordinal " + str(selected.ordinal) + " " + selected.event + ")"
        )
    return {
        "entry": selected,
        "selection": {
            "as_of_cutoff": cutoff.isoformat(),
            "rule": "last_visible_before_cutoff",
            "basis": (
                "event publication.visible_at interval end at-or-before "
                "cutoff (sidecar-verbatim semantics)"
            ),
            "visibility_verdicts": verdicts,
            "selected_ordinal": selected.ordinal,
            "selected_event": selected.event,
            "selected_signed_version": selected.signed_version,
        },
    }


# --- authoritative publication receipt verification -------------------------


def load_publication_receipt(path) -> Mapping:
    path = Path(path)
    if not path.is_file():
        _fail("authoritative publication receipt does not exist: " + str(path))
    try:
        doc = json.loads(path.read_bytes().decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        _fail("authoritative publication receipt is not parseable JSON: " + str(exc))
    if not isinstance(doc, Mapping):
        _fail("authoritative publication receipt root must be an object")
    for key in ("batch_id", "authoritative_version", "index_head_sha256", "cutoff"):
        _text(doc.get(key), "publication_receipt." + key)
    _sha256(doc["index_head_sha256"], "publication_receipt.index_head_sha256")
    _isoinstant(doc["cutoff"], "publication_receipt.cutoff")
    return dict(doc)


# --- the consumer independent read-verify flow ------------------------------


@dataclass(frozen=True)
class ResolvedCoverage:
    """The consumer-verified coverage input: selected version + read clocks."""

    index: RegistrationIndex
    selection: Mapping
    original_path: Path
    original_sha256: str
    original_bytes_sha256: str
    original_bytes: bytes
    signed_version: str
    clocks: Mapping
    receipt: Mapping | None


def verify_publication_receipt(
    receipt: Mapping,
    *,
    index: RegistrationIndex,
    selection: Mapping,
    batch_id: str,
    cutoff: datetime,
) -> None:
    """The three-way anchor: same-batch scope + authoritative version + head.

    The external authoritative receipt is the completeness anchor the
    ordinal calibration depends on: batch scope identity, the authoritative
    version AT THE ACTUAL CUTOFF and the index head digest must agree
    three-way, or the read is fail-closed.
    """
    if str(receipt.get("batch_id") or "") != str(batch_id):
        _fail(
            "publication receipt batch_id " + repr(receipt.get("batch_id"))
            + " != the registration batch scope " + repr(batch_id)
            + "; the same-batch scope binding is broken"
        )
    if _isoinstant(receipt["cutoff"], "publication_receipt.cutoff") != cutoff:
        _fail(
            "publication receipt cutoff " + str(receipt.get("cutoff"))
            + " != this run decision cutoff " + cutoff.isoformat()
            + "; the authoritative version is anchored to a different cutoff"
        )
    if str(receipt.get("authoritative_version") or "") != str(selection.get("selected_signed_version") or ""):
        _fail(
            "publication receipt authoritative_version "
            + repr(receipt.get("authoritative_version")) + " != the as-of "
            "selected version " + repr(selection.get("selected_signed_version"))
            + "; the authoritative version anchor is broken"
        )
    if str(receipt.get("index_head_sha256") or "") != index.head_digest:
        _fail(
            "publication receipt index_head_sha256 "
            + repr(receipt.get("index_head_sha256"))[:30] + " != the index "
            "head digest " + index.head_digest[:30]
            + "; the index head anchor is broken - the registration may "
            "have continued past the receipted scope"
        )


def resolve_registered_coverage(
    *,
    index_path,
    batch_id: str,
    decision_cutoff: datetime,
    core_manifest_sha256: str,
    receipt_path=None,
    now=None,
    selection_as_of=None,
) -> ResolvedCoverage:
    """Consumer independent read-verify: index first, then bytes, then sha.

    Order per the combined acceptance item 3: the consumer reads the index
    registration FIRST (registration precedes verification), selects the
    version as of the cutoff, locates the original bytes INSIDE the batch
    member root, recomputes the byte digest against the registration pin,
    and records the actual receive/first-read/verify clocks.  The batch
    member root must anchor to the same-batch entitled Core identity the
    run consumes (manifest sha equality); the original file must resolve
    inside the declared member root (never outside, never a symlink escape);
    the publication receipt (when bound) verifies the three-way anchor.

    now: optional clock injection for deterministic controlled fixtures
    (production passes nothing and the real wall clock is recorded).
    """
    from datetime import timezone as _tz

    def _clock() -> datetime:
        if now is not None:
            return now() if callable(now) else now
        return datetime.now(_tz.utc)

    received_at = _clock()
    index = load_registration_index(index_path)
    if str(index.batch_id) != str(batch_id):
        _fail(
            "registration batch_id " + repr(index.batch_id)
            + " != the declared batch scope " + repr(batch_id)
            + "; batch scope identity mismatch is fail-closed"
        )
    batch_cutoff = _isoinstant(index.batch.get("decision_cutoff"), "batch.decision_cutoff")
    if batch_cutoff != decision_cutoff:
        _fail(
            "registration batch decision_cutoff " + batch_cutoff.isoformat()
            + " != this run decision cutoff " + decision_cutoff.isoformat()
        )
    declared_core = str(index.batch.get("h1", {}).get("core_manifest_sha256") or "")
    if declared_core != str(core_manifest_sha256):
        _fail(
            "registration batch h1 core_manifest_sha256 "
            + declared_core[:26] + "… != the qualified run input "
            + str(core_manifest_sha256)[:26] + "…"
            + "; the same-batch Core identity anchor is broken"
        )
    # Version-visibility selection instant: the cutoff governs CONTENT
    # validity (batch scope, source facts and effective times); the
    # artifact admission clock defaults to that same cutoff.  Under an
    # ENGINEERING_REPLAY_AS_OBSERVED context (chief-planner ruling on the
    # launch-intervention smoke chain, confirming the D3 after-the-fact
    # wording) the artifact's own sign/visibility/receive/read/verify
    # clocks are the real consumption instants, so the caller passes the
    # actual selection instant - post-hoc signed coverage never becomes
    # structurally invisible to the historical smoke it was signed for.
    # The strict daily path passes nothing and stays byte-identical.
    if selection_as_of is not None:
        if selection_as_of.tzinfo is None or selection_as_of.utcoffset() is None:
            _fail("selection_as_of must carry a timezone")
        outcome = select_version_as_of(index, selection_as_of)
        outcome["selection"]["selection_instant_role"] = (
            "engineering_replay_as_observed_actual_clock"
        )
        outcome["selection"]["content_validity_cutoff"] = decision_cutoff.isoformat()
    else:
        outcome = select_version_as_of(index, decision_cutoff)
    entry = outcome["entry"]
    selection = outcome["selection"]

    # Member root containment: the original must resolve inside the declared
    # batch member root (root outside/escaped/identity-mismatch each refuse).
    member_root = index.batch.get("member_root") or {}
    root_path = Path(str(member_root.get("root") or ""))
    if not root_path.is_dir():
        _fail(
            "registration member root " + str(root_path)
            + " is not a directory; the member root binding is unverifiable"
        )
    resolved_root = root_path.resolve()
    original_location = str(entry.original_location or "")
    original_path = Path(original_location)
    if not original_path.is_absolute():
        original_path = resolved_root / original_location
    try:
        resolved_original = original_path.resolve()
    except OSError as exc:
        _fail("original location unresolvable: " + str(exc))
    if not str(resolved_original).startswith(str(resolved_root) + "/") and resolved_original != resolved_root:
        _fail(
            "original location " + str(resolved_original)
            + " escapes the declared batch member root " + str(resolved_root)
            + "; root-external originals are fail-closed"
        )
    if not resolved_original.is_file():
        _fail(
            "coverage original " + str(resolved_original)
            + " is not a file inside the batch member root"
        )

    first_read_at = _clock()
    try:
        original_bytes = resolved_original.read_bytes()
    except OSError as exc:
        _fail("coverage original unreadable: " + str(exc))
    byte_sha = "sha256:" + hashlib.sha256(original_bytes).hexdigest()
    verified_at = _clock()
    pinned_sha = str(entry.original_sha256 or "")
    if byte_sha != pinned_sha:
        _fail(
            "coverage original byte digest " + byte_sha[:26] + "… != the "
            "registration pin " + pinned_sha[:26] + "…"
            + "; the registered bytes no longer match the index"
        )
    # Member-root inventory anchor (combined acceptance item 1): the declared
    # manifest pins the batch member inventory - its bytes must match the
    # index-declared digest and its rows must carry the original's own entry
    # with the same digest, so the member root binds the same-batch entitled
    # inventory rather than any same-named file.
    manifest_ref = member_root.get("manifest") or {}
    manifest_path = Path(str(manifest_ref.get("path") or ""))
    if not manifest_path.is_absolute():
        manifest_path = resolved_root / str(manifest_ref.get("path") or "")
    if not manifest_path.is_file():
        _fail(
            "the declared member-root manifest " + str(manifest_path)
            + " is not a file; the member inventory anchor is unverifiable"
        )
    try:
        manifest_bytes = manifest_path.read_bytes()
        manifest_doc = json.loads(manifest_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        _fail("member-root manifest unreadable or malformed: " + str(exc))
    manifest_sha = "sha256:" + hashlib.sha256(manifest_bytes).hexdigest()
    if manifest_sha != str(manifest_ref.get("sha256") or ""):
        _fail(
            "member-root manifest byte digest " + manifest_sha[:26] + "… != "
            "the registration-declared pin " + str(manifest_ref.get("sha256") or "")[:26]
            + "…; the inventory anchor no longer attests the registered root"
        )
    inventory = manifest_doc.get("files") if isinstance(manifest_doc, Mapping) else None
    if not isinstance(inventory, list):
        _fail("member-root manifest carries no files inventory")
    rows = {}
    for row in inventory:
        if isinstance(row, Mapping) and isinstance(row.get("path"), str):
            rows[row["path"]] = row
    try:
        rel_original = str(resolved_original.relative_to(resolved_root))
    except ValueError:
        rel_original = str(resolved_original)
    inventory_row = rows.get(rel_original) or rows.get("/" + rel_original)
    if inventory_row is None:
        _fail(
            "coverage original " + rel_original
            + " is absent from the member-root manifest inventory; the "
            "member root does not attest these bytes"
        )
    inv_sha = inventory_row.get("sha256")
    if inv_sha is not None and str(inv_sha) != byte_sha:
        _fail(
            "member-root manifest inventory digest " + str(inv_sha)[:26]
            + "… != the coverage original bytes " + byte_sha[:26]
            + "…; the inventory anchor is broken"
        )
    clocks = {
        "received_at": received_at.isoformat(),
        "first_read_at": first_read_at.isoformat(),
        "verified_at": verified_at.isoformat(),
    }
    receipt = None
    if receipt_path is not None:
        receipt = load_publication_receipt(receipt_path)
        verify_publication_receipt(
            receipt,
            index=index,
            selection=selection,
            batch_id=batch_id,
            cutoff=decision_cutoff,
        )
    return ResolvedCoverage(
        index=index,
        selection=selection,
        original_path=resolved_original,
        original_sha256=pinned_sha,
        original_bytes_sha256=byte_sha,
        original_bytes=original_bytes,
        signed_version=str(entry.signed_version or ""),
        clocks=clocks,
        receipt=receipt,
    )

