"""Pinned source members for the bounded history reader (issue #749).

Every member the reader may open is declared in the frozen P10 H1
mapping package (BASE-MEMBERS.json for the parent Base,
DAILY-MEMBERS.json for the 2026-11 daily increments).  The reader
resolves a member against these maps, re-hashes its bytes, and refuses
an unmapped or mismatched path - it never guesses a location.

Members carry a member_id (the package-relative member path) so the
same id is used in the raw_history source_members[] list and in each
calendar/listing row's source_member_id back-reference.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from quanthus.p12_history.clocks import VerificationClock, iso

BASE_ROOT = Path(
    "/srv/quanthus-base22-data/build/base25-20261031/work/"
    "paired-base251-adce892e-a1/published/DWD"
)
BASE_PACKAGE_ID = "standard-base-2.5.1-8cd966be87fc"
BASE_VERSION = "2.5.1"
BASE_MANIFEST_SHA256 = (
    "sha256:8cd966be87fce02168c54e77c23e05f491c4afb204c4cbace42a2024eee1cdef"
)
BASE_BUSINESS_THROUGH = "2026-10-31"
# Members are addressed payload/<table>/... under the published DWD root.
BASE_PACKAGE_ROOT = BASE_ROOT

H1_BASE_MEMBERS = Path(
    "/Users/william/Documents/Codex/2026-11-24/"
    "quanthus-p10-h1-history-supply/v1/BASE-MEMBERS.json"
)
H1_DAILY_MEMBERS = Path(
    "/Users/william/Documents/Codex/2026-11-24/"
    "quanthus-p10-h1-history-supply/v1/DAILY-MEMBERS.json"
)

# P1 factor-PIT visibility exception ledger (audit 749-05): the 4,173-row
# ODS member the P1 conditional acceptance preserved as fail-closed.  It
# is NOT a dwd_quality_exception row - a separate canonical ledger that the
# reader projects per security + dependency window with the original keys.
P1_EXCEPTION_MEMBER = Path(
    "/srv/quanthus-base22-data/build/base25-20261031/work/"
    "paired-base251-adce892e-a1/published/ODS/members/base-ods/"
    "payload/canonical/ref_adjustment_factor_pit_exceptions.parquet"
)
# Real P10 daily-cycle publisher kinds (daily_base24_cycle.KIND /
# daily-core manifest kind).  The four-chain layer-3 association binds the
# DATES index shape (kind + dates[day] entries) and the core manifest kind
# to these versioned identities, never to an invented root market_date.
DATES_INDEX_KIND = "cn02_base24_daily_cycle_v1"
CORE_MANIFEST_KIND = "cn01_daily_core_dwd_increment"
STANDARD_MANIFEST_KIND = "quanthus_daily_1d5m_v1"

# Round f1-read-compat-dev1-succ6-r1 (ruling aaf507ec): the byte-verified
# Base 2.5.1 manifest carries NO top-level package_id - its native identity
# is the kind + version + content_digest + business_through contract.  The
# probe admits exactly this proven contract (kind literal exact, version
# scoped to the proven 2.5.1, content_digest in the versioned sha256:hex
# 71-character shape, business_through non-blank) as the alternative
# satisfaction of the base-manifest identity requirement.  Everything else
# keeps the original package_id semantics byte-identically - the compat is
# strictly additive and narrower-is-safer (宁严勿宽).
NATIVE_BASE_BUNDLE_KIND = "quanthus_dwd_base_bundle_v1"
NATIVE_BASE_BUNDLE_VERSION = "2.5.1"
# P10 identity-association confirmation (owner-return sha256 41740bc0,
# same round absorbed at the replay-side safe point): the proven release's
# exact pin values.  content_digest and materialization_sha256 are bound
# EXACTLY (宁严勿宽: a newer or foreign native bundle is refused pending
# re-verification - the correct behavior); scan_identity is digest-shape
# validated only because it is verifiable only against the DWD native
# pair-audit proof chain, not independently from the manifest (P10 BM-G2:
# helper-via-audit binding, not a defect).  business_through pins the
# proven range exactly.
NATIVE_BASE_BUNDLE_CONTENT_DIGEST = (
    "sha256:1d0e4bd5fbf40bf2876883faf82b98fd81e95a93a82b9d23d248759a38b3f692"
)
NATIVE_BASE_BUNDLE_MATERIALIZATION_SHA256 = (
    "sha256:f93e001c666367113d6e0e6aa1150e247b4d477edc2284e908fd092f57bd1514"
)
NATIVE_BASE_BUNDLE_BUSINESS_THROUGH = "2026-10-31"
STANDARD_SOURCE_CONTRACT = "p10-standard-calendar-day-delivery-v1"

P1_EXCEPTION_SHA256 = (
    "sha256:9a2158a55e7e351049f242e66b21a01e96d3cf2af55e7517c0aa4bf507577be2"
)


def sha256_file(path: Path) -> str:
    d = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            d.update(chunk)
    return "sha256:" + d.hexdigest()


def _canonical(value) -> bytes:
    """The producer's canonical JSON serialization (base_build_inputs.
    canonical): sorted keys, tight separators, ASCII, NaN refused - the
    exact bytes a real P10 publisher hashes for content_digest."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False).encode("ascii")


def _content_identity(content) -> str:
    """sha256:<hex> of the producer-canonical content bytes - identical to
    base_build_inputs.identity used by standard_daily.inspect."""
    return "sha256:" + hashlib.sha256(_canonical(content)).hexdigest()


