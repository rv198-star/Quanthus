'''Read and check a P10 daily consumer sidecar record (spec v1, task #726).

The sidecar is P10's append-only record of one publish/revise/withdraw event:
it binds the immutable descriptor and manifest, the consumed member closure and
the source/validated/publication/available clocks for each member.  This module
is P12's read port only - it never rewrites the record, never substitutes file
mtime, built_at or the current read-back time for a missing clock, and never
turns a REVISE or WITHDRAW event into a same-day replacement advice package
(frozen decision b: same-day advice is never replaced; an error only appends a
retraction and the next executable advice is the next trading day's package).

For every hard member of a PUBLISH/REVISE record the clock bounds must satisfy
source_available_at <= validated_at <= published_at <= available_at <= cutoff.
A member missing a clock, an evidence cover, or out-of-order bounds leaves the
run blocked for that use rather than defaulted.  P12 appends its own
received_at / first_read_at / verified_at and the seen digest per consumed
member; the sidecar itself does not sign those consumer stamps.
'''

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from quanthus.shared.fact_contracts import FactError

EXCHANGE_TZ = timezone(timedelta(hours=8))

SIDECAR_SCHEMA = "quanthus.p10.daily-consumer-sidecar.v1"
# Round h1-sidecar-wiring-dev1-succ6-r1 / addendum A1: the R2 publisher's
# SidecarStore writes every append-only event as a verified envelope under
# <root>/records/NNNNNNNN-<record_id hex tail>.json (schema
# quanthus.p10.sidecar-verified-event-envelope.v1, keys schema/record/
# verification).  The shapes below mirror the pinned R2 tree
# (commit 205463f5789daee9266a4d28f10f6b8b60c41f1d) as READ-ONLY consumer
# reference shapes only: this module never instantiates SidecarStore, never
# imports the publisher's mutable internals, and never creates or writes
# anything inside a product root.
ENVELOPE_SCHEMA = "quanthus.p10.sidecar-verified-event-envelope.v1"
VERIFICATION_FIELDS = (
    "input_identity",
    "evidence_id",
    "uri",
    "sha256",
    "start",
    "end",
)

DISPOSITION_INPUT_OR_CLOCK_BLOCKED = "INPUT_OR_CLOCK_BLOCKED"
DISPOSITION_CLOCKS_COMPLETE = "CLOCKS_COMPLETE_FOR_CONSUMER_REVIEW"

HARD_EVENTS_REQUIRING_CLOCK_ORDER = ("PUBLISH", "REVISE")


class SidecarError(FactError):
    def __init__(self, detail: str, member: str | None = None) -> None:
        self.member = member
        super().__init__("INPUT_OR_CLOCK_BLOCKED", detail)


def _parse_ts(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _clock_bounds(node: Any) -> tuple[datetime | None, datetime | None] | None:
    '''Return (start, end) of a typed clock object, or None if absent.'''
    if node is None:
        return None
    if not isinstance(node, dict):
        raise SidecarError("clock entry is not an object")
    return (_parse_ts(node.get("start")), _parse_ts(node.get("end")))


def _required(node: dict, key: str, where: str) -> Any:
    value = node.get(key)
    if value is None:
        raise SidecarError(f"{where} missing required field {key!r}")
    return value


@dataclass(frozen=True)
class MemberReceipt:
    '''One consumed member plus the consumer stamps P12 appends.'''

    member_id: str
    required: bool
    state: str
    sha256: str
    source_version: str | None
    source_available_at: tuple[str | None, str | None]
    validated_at: tuple[str | None, str | None]
    available_at: tuple[str | None, str | None]
    unavailable_reason: str | None
    # P12's own stamps on what it actually read; null with a reason when the
    # clock is unknown, never a substituted file mtime.
    received_at: str | None
    first_read_at: str | None
    verified_at: str | None
    clock_note: str | None
    # Audit R3 (r2): the member's sha256 is RECOMPUTED by P12 over the bytes
    # it read - never echoed from the sidecar's declaration.  null when no
    # bytes could be located to recompute.
    p12_recomputed_sha256: str | None = None
    # Task #726 wiring: the member's declared relative path and byte size ride
    # the receipt so the consumer-evidence record binds the actual member
    # identity without re-opening the sidecar payload.
    path: str | None = None
    size_bytes: int | None = None

    def to_dict(self) -> dict[str, Any]:
        def bounds(pair):
            return {"start": pair[0], "end": pair[1]}

        return {
            "member_id": self.member_id,
            "required": self.required,
            "state": self.state,
            "sha256": self.sha256,
            "source_version": self.source_version,
            "source_available_at": bounds(self.source_available_at),
            "validated_at": bounds(self.validated_at),
            "available_at": bounds(self.available_at),
            "unavailable_reason": self.unavailable_reason,
            "received_at": self.received_at,
            "first_read_at": self.first_read_at,
            "verified_at": self.verified_at,
            "p12_recomputed_sha256": self.p12_recomputed_sha256,
            "clock_note": self.clock_note,
            "path": self.path,
            "size_bytes": self.size_bytes,
        }


@dataclass(frozen=True)
class SidecarRead:
    '''The checked sidecar plus P12's per-member consumer stamps.'''

    schema: str
    event: str
    market_date: str
    delivery_id: str
    consumer_id: str
    evidence_grade: str
    disposition: str
    record_id: str
    published_at: tuple[str | None, str | None]
    members: tuple[MemberReceipt, ...]
    blocked_reasons: tuple[str, ...]
    # Task #726 wiring: the bound purpose plus the fixed descriptor/manifest
    # identity the record declares, so the consumer-evidence record binds the
    # fixed manifest and actual member closure by digest alone.
    purpose_id: str | None = None
    descriptor: dict[str, Any] | None = None
    manifest: dict[str, Any] | None = None
    covered_inventory_sha256: str | None = None
    record_file_sha256: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "event": self.event,
            "market_date": self.market_date,
            "delivery_id": self.delivery_id,
            "consumer_id": self.consumer_id,
            "evidence_grade": self.evidence_grade,
            "disposition": self.disposition,
            "record_id": self.record_id,
            "purpose_id": self.purpose_id,
            "descriptor": self.descriptor,
            "manifest": self.manifest,
            "covered_inventory_sha256": self.covered_inventory_sha256,
            "record_file_sha256": self.record_file_sha256,
            "published_at": {
                "start": self.published_at[0],
                "end": self.published_at[1],
            },
            "members": [m.to_dict() for m in self.members],
            "blocked_reasons": list(self.blocked_reasons),
        }