@dataclass(frozen=True)
class ResolvedMember:
    """One named source member, resolved to an absolute path + pinned sha.

    member_id is the package-relative member path, used both as the
    raw_history source_members[] key and as calendar/listing rows'
    source_member_id back-reference.
    """

    member_id: str  # package-relative member path
    package_id: str
    version: str
    abs_path: Path
    sha256: str
    size_bytes: int
    readability: str
    package_kind: str  # "base" | "daily-core"
    market_date: str | None = None  # daily-core only
    # P10 daily-channel ruling (audit 749 R4 second segment): a P10
    # calendar-map daily partition and the formal daily-core package's
    # dwd_trading_calendar member are TWO logical aliases of the SAME
    # physical member when their sha256 match.  "alias_of" carries the
    # formal member's package_key so the reader merges both aliases into
    # one Daily identity under a single channel-admission judgement
    # instead of letting the P10 alias bypass the formal gate with a
    # base clock.
    alias_of: str | None = None
    alias_abs_path: str | None = None


@dataclass(frozen=True)
class DailyCorePackage:
    """A pinned 2026-11 daily-core package for one OPEN market date."""

    market_date: str
    package_id: str
    manifest_path: Path
    manifest_sha256: str
    members: tuple[ResolvedMember, ...]


class SourceMap:
    """Resolve pinned members from the frozen H1 mapping package."""

    def __init__(
        self,
        base_members_path: Path = H1_BASE_MEMBERS,
        daily_members_path: Path = H1_DAILY_MEMBERS,
        base_package_root: Path = BASE_PACKAGE_ROOT,
        calendar_members_path: Path | None = None,
    ) -> None:
        self.base_package_root = Path(base_package_root)
        self._base_doc = json.loads(Path(base_members_path).read_text())
        self._daily_doc = json.loads(Path(daily_members_path).read_text())
        self._base_tables = self._base_doc.get("tables") or {}
        self._daily_entries = self._daily_doc.get("entries") or {}
        # Optional P10 full-history calendar map (history-calendar-*).
        # When present it OVERRIDES the Base table's calendar members so
        # the reader can prove listing age back to 1990 (the H1 map only
        # pins the 2026 partition).  Format: {"base":[{path,sha256,...}],
        # "daily":[{path,sha256,...}]} with absolute member paths.
        self._calendar_members = None
        if calendar_members_path is not None:
            doc = json.loads(Path(calendar_members_path).read_text())
            self._calendar_members = (
                doc.get("base") or [],
                doc.get("daily") or doc.get("november") or [],
            )

    # ---- Base -----------------------------------------------------------
    def base_members(self, table: str) -> list[ResolvedMember]:
        """All pinned members of one Base table (every partition file)."""
        if table == "dwd_trading_calendar" and self._calendar_members:
            base, daily = self._calendar_members
            out = []
            # Base history partitions are "base"; the 17 November Daily
            # calendar partitions are "daily-core" (audit 749-05) - the
            # coverage counts them under their real package kind, never
            # rolled into the Base total.
            for e in base:
                out.append(
                    ResolvedMember(
                        member_id=str(e["path"]).split("/published/DWD/")[-1]
                        if "/published/DWD/" in str(e["path"])
                        else str(e["path"]),
                        package_id=BASE_PACKAGE_ID,
                        version=BASE_VERSION,
                        abs_path=Path(e["path"]),
                        sha256="sha256:" + str(e["sha256"]).replace("sha256:", ""),
                        size_bytes=int(e.get("size_bytes") or 0),
                        readability="READABLE",
                        package_kind="base",
                        market_date=e.get("target"),
                    )
                )
            for e in daily:
                member = ResolvedMember(
                    member_id=str(e["path"]).split("/published/DWD/")[-1]
                    if "/published/DWD/" in str(e["path"])
                    else str(e["path"]),
                    package_id=str(e.get("package_id") or "dwd-daily-calendar"),
                    version=BASE_VERSION,
                    abs_path=Path(e["path"]),
                    sha256="sha256:" + str(e["sha256"]).replace("sha256:", ""),
                    size_bytes=int(e.get("size_bytes") or 0),
                    readability="READABLE",
                    package_kind="daily-core",
                    market_date=e.get("target"),
                )
                out.append(self._bind_calendar_alias(member))
            return out
        entry = self._base_tables.get(table) or {}
        out = []
        for tup in entry.get("members") or []:
            rel = tup[0]
            out.append(
                ResolvedMember(
                    member_id=rel,
                    package_id=BASE_PACKAGE_ID,
                    version=BASE_VERSION,
                    abs_path=self.base_package_root / rel,
                    sha256=tup[1],
                    size_bytes=int(tup[2]),
                    readability=tup[3] if len(tup) > 3 else "UNKNOWN",
                    package_kind="base",
                    market_date=None,
                )
            )
        return out

    # ---- Daily core ---------------------------------------------------------
    def _bind_calendar_alias(self, member: ResolvedMember) -> ResolvedMember:
        """Merge a P10 calendar-map daily alias into its formal member.

        When the pinned daily-core package for the alias's market_date
        declares a dwd_trading_calendar member with the SAME sha256, the
        two registrations are the same physical member (P10 ruling: gate
        both logical aliases against the same Daily identity).  Return a
        member whose "alias_of" points at the formal package_key; the
        reader treats it as that identity's alias, not a separate
        member."""
        target = member.market_date
        if not target:
            return member
        formal = self.daily_member(target, "dwd_trading_calendar")
        if formal is None:
            return member
        if str(formal.sha256).replace("sha256:", "") != str(member.sha256).replace("sha256:", ""):
            return member
        return ResolvedMember(
            member_id=member.member_id,
            package_id=member.package_id,
            version=member.version,
            abs_path=member.abs_path,
            sha256=member.sha256,
            size_bytes=member.size_bytes,
            readability=member.readability,
            package_kind=member.package_kind,
            market_date=member.market_date,
            alias_of=f"{formal.package_id}::{formal.member_id}",
            alias_abs_path=str(formal.abs_path),
        )

    def daily_open_days(self) -> list[str]:
        return sorted(
            d for d, e in self._daily_entries.items()
            if e.get("session_class") == "OPEN"
        )

    def daily_session_class(self, market_date: str) -> str | None:
        e = self._daily_entries.get(market_date)
        return None if e is None else e.get("session_class")

    def daily_core(self, market_date: str) -> DailyCorePackage | None:
        """The pinned daily-core package for one market date, or None."""
        e = self._daily_entries.get(market_date)
        if e is None:
            return None
        core = e.get("core_manifest") or {}
        manifest_path = core.get("path")
        members = []
        for tup in core.get("declared_members") or []:
            rel = tup[0]
            members.append(
                ResolvedMember(
                    member_id=rel,
                    package_id=core.get("package_id") or "",
                    version=str(core.get("schema_version") or "2"),
                    abs_path=(
                        Path(manifest_path).parent / rel if manifest_path else Path(rel)
                    ),
                    sha256=tup[1],
                    size_bytes=int(tup[2]),
                    readability=tup[3] if len(tup) > 3 else "UNKNOWN",
                    package_kind="daily-core",
                    market_date=market_date,
                )
            )
        return DailyCorePackage(
            market_date=market_date,
            package_id=core.get("package_id") or "",
            manifest_path=Path(manifest_path) if manifest_path else Path(""),
            manifest_sha256=core.get("sha256") or "",
            members=tuple(members),
        )

    def daily_member(
        self, market_date: str, name_fragment: str
    ) -> ResolvedMember | None:
        """One daily-core member whose relative path contains the fragment."""
        pkg = self.daily_core(market_date)
        if pkg is None:
            return None
        for m in pkg.members:
            if name_fragment in m.member_id:
                return m
        return None

    # ---- real member knowledge clocks (audit 749-02) ----------------------
    def daily_knowledge_at(self, market_date: str):
        """The daily package's REAL source knowledge clock.

        The reader never stamps a fabricated day+16:00Z.  The true
        knowledge instant is the producer's index completion - the moment
        the day's core manifest was sealed - falling back to the named
        acquisition warehouse_observed_at.  Returns an aware UTC datetime,
        or None when the package carries no proven clock (a named gap,
        never a guess).
        """
        e = self._daily_entries.get(market_date) or {}
        core = e.get("core_manifest") or {}
        acq = (core.get("acquisition_universe_metadata") or {}).get(
            "warehouse_observed_at"
        )
        from quanthus.p12_history.clocks import parse_ts
        for candidate in (e.get("producer_index_completed_at"), acq):
            ts = parse_ts(candidate)
            if ts is not None:
                return ts
        return None

    def daily_producer_completed_at(self, market_date: str):
        """The producer's index/manifest completion instant for a daily
        package (audit 749 R4 second segment).  Distinct from the
        knowledge clock: production-complete is when the day's core
        manifest was sealed, which may precede the channel-visible
        instant.  Returns an aware UTC datetime or None when the source
        carries no such clock (a named gap, never a guess)."""
        e = self._daily_entries.get(market_date) or {}
        core = e.get("core_manifest") or {}
        acq = (core.get("acquisition_universe_metadata") or {}).get(
            "warehouse_observed_at"
        )
        from quanthus.p12_history.clocks import parse_ts
        for candidate in (e.get("producer_index_completed_at"), acq):
            ts = parse_ts(candidate)
            if ts is not None:
                return ts
        return None

    def daily_visible_at(self, market_date: str):
        """The channel-visible instant for a daily package.

        Equals the package's knowledge clock unless a purpose-bound
        publication/withdrawal chain names a distinct visible instant
        (the October-replay rule consumes the real clock verbatim)."""
        e = self._daily_entries.get(market_date) or {}
        chain = e.get("qualified_publication_or_withdrawal_chain") or {}
        from quanthus.p12_history.clocks import parse_ts
        ts = parse_ts(chain.get("value"))
        if ts is not None:
            return ts
        return self.daily_knowledge_at(market_date)

    def daily_channel_visible_at(self, market_date: str):
        """The QUALIFIED channel-visible instant for a daily package
        (audit 749 R4 second segment).  Only the named
        ``qualified_publication_or_withdrawal_chain`` value counts - a
        package with no purpose-bound publication/withdrawal proof has
        NO channel clock (returns None, a named gap).  Unlike
        ``daily_visible_at`` this NEVER falls back to the producer
        completion / knowledge clock: a formal daily update must not
        silently admit a member merely because production finished."""
        e = self._daily_entries.get(market_date) or {}
        chain = e.get("qualified_publication_or_withdrawal_chain") or {}
        from quanthus.p12_history.clocks import parse_ts
        return parse_ts(chain.get("value"))

    # ---- verification ---------------------------------------------------------
    def p1_exception_member(self) -> ResolvedMember:
        """The pinned P1 factor-PIT visibility exception ledger member."""
        return ResolvedMember(
            member_id="ODS/canonical/ref_adjustment_factor_pit_exceptions.parquet",
            package_id="base-ods",
            version="P1",
            abs_path=P1_EXCEPTION_MEMBER,
            sha256=P1_EXCEPTION_SHA256,
            size_bytes=(
                P1_EXCEPTION_MEMBER.stat().st_size
                if P1_EXCEPTION_MEMBER.exists() else 0
            ),
            readability="READABLE",
            package_kind="base",
            market_date=None,
        )

    def verify_member(self, member: ResolvedMember) -> dict:
        """Re-hash a member's bytes and compare to its pinned sha.

        verified_at stamps the instant the hash FINISHED (the member's
        own verification clock), never the run's shared read_at - the
        two clocks stay distinguishable on the consumption closure.

        A member whose bytes cannot be opened at all is recorded as an
        UNREADABLE verification result (matches=False, error named),
        never raised - the caller decides whether that member is a
        shared hard dependency (whole-day block) or an isolated
        per-security fault."""
        hash_started_at = iso(VerificationClock.now())
        try:
            actual = sha256_file(member.abs_path)
        except Exception as exc:  # noqa: BLE001
            return {
                "member_id": member.member_id,
                "path": str(member.abs_path),
                "declared_sha256": member.sha256,
                "actual_sha256": None,
                "matches": False,
                "unreadable": True,
                "error": f"{type(exc).__name__}: {exc}",
                # verified_at stamps the hash START instant (audit 749-05) -
                # the member's own verification clock begins when the bytes
                # are opened for hashing, recorded separately from the
                # hash-finish and run-start clocks.
                "verified_at": hash_started_at,
                "hash_started_at": hash_started_at,
                # unreadable bytes never finish hashing: no hash_finished_at
                "size_bytes": None,
            }
        # Round formal-runner-rework-dev1-succ6-r1 (FR-IR-B3 ruling): the
        # verification COMPLETION is stamped separately as hash_finished_at
        # so read-open and verification-finish are two distinguishable
        # events; verified_at keeps its audit-749-05 hash-start meaning
        # untouched (original slots preserved verbatim).
        hash_finished_at = iso(VerificationClock.now())
        return {
            "member_id": member.member_id,
            "path": str(member.abs_path),
            "declared_sha256": member.sha256,
            "actual_sha256": actual,
            "matches": actual == member.sha256,
            "verified_at": hash_started_at,
            "hash_started_at": hash_started_at,
            "hash_finished_at": hash_finished_at,
            "size_bytes": (
                member.abs_path.stat().st_size if member.abs_path.exists() else None
            ),
        }

    def manifest_chain(self) -> list[dict]:
        """Re-hash the fixed summary chain (audit 749-01).

        The reader never trusts a member merely because a map names it -
        the package MANIFEST, the DATES index and each day's standard
        descriptor are themselves re-hashed against the frozen declared
        sha before/while members are read.  Returns one record per
        artifact: {artifact, path, declared_sha256, actual_sha256,
        status, verified_at}.  A link whose bytes are unreadable or whose
        digest does not match is a named chain fault (the caller turns a
        hard link into a whole-day block receipt).
        """
        out = []

        def _probe(artifact, path, declared, content_shape=None,
                   content_identity=None, declared_identity=None,
                   required_identity_key=None,
                   chain_relation=None, required_value=None,
                   native_base_bundle=False):
            """One frozen-chain link: declaration, hash, content shape and
            the associated identity all verified before members open.

            content_shape="json_object" requires the bytes to decode to a
            JSON object.  A hash-verified body that is a JSON array, malformed
            JSON or a non-object is a named fault (CONTENT_NON_OBJECT /
            CONTENT_MALFORMED_JSON), never a byte-match pass.

            declared_identity=(key, expected): the file's own identity value
            must equal the identity the map declared for it.  A mismatch is
            ASSOCIATED_IDENTITY_MISMATCH - a hash-verified body that names a
            DIFFERENT package/date than the one it was bound to is refused.

            required_identity_key: the versioned structure of this link
            carries an identity field that MUST be present - a hash-verified
            body that decodes to an object missing the key (e.g. a bare {})
            is a named CONTENT_MISSING_IDENTITY_FIELD fault before members
            open, not a byte-match MATCH (audit R4 seg-A intake)."""
            verified_at = iso(VerificationClock.now())
            if declared is None:
                out.append({"artifact": artifact, "path": str(path) if path else None,
                            "declared_sha256": None, "actual_sha256": None,
                            "status": "MISSING_DECLARED_SHA256",
                            "verified_at": verified_at})
                return
            if not path:
                out.append({"artifact": artifact, "path": None,
                            "declared_sha256": declared, "actual_sha256": None,
                            "status": "NO_PATH", "verified_at": verified_at})
                return
            try:
                body = Path(path).read_bytes()
            except Exception as exc:  # noqa: BLE001
                out.append({"artifact": artifact, "path": str(path),
                            "declared_sha256": declared, "actual_sha256": None,
                            "status": "UNREADABLE",
                            "error": f"{type(exc).__name__}: {exc}",
                            "verified_at": verified_at})
                return
            actual = "sha256:" + hashlib.sha256(body).hexdigest()
            if actual != declared:
                out.append({"artifact": artifact, "path": str(path),
                            "declared_sha256": declared, "actual_sha256": actual,
                            "status": "SHA_MISMATCH",
                            "verified_at": verified_at})
                return
            doc = None
            if (content_shape is not None or declared_identity is not None
                    or required_identity_key is not None):
                try:
                    doc = json.loads(body.decode("utf-8"))
                except Exception as exc:  # noqa: BLE001
                    out.append({"artifact": artifact, "path": str(path),
                                "declared_sha256": declared, "actual_sha256": actual,
                                "status": "CONTENT_MALFORMED_JSON",
                                "error": f"{type(exc).__name__}: {exc}",
                                "verified_at": verified_at})
                    return
                if content_shape == "json_object" and not isinstance(doc, dict):
                    out.append({"artifact": artifact, "path": str(path),
                                "declared_sha256": declared, "actual_sha256": actual,
                                "status": "CONTENT_NON_OBJECT",
                                "object_shape": type(doc).__name__,
                                "verified_at": verified_at})
                    return
            # A hash-verified object that lacks the link's versioned
            # identity field is a named structural fault - it must be
            # refused before members open, never silently matched.
            # Round f1-read-compat-dev1-succ6-r1: when this link declares the
            # native-base-bundle compat (base_manifest only) and the verified
            # body carries the EXACT native kind literal, the identity
            # requirement is satisfied by the native contract instead of
            # package_id - and the native contract is checked STRICTLY
            # (version scoped to the proven 2.5.1, content_digest in the
            # sha256:hex 71-character shape, business_through non-blank).
            # A body with a wrong/missing kind, or any other link, falls
            # through to the original package_id requirement unchanged.
            _native_bundle = (
                native_base_bundle
                and isinstance(doc, dict)
                and doc.get("kind") == NATIVE_BASE_BUNDLE_KIND
            )
            if _native_bundle:
                for _field, _vkind in (
                        ("version", "identity"),
                        ("content_digest", "digest"),
                        ("materialization_sha256", "digest"),
                        ("business_through", "identity")):
                    if _field not in doc:
                        out.append({
                            "artifact": artifact, "path": str(path),
                            "declared_sha256": declared, "actual_sha256": actual,
                            "status": "CONTENT_MISSING_IDENTITY_FIELD",
                            "missing_field": _field,
                            "identity_contract": NATIVE_BASE_BUNDLE_KIND,
                            "verified_at": verified_at})
                        return
                    _node = doc.get(_field)
                    if _vkind == "digest":
                        _good = (isinstance(_node, str)
                                 and _node.strip() == _node
                                 and _node.startswith("sha256:")
                                 and len(_node) == 71
                                 and all(c in "0123456789abcdef"
                                         for c in _node[7:]))
                    else:
                        _good = (isinstance(_node, str)
                                 and _node.strip() == _node
                                 and _node != "")
                    if not _good:
                        out.append({
                            "artifact": artifact, "path": str(path),
                            "declared_sha256": declared, "actual_sha256": actual,
                            "status": "CONTENT_IDENTITY_VALUE_INVALID",
                            "invalid_field": _field,
                            "field_kind": _vkind,
                            "identity_contract": NATIVE_BASE_BUNDLE_KIND,
                            "actual_value": (_node if isinstance(_node, str)
                                             else type(_node).__name__),
                            "verified_at": verified_at})
                        return
                # Version scoping: the compat is limited to the PROVEN base
                # version family (2.5.1) - a native-kind manifest of any other
                # version is refused rather than silently widened.
                if doc.get("version") != NATIVE_BASE_BUNDLE_VERSION:
                    out.append({
                        "artifact": artifact, "path": str(path),
                        "declared_sha256": declared, "actual_sha256": actual,
                        "status": "CONTENT_IDENTITY_VALUE_INVALID",
                        "invalid_field": "version",
                        "field_kind": "identity",
                        "identity_contract": NATIVE_BASE_BUNDLE_KIND,
                        "actual_value": doc.get("version")
                        if isinstance(doc.get("version"), str)
                        else type(doc.get("version")).__name__,
                        "verified_at": verified_at})
                    return
                # Exact pin binding (P10 owner-return 41740bc0, 宁严勿宽):
                # content_digest and materialization_sha256 must equal the
                # proven release's exact values - a well-formed but foreign
                # or newer native bundle is refused pending re-verification.
                # business_through pins the proven range exactly.  Equality
                # subsumes the shape check for these fields.
                for _field, _expected in (
                        ("content_digest", NATIVE_BASE_BUNDLE_CONTENT_DIGEST),
                        ("materialization_sha256",
                         NATIVE_BASE_BUNDLE_MATERIALIZATION_SHA256),
                        ("business_through", NATIVE_BASE_BUNDLE_BUSINESS_THROUGH)):
                    _node = doc.get(_field)
                    if _node != _expected:
                        out.append({
                            "artifact": artifact, "path": str(path),
                            "declared_sha256": declared, "actual_sha256": actual,
                            "status": "CONTENT_IDENTITY_VALUE_INVALID",
                            "invalid_field": _field,
                            "field_kind": "identity",
                            "identity_contract": NATIVE_BASE_BUNDLE_KIND,
                            "actual_value": (_node if isinstance(_node, str)
                                             else type(_node).__name__),
                            "verified_at": verified_at})
                        return
                # scan_identity: digest-SHAPE validation only (P10 BM-G2 -
                # it is verifiable only against the DWD native pair-audit
                # proof chain, never independently from the manifest).
                _scan = doc.get("scan_identity")
                if _scan is not None:
                    _scan_ok = (isinstance(_scan, str)
                                and _scan.strip() == _scan
                                and _scan.startswith("sha256:")
                                and len(_scan) == 71
                                and all(c in "0123456789abcdef" for c in _scan[7:]))
                    if not _scan_ok:
                        out.append({
                            "artifact": artifact, "path": str(path),
                            "declared_sha256": declared, "actual_sha256": actual,
                            "status": "CONTENT_IDENTITY_VALUE_INVALID",
                            "invalid_field": "scan_identity",
                            "field_kind": "digest",
                            "identity_contract": NATIVE_BASE_BUNDLE_KIND,
                            "actual_value": (_scan if isinstance(_scan, str)
                                             else type(_scan).__name__),
                            "verified_at": verified_at})
                        return
            if (required_identity_key is not None and not _native_bundle
                    and isinstance(doc, dict)
                    and required_identity_key not in doc):
                out.append({"artifact": artifact, "path": str(path),
                            "declared_sha256": declared, "actual_sha256": actual,
                            "status": "CONTENT_MISSING_IDENTITY_FIELD",
                            "missing_field": required_identity_key,
                            "verified_at": verified_at})
                return
            # Required-field VALUE check (audit R4 seg-A hardgate r2): the
            # link's declared identity fields must exist AND carry a usable
            # value - a present-but-null / wrong-type / blank / whitespace
            # field is a named CONTENT_IDENTITY_VALUE fault, not a MATCH.
            # required_value is a dotted path ("content.market_date" reads
            # the producer's nested content object) plus the expected kind
            # of value: "identity" (non-blank string) or "digest" (the
            # versioned sha256:hex form).
            # A verified native-base bundle already passed its own stricter
            # contract above - the legacy package_id value requirement does
            # not apply to it.
            if required_value is not None and isinstance(doc, dict) and not _native_bundle:
                for vpath, vkind in required_value:
                    node = doc
                    ok = True
                    for part in vpath.split("."):
                        if not isinstance(node, dict) or part not in node:
                            ok = False
                            break
                        node = node[part]
                    if not ok:
                        out.append({
                            "artifact": artifact, "path": str(path),
                            "declared_sha256": declared, "actual_sha256": actual,
                            "status": "CONTENT_MISSING_IDENTITY_FIELD",
                            "missing_field": vpath,
                            "verified_at": verified_at})
                        return
                    if vkind == "digest":
                        good = (isinstance(node, str)
                                and node.strip() == node
                                and node.startswith("sha256:")
                                and len(node) == 71
                                and all(c in "0123456789abcdef"
                                        for c in node[7:]))
                    else:
                        good = (isinstance(node, str)
                                and node.strip() == node
                                and node != "")
                    if not good:
                        out.append({
                            "artifact": artifact, "path": str(path),
                            "declared_sha256": declared, "actual_sha256": actual,
                            "status": "CONTENT_IDENTITY_VALUE_INVALID",
                            "invalid_field": vpath,
                            "field_kind": vkind,
                            "actual_value": (node if isinstance(node, str)
                                             else type(node).__name__),
                            "verified_at": verified_at})
                        return
            if declared_identity is not None:
                key, expected = declared_identity
                actual_id = doc.get(key) if isinstance(doc, dict) else None
                # Only a DECLARED-AND-WRONG identity is a fault: a hash-verified
                # body that names a different package/date than the one it was
                # bound to is refused.  A legacy descriptor that simply omits
                # the identity key (actual_id None) is not an identity
                # mismatch - its day-scoped admission is governed elsewhere.
                if (expected is not None and actual_id is not None
                        and actual_id != expected):
                    out.append({"artifact": artifact, "path": str(path),
                                "declared_sha256": declared, "actual_sha256": actual,
                                "status": "ASSOCIATED_IDENTITY_MISMATCH",
                                "identity_key": key,
                                "declared_identity": expected,
                                "actual_identity": actual_id,
                                "verified_at": verified_at})
                    return
            # Layer 3 (upstream/downstream association): run the link's
            # chain-relation check on the SAME in-memory bytes - a hash-verified
            # body whose parsed content fails the cross-link association rule
            # (e.g. a DATES[day] entry whose market_date/core digest names a
            # different day/core) is a named CHAIN_ASSOCIATION fault, not a MATCH.
            if chain_relation is not None and isinstance(doc, dict):
                rel_fault = chain_relation(doc)
                if rel_fault is not None:
                    out.append({
                        "artifact": artifact, "path": str(path),
                        "declared_sha256": declared, "actual_sha256": actual,
                        "status": "CHAIN_ASSOCIATION_MISMATCH",
                        "verified_at": verified_at,
                        **rel_fault})
                    return
            out.append({"artifact": artifact, "path": str(path),
                        "declared_sha256": declared, "actual_sha256": actual,
                        "status": "MATCH",
                        "verified_at": verified_at})

        _probe("base_manifest", self._base_doc.get("manifest_path"),
               self._base_doc.get("manifest_sha256"),
               content_shape="json_object",
               required_identity_key="package_id",
               required_value=(("package_id", "identity"),),
               native_base_bundle=True)
        for day in self.daily_open_days():
            e = self._daily_entries.get(day) or {}
            # Four external frozen links, each verified for its declared
            # identity, a readable JSON-object shape, the external SHA and
            # the associated identity - a non-object descriptor, a missing
            # path, a non-object/malformed body or a wrong associated
            # identity is a NAMED per-link fault, never silently skipped
            # (audit R4 segment A closeout).
            def _descriptor_probe(artifact, obj, sha_keys, identity_key=None,
                                  expected_identity=None):
                verified_at = iso(VerificationClock.now())
                if not isinstance(obj, dict):
                    out.append({
                        "artifact": artifact, "path": None,
                        "declared_sha256": None, "actual_sha256": None,
                        "status": "NON_OBJECT_DESCRIPTOR",
                        "object_shape": type(obj).__name__,
                        "verified_at": verified_at})
                    return
                declared = next((obj.get(k) for k in sha_keys
                                 if obj.get(k) is not None), None)
                expected = (expected_identity if expected_identity is not None
                            else (obj.get(identity_key) if identity_key else None))
                _probe(artifact, obj.get("path"), declared,
                       content_shape="json_object",
                       declared_identity=(identity_key, expected)
                       if identity_key else None,
                       required_identity_key=identity_key)
            # ---- DATES index (real P10 publisher shape) ----
            # Real P10 daily_base24_cycle.publish writes DATES.json as
            # {"kind": KIND, "dates": {day: entry}, ...} - the day lives in the
            # entry market_date field, never at the index root.
            dates_entry = e.get("descriptor")
            _dsha = next(
                (dates_entry.get(k) for k in ("index_sha256", "sha256")
                 if isinstance(dates_entry, dict)
                 and dates_entry.get(k) is not None),
                None) if isinstance(dates_entry, dict) else None

            def _dates_relation(doc, day=day, entry=e):
                if doc.get("kind") != DATES_INDEX_KIND:
                    return {"association": "dates_index_kind",
                            "expected": DATES_INDEX_KIND,
                            "actual": doc.get("kind")}
                dates = doc.get("dates")
                if not isinstance(dates, dict):
                    return {"association": "dates_index_dates_object",
                            "object_shape": type(dates).__name__}
                item = dates.get(day)
                if not isinstance(item, dict):
                    return {"association": "dates_index_day_entry",
                            "missing_entry": day,
                            "object_shape": type(item).__name__}
                if item.get("market_date") != day:
                    return {"association": "dates_index_day_market_date",
                            "expected": day,
                            "actual": item.get("market_date")}
                # Required upstream/downstream association digests: the real
                # published DATES entry names the base manifest, the core
                # manifest and the standard-delivery manifest it was bound to.
                # A MISSING required association digest is a named fault, not
                # a pass - the digest must exist AND match the bound link.
                core_m = entry.get("core_manifest") or {}
                std_m = entry.get("standard_descriptor") or {}
                req = [
                    ("core_manifest_sha256",
                     core_m.get("sha256") if isinstance(core_m, dict) else None),
                    ("base_manifest_sha256",
                     self._base_doc.get("manifest_sha256")),
                    ("standard_delivery_manifest_sha256",
                     std_m.get("sha256") if isinstance(std_m, dict) else None),
                ]
                for field, bound in req:
                    actual = item.get(field)
                    if (not isinstance(actual, str) or actual.strip() != actual
                            or not actual.startswith("sha256:")
                            or len(actual) != 71
                            or any(c not in "0123456789abcdef"
                                   for c in actual[7:])):
                        return {"association": "dates_index_" + field,
                                "fault": "missing_or_invalid_digest",
                                "field": field,
                                "actual": (actual if isinstance(actual, str)
                                           else type(actual).__name__)}
                    if bound is not None and actual != bound:
                        return {"association": "dates_index_" + field,
                                "fault": "digest_mismatch",
                                "field": field,
                                "expected": bound,
                                "actual": actual}
                return None

            if not isinstance(dates_entry, dict):
                out.append({
                    "artifact": f"dates_index:{day}", "path": None,
                    "declared_sha256": None, "actual_sha256": None,
                    "status": "NON_OBJECT_DESCRIPTOR",
                    "object_shape": type(dates_entry).__name__,
                    "verified_at": iso(VerificationClock.now())})
            else:
                _probe(f"dates_index:{day}", dates_entry.get("path"),
                       _dsha,
                       content_shape="json_object",
                       required_identity_key="kind",
                       required_value=(("kind", "identity"),),
                       chain_relation=_dates_relation)

            # ---- Standard delivery descriptor (real producer shape) --------
            # standard_daily.publish writes {kind, source_contract, content:{
            # role, market_date, day_kind, files}, content_digest}.  The bound
            # day lives in content.market_date (the producer's nested content
            # object), never a bare root field.  Validate the versioned shape,
            # a usable market_date value, the producer contract identity and
            # the association to THIS day on the same in-memory bytes.
            std_entry = e.get("standard_descriptor")

            def _std_relation(doc, day=day):
                if doc.get("kind") != STANDARD_MANIFEST_KIND:
                    return {"association": "standard_manifest_kind",
                            "expected": STANDARD_MANIFEST_KIND,
                            "actual": doc.get("kind")}
                # The REAL producer header gate (standard_daily.inspect,
                # DAILY_DELIVERY_ENVELOPE_CONTRACT_CHANGED): every required
                # envelope field must exist AND carry its exact contract
                # value - a missing / null / wrong-type field is refused
                # before members open, never compared only when present.
                contract = doc.get("source_contract")
                if contract is None:
                    return {"association": "standard_source_contract",
                            "fault": "missing_or_null",
                            "expected": STANDARD_SOURCE_CONTRACT,
                            "actual": None}
                if contract != STANDARD_SOURCE_CONTRACT:
                    return {"association": "standard_source_contract",
                            "fault": "contract_mismatch",
                            "expected": STANDARD_SOURCE_CONTRACT,
                            "actual": (contract if isinstance(contract, str)
                                       else type(contract).__name__)}
                content = doc.get("content")
                if not isinstance(content, dict):
                    return {"association": "standard_content_object",
                            "object_shape": type(content).__name__}
                if content.get("market_date") != day:
                    return {"association": "standard_content_market_date",
                            "expected": day,
                            "actual": content.get("market_date")}
                # Inner body digest: content_digest must equal the producer-
                # canonical sha256 of the SAME in-memory content object.
                digest = doc.get("content_digest")
                if digest is None:
                    return {"association": "standard_content_digest",
                            "fault": "missing_or_null",
                            "actual": None}
                try:
                    expected_digest = _content_identity(content)
                except (TypeError, ValueError) as exc:
                    return {"association": "standard_content_digest",
                            "fault": "content_not_serializable",
                            "actual": f"{type(exc).__name__}: {exc}"}
                if digest != expected_digest:
                    return {"association": "standard_content_digest",
                            "fault": "digest_mismatch",
                            "expected": expected_digest,
                            "actual": (digest if isinstance(digest, str)
                                       else type(digest).__name__)}
                # The versioned daily role: the day's Standard content must be
                # the formal daily delivery, never an archive/other role.
                role = content.get("role")
                if role != "daily":
                    return {"association": "standard_content_role",
                            "fault": ("missing_or_null" if role is None
                                      else "role_mismatch"),
                            "expected": "daily",
                            "actual": (role if isinstance(role, str)
                                       else type(role).__name__)}
                # Governance metadata on the SAME envelope: a delivery that
                # does not carry an explicit NOT_GRANTED admission and an
                # explicit execution_authorized=false is refused.
                admission = doc.get("consumer_admission")
                if admission != "NOT_GRANTED":
                    return {"association": "standard_consumer_admission",
                            "fault": ("missing_or_null" if admission is None
                                      else "admission_mismatch"),
                            "expected": "NOT_GRANTED",
                            "actual": (admission if isinstance(admission, str)
                                       else type(admission).__name__)}
                execution = doc.get("execution_authorized")
                if execution is not False:
                    return {"association": "standard_execution_authorized",
                            "fault": ("missing_or_null" if execution is None
                                      else "execution_enabled"),
                            "expected": False,
                            "actual": (execution
                                       if isinstance(execution, bool)
                                       else type(execution).__name__)}
                return None

            if not isinstance(std_entry, dict):
                out.append({
                    "artifact": f"daily_manifest:{day}", "path": None,
                    "declared_sha256": None, "actual_sha256": None,
                    "status": "NON_OBJECT_DESCRIPTOR",
                    "object_shape": type(std_entry).__name__,
                    "verified_at": iso(VerificationClock.now())})
            else:
                _probe(f"daily_manifest:{day}", std_entry.get("path"),
                       std_entry.get("sha256"),
                       content_shape="json_object",
                       required_identity_key="kind",
                       required_value=(("kind", "identity"),
                                       ("content.market_date", "identity")),
                       chain_relation=_std_relation)
            core = e.get("core_manifest")
            if core is None:
                out.append({
                    "artifact": f"core_manifest:{day}", "path": None,
                    "declared_sha256": None, "actual_sha256": None,
                    "status": "MISSING_DECLARED_SHA256",
                    "verified_at": iso(VerificationClock.now())})
            elif not isinstance(core, dict):
                out.append({
                    "artifact": f"core_manifest:{day}", "path": None,
                    "declared_sha256": None, "actual_sha256": None,
                    "status": "NON_OBJECT_DESCRIPTOR",
                    "object_shape": type(core).__name__,
                    "verified_at": iso(VerificationClock.now())})
            else:
                # The core manifest's own package_id must equal the identity
                # the map bound it to - a hash-verified body naming another
                # package is refused, not adopted.
                def _core_relation(doc, day=day):
                    if doc.get("kind") is not None and doc.get("kind") != CORE_MANIFEST_KIND:
                        return {"association": "core_manifest_kind",
                                "expected": CORE_MANIFEST_KIND,
                                "actual": doc.get("kind")}
                    meta = doc.get("acquisition_universe_metadata")
                    if (isinstance(meta, dict)
                            and meta.get("market_date") is not None
                            and meta.get("market_date") != day):
                        return {"association": "core_manifest_universe_market_date",
                                "expected": day,
                                "actual": meta.get("market_date")}
                    return None
                _probe(f"core_manifest:{day}", core.get("path"),
                       core.get("sha256"),
                       content_shape="json_object",
                       declared_identity=("package_id",
                                          core.get("package_id")),
                       required_identity_key="package_id",
                       required_value=(("package_id", "identity"),),
                       chain_relation=_core_relation)
        return out

    def resolve(self, member_id: str) -> ResolvedMember | None:
        """Resolve one member_id back to its pinned ResolvedMember.

        Base members use the package-relative `payload/...` id; daily-core
        members were registered under the absolute path that was actually
        opened, so both forms are matched.  Returns None for an id the
        frozen maps do not cover (a named gap, never a guess).
        """
        for table in self._base_tables:
            for m in self.base_members(table):
                if m.member_id == member_id:
                    return m
        if self._calendar_members:
            for m in self.base_members("dwd_trading_calendar"):
                if m.member_id == member_id:
                    return m
        p1 = self.p1_exception_member()
        if (
            member_id == p1.member_id
            or str(p1.abs_path) == member_id
            or member_id == f"{p1.package_id}::{p1.member_id}"
        ):
            return p1
        for day in self.daily_open_days():
            pkg = self.daily_core(day)
            if pkg is None:
                continue
            for m in pkg.members:
                composite = f"{m.package_id}::{m.member_id}"
                if (
                    m.member_id == member_id
                    or str(m.abs_path) == member_id
                    or composite == member_id
                ):
                    return m
        return None