def _record_identity(payload: dict) -> str:
    body = {k: v for k, v in payload.items() if k != "record_id"}
    canonical = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def read_sidecar(
    path: Path,
    *,
    consumer_now: datetime,
    decision_cutoff: datetime | None = None,
    member_files_root: Path | None = None,
) -> SidecarRead:
    '''Load one sidecar record and check the consumed member clocks.

    consumer_now is the moment P12 opens the record.  Each member's
    received_at / first_read_at / verified_at is stamped from the actual
    moment P12 observes that member (audit R3), never one shared stamp
    copied into all three fields.  When decision_cutoff is supplied, a hard
    member whose available_at end exceeds it blocks the run.
    '''

    path = Path(path)
    if not path.is_file():
        raise SidecarError("sidecar record missing: " + str(path))
    try:
        raw_bytes = path.read_bytes()
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SidecarError("sidecar record unreadable: " + str(exc)) from exc
    record_file_sha256 = "sha256:" + hashlib.sha256(raw_bytes).hexdigest()
    if isinstance(payload, dict) and payload.get("schema") == ENVELOPE_SCHEMA:
        # Round h1-sidecar-wiring-dev1-succ6-r1: the R2 verified-event
        # envelope is unwrapped read-only - keys/schema, record_id
        # self-proof and the verification receipt shape validate before
        # the record inside is consumed.  The record_file_sha256 above
        # already binds the ENVELOPE file bytes; the original event's own
        # canonical digest (record_id) is the separate record identity.
        _record, _verification, _env_sha, _canonical = inspect_envelope_bytes(
            raw_bytes, str(path)
        )
        payload = _record
    if not isinstance(payload, dict):
        raise SidecarError("sidecar record is not a JSON object")
    if payload.get("schema") != SIDECAR_SCHEMA:
        raise SidecarError(
            "sidecar schema {!r} is not {!r}".format(payload.get("schema"), SIDECAR_SCHEMA)
        )
    event = str(_required(payload, "event", "sidecar"))
    if event not in ("PUBLISH", "REVISE", "WITHDRAW"):
        raise SidecarError(f"sidecar event {event!r} is not a named event")
    binding = _required(payload, "binding", "sidecar")
    if not isinstance(binding, dict):
        raise SidecarError("sidecar binding is not an object")
    source_node = payload.get("source")
    if not isinstance(source_node, dict):
        source_node = {}
    descriptor_node = source_node.get("descriptor")
    manifest_node = source_node.get("manifest")
    publication_node = payload.get("publication")
    if not isinstance(publication_node, dict):
        publication_node = {}
    evidence_grade = str(payload.get("evidence_grade") or "")
    published = _clock_bounds(publication_node.get("published_at"))
    blocked: list[str] = []

    members: list[MemberReceipt] = []
    for index, raw in enumerate(payload.get("members") or []):
        if not isinstance(raw, dict):
            raise SidecarError(f"member[{index:d}] is not an object")
        mid = str(raw.get("id") or f"member[{index:d}]")
        required_member = bool(raw.get("required"))
        state = str(raw.get("state") or "UNKNOWN")
        src_av = _clock_bounds(raw.get("source_available_at"))
        val = _clock_bounds(raw.get("validated_at"))
        av = _clock_bounds(raw.get("available_at"))
        member_block: list[str] = []
        clock_notes: list[str] = []

        # Audit R3 (r2): bind each stamp to its real event.  received_at =
        # the moment P12 first located the member's bytes; first_read_at =
        # the moment the bytes were actually read; verified_at = the moment
        # after P12 recomputed the member sha itself.  The declared sha is a
        # claim to verify, never copied into the stamp.  When the member's
        # file cannot be located under member_files_root the stamps stay
        # null with the reason in clock_note.
        received_at = None
        first_read_at = None
        verified_at = None
        recomputed_sha = None
        member_rel = raw.get("path")
        member_file = None
        if member_rel and member_files_root is not None:
            # Try the path as declared, then stripped of leading "fixtures/"
            # segments (the fixture tree nests the member files one level
            # deeper than the sidecar's relative paths).
            candidates = []
            p = Path(member_rel)
            candidates.append(p)
            parts = list(p.parts)
            while parts and parts[0] in ("fixtures", "synthetic"):
                parts = parts[1:]
                candidates.append(Path(*parts) if parts else p)
            for cand_rel in candidates:
                candidate = (Path(member_files_root) / cand_rel).resolve()
                try:
                    candidate.relative_to(Path(member_files_root).resolve())
                except ValueError:
                    continue
                if candidate.is_file():
                    member_file = candidate
                    break
        if member_file is not None:
            received_at = datetime.now(EXCHANGE_TZ).isoformat()
            try:
                h = hashlib.sha256()
                with member_file.open("rb") as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                        h.update(chunk)
                first_read_at = datetime.now(EXCHANGE_TZ).isoformat()
                recomputed_sha = "sha256:" + h.hexdigest()
                verified_at = datetime.now(EXCHANGE_TZ).isoformat()
            except OSError:
                member_block.append(mid + " bytes unreadable; consumer stamps null")
        else:
            # Audit R3 (r3/r2): no bytes could be located - stamps stay null
            # with the reason on the note; never a fabricated time.  A
            # REQUIRED member whose local file is missing blocks the day
            # (#722 r3-4): only an optional member may continue short of
            # evidence, and it is still recorded rather than silent.
            clock_notes.append(
                mid + " member file not located; consumer stamps null"
            )
            if required_member:
                member_block.append(
                    mid + " member file not located under the input root; "
                    "required member bytes cannot be verified"
                )
        # Audit R3 (r2): the member's declared sha is a CLAIM to verify
        # against P12's own recomputation; a mismatch on a located file is
        # a block, never a copy.  (r3) The same holds for a required member
        # whose located bytes cannot be read at all - it may never proceed
        # on the declared digest alone.
        if recomputed_sha is not None and str(raw.get("sha256") or "") != recomputed_sha:
            member_block.append(
                mid + " declared sha256 differs from P12's recomputed digest"
            )

        if required_member and event in HARD_EVENTS_REQUIRING_CLOCK_ORDER:
            chain = [
                ("source_available_at", src_av),
                ("validated_at", val),
                ("available_at", av),
            ]
            for name, bounds in chain:
                if bounds is None or bounds[1] is None:
                    member_block.append(mid + "." + name + " clock unknown")
            if published is None or published[1] is None:
                member_block.append(mid + ".published_at clock unknown")
            ends = [b[1] for b in (src_av, val, av) if b and b[1]]
            starts = [b[0] for b in (src_av, val, av) if b and b[0]]
            if len(ends) == 3 and not (ends[0] <= ends[1] <= ends[2]):
                member_block.append(
                    mid + " clock bounds out of order "
                    "(source<=validated<=available violated)"
                )
            if (
                published
                and published[1] is not None
                and av
                and av[1] is not None
                and not published[1] <= av[1]
            ):
                member_block.append(mid + " available_at precedes published_at")
            if (
                decision_cutoff is not None
                and av
                and av[1] is not None
                and av[1] > decision_cutoff
            ):
                member_block.append(mid + " available_at end exceeds decision_cutoff")
            elif (
                starts
                and starts[-1] is not None
                and decision_cutoff is not None
                and starts[-1] > decision_cutoff
            ):
                member_block.append(mid + " available_at start exceeds decision_cutoff")
        if state != "PRESENT" and required_member:
            member_block.append(mid + " state " + repr(state) + " is not PRESENT")
        if required_member and raw.get("unavailable_reason"):
            member_block.append(mid + " unavailable: " + str(raw["unavailable_reason"]))
        blocked.extend(member_block)
        members.append(
            MemberReceipt(
                member_id=mid,
                required=required_member,
                state=state,
                sha256=str(raw.get("sha256") or ""),
                source_version=raw.get("source_version"),
                source_available_at=(
                    None if src_av is None else (src_av[0].isoformat() if src_av[0] else None),
                    None if src_av is None else (src_av[1].isoformat() if src_av[1] else None),
                ),
                validated_at=(
                    None if val is None else (val[0].isoformat() if val[0] else None),
                    None if val is None else (val[1].isoformat() if val[1] else None),
                ),
                available_at=(
                    None if av is None else (av[0].isoformat() if av[0] else None),
                    None if av is None else (av[1].isoformat() if av[1] else None),
                ),
                unavailable_reason=raw.get("unavailable_reason"),
                received_at=received_at,
                first_read_at=first_read_at,
                verified_at=verified_at,
                p12_recomputed_sha256=recomputed_sha,
                clock_note="; ".join(member_block + clock_notes) or None,
                path=str(member_rel) if member_rel else None,
                size_bytes=(
                    int(raw["size_bytes"])
                    if isinstance(raw.get("size_bytes"), int)
                    and not isinstance(raw.get("size_bytes"), bool)
                    else None
                ),
            )
        )

    # Issue #722 r3-4: the old TEST_ONLY pass-through is removed - the
    # evidence_grade still labels the read for the receipt, but disposition
    # no longer lets unblocked-but-synthetic evidence claim a distinct
    # release path; every unblocked read lands on the consumer-review
    # disposition.
    disposition = (
        DISPOSITION_INPUT_OR_CLOCK_BLOCKED
        if blocked
        else DISPOSITION_CLOCKS_COMPLETE
    )
    return SidecarRead(
        schema=SIDECAR_SCHEMA,
        event=event,
        market_date=str(binding.get("market_date") or ""),
        delivery_id=str(binding.get("delivery_id") or ""),
        consumer_id=str(binding.get("consumer_id") or ""),
        evidence_grade=evidence_grade,
        disposition=disposition,
        record_id=str(payload.get("record_id") or _record_identity(payload)),
        purpose_id=str(binding.get("purpose_id") or "") or None,
        descriptor=(
            dict(descriptor_node) if isinstance(descriptor_node, dict) else None
        ),
        manifest=(
            dict(manifest_node) if isinstance(manifest_node, dict) else None
        ),
        covered_inventory_sha256=(
            publication_node.get("covered_inventory_sha256")
            if isinstance(publication_node.get("covered_inventory_sha256"), str)
            else None
        ),
        record_file_sha256=record_file_sha256,
        published_at=(
            None if published is None else (published[0].isoformat() if published[0] else None),
            None if published is None else (published[1].isoformat() if published[1] else None),
        ),
        members=tuple(members),
        blocked_reasons=tuple(blocked),
    )


@dataclass(frozen=True)
class MemberRootBinding:
    '''The member payload root a sidecar record binds through its declared
    Core descriptor/manifest, verified against the qualified input.

    Round h1-sidecar-wiring-dev1-succ6-r1 / addendum A1 clause 2: resolved
    members must live inside the actual member root fixed by the same
    qualified-T Core descriptor+manifest, that root must belong to the
    entitled Core root, and every member must re-verify against the same
    version id/path/SHA/size.  The metadata store root keeps its store
    role and is never treated as the member payload root.'''

    member_root: Path
    manifest_path: Path
    manifest_sha256: str
    member_rows: dict


def _uri_path(uri: Any) -> Path | None:
    '''Resolve a file:// or plain absolute URI to a local Path, or None.'''
    if not isinstance(uri, str) or not uri:
        return None
    text = uri
    if text.startswith("file://"):
        text = text[len("file://"):]
    if not text.startswith("/"):
        return None
    return Path(text)


def validate_member_root_binding(
    sidecar_path: Path,
    *,
    entitled_core_root: Path,
    qualified_manifest_sha256: str,
    layout: str,
) -> MemberRootBinding | None:
    '''Bind one resolved sidecar record's member payload root (read-only).

    Reads only the record file and the manifest it declares.  Fails closed
    (SidecarError) when the declared manifest cannot be resolved, its bytes
    do not hash to the declared sha256, the sha does not match the
    qualified input the job actually consumes (same-batch binding), the
    derived member root escapes the entitled Core root, or any member
    row's id/path/sha256/size_bytes does not re-verify against the same
    manifest's own file rows.  For the frozen v1 layout an unresolvable
    synthetic manifest reference falls back to the metadata root legacy
    behaviour (the v1 fixture layout predates this binding); every
    resolvable manifest and every R2-layout record is strictly bound.'''

    try:
        raw_bytes = Path(sidecar_path).read_bytes()
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SidecarError(
            "member-root binding cannot read the sidecar record: " + str(exc)
        ) from exc
    if isinstance(payload, dict) and payload.get("schema") == ENVELOPE_SCHEMA:
        record, _verification, _esha, _canon = inspect_envelope_bytes(
            raw_bytes, str(sidecar_path)
        )
        payload = record
    if not isinstance(payload, dict):
        raise SidecarError("member-root binding: sidecar record is not an object")
    source = payload.get("source")
    if not isinstance(source, dict):
        raise SidecarError("member-root binding: record carries no source block")
    manifest_ref = source.get("manifest")
    if not isinstance(manifest_ref, dict):
        raise SidecarError("member-root binding: record carries no source.manifest reference")
    manifest_path = _uri_path(manifest_ref.get("uri"))
    declared_sha = manifest_ref.get("sha256")
    if manifest_path is None or not manifest_path.is_file():
        if layout == "v1_root":
            # Frozen v1 synthetic fixtures bind no real manifest; keep the
            # legacy metadata-root member resolution for exactly that case.
            return None
        raise SidecarError(
            "member-root binding: the declared manifest "
            + repr(manifest_ref.get("uri")) + " is not a resolvable local "
            "file; an R2-layout record must bind its real member root"
        )
    actual_sha = "sha256:" + hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    if isinstance(declared_sha, str) and declared_sha and declared_sha != actual_sha:
        raise SidecarError(
            "member-root binding: declared manifest sha256 differs from the "
            "recomputed digest of " + str(manifest_path)
        )
    if actual_sha != qualified_manifest_sha256:
        raise SidecarError(
            "member-root binding: the sidecar binds manifest sha "
            + actual_sha + " but the qualified input consumed by this run "
            "carries " + qualified_manifest_sha256
            + "; the sidecar no longer attests the exact same-batch input "
            "version and the resolution is fail-closed"
        )
    member_root = manifest_path.parent
    entitled = Path(entitled_core_root).resolve()
    resolved_root = member_root.resolve()
    if resolved_root != entitled:
        raise SidecarError(
            "member-root binding: the member payload root "
            + str(resolved_root) + " escapes the entitled Core root "
            + str(entitled) + "; the metadata store root keeps its store "
            "role and members must live inside the qualified Core package"
        )
    try:
        manifest = json.loads(manifest_path.read_bytes().decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SidecarError(
            "member-root binding: manifest unreadable or malformed: " + str(exc)
        ) from exc
    if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), list):
        raise SidecarError(
            "member-root binding: manifest carries no files inventory"
        )
    rows = {}
    for row in manifest["files"]:
        if isinstance(row, dict) and isinstance(row.get("path"), str):
            rows[row["path"]] = row
    for member in payload.get("members") or []:
        if not isinstance(member, dict):
            continue
        rel = member.get("path")
        mid = str(member.get("id") or "?")
        if not isinstance(rel, str) or not rel:
            raise SidecarError(
                "member-root binding: member " + mid + " carries no relative path"
            )
        row = rows.get(rel)
        if row is None:
            raise SidecarError(
                "member-root binding: member " + mid + " path " + rel
                + " is absent from the bound manifest inventory"
            )
        for field, key in (("sha256", "sha256"), ("size_bytes", "size_bytes")):
            declared = member.get(field)
            actual = row.get(key)
            if declared is not None and actual is not None and declared != actual:
                raise SidecarError(
                    "member-root binding: member " + mid + " " + field
                    + " " + repr(declared) + " does not match the bound "
                    "manifest inventory value " + repr(actual)
                )
    return MemberRootBinding(
        member_root=resolved_root,
        manifest_path=manifest_path,
        manifest_sha256=actual_sha,
        member_rows=rows,
    )


@dataclass(frozen=True)
class ResolvedSidecar:
    '''The one sidecar record the product root bound for a day and purpose.

    ``path`` is the record file actually selected; ``member_files_root`` is
    the root its member paths resolve against (the product root itself - the
    v1 layout declares member paths relative to the product root, and
    read_sidecar still strips leading fixtures/synthetic segments before the
    path-escape check).  ``diagnostics`` carries only factual scan counts so
    the run receipt can show what the resolution actually matched.'''

    path: Path
    member_files_root: Path
    record_id: str
    event: str
    record_file_sha256: str
    diagnostics: dict[str, Any]


def _canonical_json_bytes(payload: dict) -> bytes:
    return json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def _verification_check(verification: Any, where: str) -> dict:
    '''Validate one stored verification receipt shape (read-only).

    Mirrors the pinned R2 InputVerification field contract (exact field set,
    sha256-prefixed digests, parseable tz-aware start/end with start <= end).
    P12 validates the shape only - the verification's own producer trust is
    P10's qualification domain, never promoted here.'''
    if not isinstance(verification, dict):
        raise SidecarError(where + " verification is not an object")
    keys = set(verification.keys())
    if keys != set(VERIFICATION_FIELDS):
        raise SidecarError(
            where + " verification fields are not exactly "
            + repr(sorted(VERIFICATION_FIELDS)) + " (got "
            + repr(sorted(keys)) + ")"
        )
    for sha_key in ("input_identity", "sha256"):
        value = verification.get(sha_key)
        if not (
            isinstance(value, str)
            and value.startswith("sha256:")
            and len(value) == len("sha256:") + 64
            and all(c in "0123456789abcdef" for c in value[7:])
        ):
            raise SidecarError(
                where + " verification " + sha_key + " is not a sha256:<64-hex> digest"
            )
    if not isinstance(verification.get("evidence_id"), str) or not verification["evidence_id"].strip():
        raise SidecarError(where + " verification evidence_id is not a non-empty string")
    if not isinstance(verification.get("uri"), str) or not verification["uri"].strip():
        raise SidecarError(where + " verification uri is not a non-empty string")
    start = _parse_ts(verification.get("start"))
    end = _parse_ts(verification.get("end"))
    if start is None or end is None:
        raise SidecarError(
            where + " verification start/end are not tz-aware ISO timestamps"
        )
    if start > end:
        raise SidecarError(where + " verification clock is reversed")
    return dict(verification)


def inspect_envelope_bytes(raw_bytes: bytes, where: str) -> tuple[dict, dict, str, str]:
    '''Validate one R2 verified-event envelope read-only; return
    (record, verification, envelope_file_sha256, record_canonical_sha256).

    Mirrors the pinned R2 tree's envelope contract (commit 205463f5): exact
    top-level keys schema/record/verification, the envelope schema string,
    a dict record whose record_id self-proves (canonical digest of the
    record with the record_id field removed) and a verification receipt
    whose shape validates.  The original event's canonical digest and the
    envelope FILE digest are kept separately - never one in place of the
    other.  Pure read-only validation: no writes, no storage initialization,
    no SidecarStore machinery.'''
    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SidecarError(where + " envelope unreadable or malformed: " + str(exc)) from exc
    if not isinstance(payload, dict):
        raise SidecarError(where + " envelope is not a JSON object")
    if set(payload.keys()) != {"schema", "record", "verification"}:
        raise SidecarError(
            where + " envelope keys are not exactly schema/record/verification"
        )
    if payload.get("schema") != ENVELOPE_SCHEMA:
        raise SidecarError(
            where + " envelope schema " + repr(payload.get("schema"))
            + " is not " + repr(ENVELOPE_SCHEMA)
        )
    record = payload.get("record")
    if not isinstance(record, dict):
        raise SidecarError(where + " envelope record is not an object")
    verification = _verification_check(payload.get("verification"), where)
    declared = record.get("record_id")
    if not isinstance(declared, str) or not declared.startswith("sha256:"):
        raise SidecarError(where + " record_id is missing or not a sha256 digest")
    computed = _record_identity(record)
    if declared != computed:
        raise SidecarError(
            where + " record_id does not self-prove: declared " + declared
            + " != recomputed " + computed
        )
    envelope_sha = "sha256:" + hashlib.sha256(raw_bytes).hexdigest()
    return record, verification, envelope_sha, computed


def _clock_interval(node: Any) -> tuple[datetime, datetime] | None:
    '''Parse a {start, end} clock into aware datetimes, or None.'''
    if not isinstance(node, dict):
        return None
    start = _parse_ts(node.get("start"))
    end = _parse_ts(node.get("end"))
    if start is None or end is None:
        return None
    return (start, end)


def _visibility_as_of(record: dict, at: datetime) -> str:
    '''One record's channel-visibility verdict as of the consumer cutoff.

    Along the R2 select_as_of semantics (independently re-implemented):
    a record whose publication could not have committed before its own
    published_at lower bound is "not_yet"; a record whose consumer-channel
    visible interval END is at or before the cutoff is "visible"; an
    interval the cutoff falls inside is "crossing" (ambiguous - never
    resolved by guessing); missing or unparseable visibility evidence is
    "unknown".  Records of the frozen v1 layout carry no event-level
    visible_at: their visibility derives from the hard members'
    consumer_channel_visible (available_at) clocks, the only visibility
    evidence the v1 layout carries.'''
    published = _clock_interval((record.get("publication") or {}).get("published_at"))
    if published is not None and published[0] > at:
        return "not_yet"
    publication = record.get("publication") or {}
    if "visible_at" in publication:
        # An R2-layout record: the event-level consumer-channel visibility
        # is the authoritative evidence; a null is genuinely unknown, never
        # rescued by the member clocks.
        visible = _clock_interval(publication.get("visible_at"))
        if visible is None:
            return "unknown"
        if visible[0] <= at < visible[1]:
            return "crossing"
        if visible[1] <= at:
            return "visible"
        return "not_yet"
    # v1-layout fallback (no visible_at key at all): derive visibility from
    # the members' own consumer_channel_visible (available_at) clocks - the
    # only visibility evidence the frozen v1 layout carries.
    ends: list[datetime] = []
    saw_clock = False
    for member in record.get("members") or []:
        if not isinstance(member, dict) or not member.get("required"):
            continue
        clock = _clock_interval(member.get("available_at"))
        if clock is None:
            return "unknown"
        saw_clock = True
        ends.append(clock[1])
    if saw_clock and ends and max(ends) <= at:
        return "visible"
    return "unknown" if not saw_clock else "not_yet"


def _linearize_chain(
    candidates: dict,
    *,
    market_date: str,
    purpose_id: str,
) -> list:
    '''Order one same-day same-purpose candidate set as one append chain.

    The successor walk is the chain's topological truth: exactly one root
    (no predecessor), every non-root naming the previous link, no forks, no
    cycles, no orphans.  Returns chain ordered oldest-first.'''
    successor = {}
    roots = []
    for key, entry in candidates.items():
        previous = entry["previous_record_id"]
        if previous:
            if previous not in candidates:
                raise SidecarError(
                    "sidecar chain for " + str(market_date) + " purpose "
                    + str(purpose_id) + " is broken: record " + key
                    + " names a previous_record_id absent from the store ("
                    + str(previous) + "); a missing-predecessor revision is "
                    "a fail-closed resolution"
                )
            if previous in successor:
                raise SidecarError(
                    "sidecar revision chain for " + str(market_date) + " purpose "
                    + str(purpose_id) + " has no unique terminal record: two "
                    "records both name " + str(previous) + " as their "
                    "predecessor; a fork is a fail-closed resolution"
                )
            successor[previous] = key
        else:
            roots.append(key)
    terminals = [key for key in candidates if key not in successor.values()]
    if len(terminals) != 1 or len(roots) != 1:
        terminal_ids = sorted(terminals)
        raise SidecarError(
            "sidecar revision chain for " + str(market_date) + " purpose "
            + str(purpose_id) + " has no unique terminal record ("
            + str(len(terminals)) + " terminals"
            + (": " + "; ".join(terminal_ids) if terminal_ids else "")
            + "); a missing-predecessor publish, a fork or a cycle is a "
            "fail-closed resolution"
        )
    chain = []
    seen = set()
    key = roots[0]
    while key is not None:
        if key in seen:
            raise SidecarError(
                "sidecar revision chain for " + str(market_date) + " purpose "
                + str(purpose_id) + " cycles back onto " + key
                + "; a cycle is a fail-closed resolution"
            )
        seen.add(key)
        chain.append(key)
        key = successor.get(key)
    if len(chain) != len(candidates):
        raise SidecarError(
            "sidecar revision chain for " + str(market_date) + " purpose "
            + str(purpose_id) + " has no unique terminal record: "
            + str(len(candidates) - len(chain))
            + " record(s) never join the chain (orphan or second root); "
            "a missing-predecessor publish, a fork or a cycle is a "
            "fail-closed resolution"
        )
    return chain


def resolve_sidecar_record(
    sidecar_root: Path,
    *,
    market_date: str,
    purpose_id: str,
    decision_cutoff: datetime | None = None,
) -> ResolvedSidecar:
    '''Resolve the same-day, same-purpose sidecar record from a product root.

    Two append-only layouts are admitted, never mixed:

    * frozen contract v1 layout: append-only raw v1 sidecar records as the
      root top-level .json files;
    * R2 verified-store layout: the root records/ directory of
      NNNNNNNN-<record_id hex>.json verified-event envelopes (schema
      quanthus.p10.sidecar-verified-event-envelope.v1), read purely
      read-only - no SidecarStore, no lock path, nothing created or written
      inside the product root (round h1-sidecar-wiring-dev1-succ6-r1 /
      addendum A1).

    The R2 envelope scan validates, per file: strict ordinal filename
    (NNNNNNNN-<hex64>.json), ordinal continuity from 00000001 without gaps,
    exact envelope keys/schema, a parseable complete verification receipt,
    record_id self-proof (canonical digest with the field removed) agreeing
    with the filename tail, and the original-event canonical digest plus
    the envelope FILE digest kept separately.  Same-day predecessor links
    must form one chain whose ordinal order agrees with the topology.

    When decision_cutoff is supplied (the job always passes the configured
    consumer cutoff), selection follows the chain state visible AS OF the
    cutoff: a REVISE/WITHDRAW that only became visible after the cutoff
    never replaces the in-cutoff version; the last version visible at the
    cutoff is selected; a chain whose selected version is a WITHDRAW is
    refused (WITHDRAWN_VERSION); visibility unknown, unparseable or
    crossing the cutoff fails closed.  With no cutoff the legacy
    chain-terminal selection is preserved.

    Fail-closed cases (never silently skipped): the root is missing or not
    a directory; any scanned file is unreadable or malformed; a records/
    entry violates the envelope contract; v1 records mix with a records/
    store; zero records match the day+purpose; the chain is broken, forked,
    cyclic or contradicted by ordinals; two records share one record_id
    with different payloads.  Files that parse but are not sidecar content,
    and valid records for other dates, are legitimate product content and
    are skipped with their counts recorded.'''

    import re as _re

    root = Path(sidecar_root)
    if not root.is_dir():
        raise SidecarError(
            "sidecar root missing or not a directory: " + str(root)
        )
    scanned = 0
    skipped_non_sidecar = 0
    skipped_other_date = 0
    skipped_other_purpose = 0
    # candidates key: record_id -> entry dict
    candidates: dict[str, dict] = {}

    # ---- scan the top level for frozen contract v1 records ---------------
    try:
        entries = sorted(root.glob("*.json"))
    except OSError as exc:
        raise SidecarError(
            "sidecar root unreadable: " + str(exc)
        ) from exc
    v1_sidecar_files = 0
    for entry in entries:
        try:
            raw_bytes = entry.read_bytes()
            payload = json.loads(raw_bytes.decode("utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise SidecarError(
                "sidecar root entry unreadable or malformed: "
                + entry.name + ": " + str(exc)
            ) from exc
        scanned += 1
        if not isinstance(payload, dict) or payload.get("schema") != SIDECAR_SCHEMA:
            skipped_non_sidecar += 1
            continue
        v1_sidecar_files += 1
        binding = payload.get("binding")
        if not isinstance(binding, dict):
            raise SidecarError(
                "sidecar record " + entry.name + " binding is not an object"
            )
        if str(binding.get("market_date") or "") != str(market_date):
            skipped_other_date += 1
            continue
        if str(binding.get("purpose_id") or "") != str(purpose_id):
            skipped_other_purpose += 1
            continue
        record_id = str(payload.get("record_id") or _record_identity(payload))
        file_sha = "sha256:" + hashlib.sha256(raw_bytes).hexdigest()
        revision = payload.get("revision")
        if not isinstance(revision, dict):
            raise SidecarError(
                "sidecar record " + entry.name + " revision is not an object"
            )
        existing = candidates.get(record_id)
        if existing is not None:
            # Two files carrying one record_id: identical payloads are one
            # logical append-only event duplicated in the scan and collapse;
            # differing payloads are a forgery/fork signal and fail closed.
            if _canonical_json_bytes(existing["record"]) != _canonical_json_bytes(payload):
                raise SidecarError(
                    "sidecar root carries two different payloads under one "
                    "record_id " + record_id + ": "
                    + existing["path"].name + " and " + entry.name
                )
            continue
        candidates[record_id] = {
            "path": entry,
            "record": payload,
            "file_sha256": file_sha,
            "record_canonical_sha256": record_id,
            "previous_record_id": revision.get("previous_record_id"),
            "ordinal": None,
            "verification": None,
            "layout": "v1_root",
        }


    # ---- scan the R2 verified records/ store, purely read-only -----------
    records_dir = root / "records"
    r2_files = []
    if records_dir.exists() or records_dir.is_symlink():
        if records_dir.is_symlink():
            raise SidecarError(
                "records/ is a symlink; the verified-store layout requires a "
                "real directory and the resolution is fail-closed"
            )
        if not records_dir.is_dir():
            raise SidecarError(
                "records/ exists but is not a directory; the resolution is fail-closed"
            )
        try:
            store_entries = sorted(records_dir.iterdir())
        except OSError as exc:
            raise SidecarError(
                "records/ unreadable: " + str(exc)
            ) from exc
        name_re = _re.compile(r"^([0-9]{8})-([0-9a-f]{64})\.json$")
        for entry in store_entries:
            if entry.name.startswith(".pending-"):
                # A publisher's transient write artifact is invisible to the
                # consumer scan, mirroring the store's own skip rule.
                continue
            if entry.is_symlink():
                raise SidecarError(
                    "records/ entry " + entry.name + " is a symlink; the "
                    "verified-store layout admits real files only"
                )
            if not entry.is_file():
                raise SidecarError(
                    "records/ entry " + entry.name + " is not a regular file; "
                    "the verified-store layout admits ordinal envelope files only"
                )
            match = name_re.match(entry.name)
            if match is None:
                raise SidecarError(
                    "records/ entry " + entry.name + " does not match the "
                    "ordinal envelope name NNNNNNNN-<64-hex>.json; the "
                    "verified-store layout is fail-closed on unexpected files"
                )
            r2_files.append((int(match.group(1)), match.group(2), entry))
        ordinals = sorted(item[0] for item in r2_files)
        if ordinals and ordinals != list(range(1, len(ordinals) + 1)):
            raise SidecarError(
                "records/ ordinal sequence has a gap or does not start at "
                "00000001 (got ordinals " + ",".join(f"{o:08d}" for o in ordinals)
                + "); the append sequence no longer self-proves and the "
                "resolution is fail-closed"
            )
        for ordinal, hex_tail, entry in r2_files:
            try:
                raw_bytes = entry.read_bytes()
            except OSError as exc:
                raise SidecarError(
                    "records/ envelope unreadable: " + entry.name + ": " + str(exc)
                ) from exc
            record, verification, envelope_sha, record_canonical = inspect_envelope_bytes(
                raw_bytes, entry.name
            )
            record_id = str(record.get("record_id"))
            if not record_id.startswith("sha256:") or record_id[7:] != hex_tail:
                raise SidecarError(
                    "records/ envelope " + entry.name + " filename tail does not "
                    "agree with its record_id " + record_id + "; the filename "
                    "no longer self-proves the event identity"
                )
            binding = record.get("binding")
            if not isinstance(binding, dict):
                raise SidecarError(
                    "records/ envelope " + entry.name + " record binding is not an object"
                )
            scanned += 1
            if str(binding.get("market_date") or "") != str(market_date):
                skipped_other_date += 1
                continue
            if str(binding.get("purpose_id") or "") != str(purpose_id):
                skipped_other_purpose += 1
                continue
            revision = record.get("revision")
            if not isinstance(revision, dict):
                raise SidecarError(
                    "records/ envelope " + entry.name + " revision is not an object"
                )
            existing = candidates.get(record_id)
            if existing is not None:
                if _canonical_json_bytes(existing["record"]) != _canonical_json_bytes(record):
                    raise SidecarError(
                        "sidecar root carries two different payloads under one "
                        "record_id " + record_id + ": "
                        + existing["path"].name + " and " + entry.name
                    )
                continue
            candidates[record_id] = {
                "path": entry,
                "record": record,
                "file_sha256": envelope_sha,
                "record_canonical_sha256": record_canonical,
                "previous_record_id": revision.get("previous_record_id"),
                "ordinal": ordinal,
                "verification": verification,
                "layout": "r2_records",
            }

    if r2_files and v1_sidecar_files:
        raise SidecarError(
            "sidecar root mixes frozen v1 top-level records with an R2 "
            "records/ verified store (" + str(v1_sidecar_files) + " v1 file(s) + "
            + str(len(r2_files)) + " envelope(s)); a mixed layout is ambiguous "
            "and fails closed"
        )
    layout = "r2_records" if r2_files else "v1_root"

    diagnostics = {
        "root": str(root),
        "layout": layout,
        "market_date": str(market_date),
        "purpose_id": str(purpose_id),
        "scanned_json_files": scanned,
        "skipped_non_sidecar": skipped_non_sidecar,
        "skipped_other_market_date": skipped_other_date,
        "skipped_other_purpose": skipped_other_purpose,
        "same_day_purpose_records": len(candidates),
        "records_store_envelopes": len(r2_files),
        "read_only_scan": True,
    }
    if not candidates:
        raise SidecarError(
            "no sidecar record in " + str(root) + " binds market_date "
            + str(market_date) + " purpose " + str(purpose_id)
        )

    chain_keys = _linearize_chain(
        candidates,
        market_date=market_date,
        purpose_id=purpose_id,
    )
    chain = [candidates[key] for key in chain_keys]
    if layout == "r2_records":
        ordinals_in_chain = [entry["ordinal"] for entry in chain]
        if ordinals_in_chain != sorted(ordinals_in_chain):
            raise SidecarError(
                "records/ ordinal order contradicts the predecessor chain "
                "for " + str(market_date) + " purpose " + str(purpose_id)
                + "; the append sequence no longer self-proves and the "
                "resolution is fail-closed"
            )

    selected = chain[-1]
    selection: dict[str, Any] = {
        "as_of_cutoff": decision_cutoff.isoformat() if decision_cutoff is not None else None,
        "rule": "chain_terminal_no_cutoff",
        "basis": None,
    }
    if decision_cutoff is not None:
        at = decision_cutoff
        if at.tzinfo is None:
            raise SidecarError(
                "decision_cutoff for sidecar as-of selection must carry a timezone"
            )
        blocked_verdicts = []
        last_visible = None
        verdicts = []
        for entry in chain:
            verdict = _visibility_as_of(entry["record"], at)
            verdicts.append({
                "record_id": str(entry["record"].get("record_id")),
                "event": str(entry["record"].get("event") or ""),
                "verdict": verdict,
            })
            if verdict in ("crossing", "unknown"):
                blocked_verdicts.append(verdict)
            elif verdict == "visible":
                last_visible = entry
        # A single-record chain carries no selection ambiguity: when its
        # only version's visibility cannot be proven (typically a v1-layout
        # member clock missing), the resolution selects it so read_sidecar
        # blocks the day with the full member-level forensic detail instead
        # of dropping the evidence.  In a multi-record chain the same gap
        # is genuine selection ambiguity - an unknown-visibility revision
        # may or may not supersede the visible publish - and fails closed.
        if (
            blocked_verdicts
            and len(chain) == 1
            and "crossing" not in blocked_verdicts
        ):
            blocked_verdicts = []
            last_visible = chain[0]
            selection_note = "single_record_unknown_visibility_deferred_to_read"
        else:
            selection_note = None
        if blocked_verdicts:
            raise SidecarError(
                "sidecar chain for " + str(market_date) + " purpose "
                + str(purpose_id) + " carries a record whose channel "
                "visibility is " + "+".join(sorted(set(blocked_verdicts)))
                + " as of cutoff " + at.isoformat()
                + "; ambiguous visibility is fail-closed per contract v1"
            )
        if last_visible is None:
            raise SidecarError(
                "no sidecar version of " + str(market_date) + " purpose "
                + str(purpose_id) + " was channel-visible as of cutoff "
                + at.isoformat() + "; NO_VISIBLE_VERSION is fail-closed"
            )
        selected = last_visible
        if str(selected["record"].get("event") or "") == "WITHDRAW":
            raise SidecarError(
                "the sidecar version visible at cutoff " + at.isoformat()
                + " for " + str(market_date) + " purpose " + str(purpose_id)
                + " is a whole-version WITHDRAW (WITHDRAWN_VERSION); "
                "per contract v1 a withdrawn version is refused and never "
                "replaced with a same-day advice"
            )
        selection = {
            "as_of_cutoff": at.isoformat(),
            "rule": "last_visible_before_cutoff",
            "basis": (
                "event publication.visible_at interval end at-or-before "
                "cutoff, else hard members' consumer_channel_visible "
                "(available_at) end at-or-before cutoff"
            ),
            "visibility_verdicts": verdicts,
            "selected_record_ordinal": selected["ordinal"],
        }
        if selection_note is not None:
            selection["note"] = selection_note

    diagnostics["selection"] = selection
    diagnostics["selected_envelope_file_sha256"] = selected["file_sha256"]
    diagnostics["selected_record_canonical_sha256"] = selected["record_canonical_sha256"]
    return ResolvedSidecar(
        path=selected["path"],
        member_files_root=root,
        record_id=str(selected["record"].get("record_id")),
        event=str(selected["record"].get("event") or ""),
        record_file_sha256=selected["file_sha256"],
        diagnostics=diagnostics,
    )
