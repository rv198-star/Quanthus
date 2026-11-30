"""P12 production formal-runner assembly: versioned config -> P11 fixed-rule runner.

Round formal-runner-wiring-dev1-succ6-r1 (#8791 preparation).  This module owns
the narrow production assembly the PREPARATION-REPORT section3 prescribes:

* load_formal_runner_config(path) strict-loads the versioned declaration
  (config/p12/formal-runner-smoke.v1.json shape).  A missing file, wrong schema
  or malformed value is a fail-closed refusal at assembly time - the CLI never
  silently widens into the formal chain.
* assemble_formal_runner(config, injection_evidence=None) verifies the
  registered release through load_e1_rule_assets (manifest identity + Git
  closure) and binds the runner identity once; run-time objects
  (facts/policy/account/panel factory) are built inside run() from THIS run's
  RunnerRequest, never cached across runs.
* P11FormalProductionRunner implements StrategyRuleRunner by delegating to
  the existing P11HistoryRunner projection with bindings assembled per run.
  The panel report is produced by a panel_report_factory invoked with THIS
  run's computed features_by_security (same-job computation), never a
  placeholder or cross-run report.  The produced report is retained on
  last_panel_report and written to the declared harness output directory
  (when configured) so validation can re-check it against the run.

The injection evidence (read_at / envelope digest) is passed verbatim at
assembly because assembly happens AFTER the H1 injection in main(); the intake
clocks on DailyFactsView come from that real read, never a re-derived
max(visible_at).  No replay token (numeric_context/as_observed/October) ever
reaches this path.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, time, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from quanthus.shared.fact_contracts import FactError, digest

from .p11_history_runner import P11Bindings, P11HistoryRunner
from .rule_runner import RunnerOutput, RunnerRequest

SHANGHAI = ZoneInfo("Asia/Shanghai")

FORMAL_RUNNER_SPEC = "p11-formal-history"
CONFIG_SCHEMA = "quanthus.p12.formal-runner-config.v1"
HISTORY_INPUTS_UNAVAILABLE = "history_inputs_unavailable"

SESSION_OPEN_TIME = time(9, 30)
SESSION_CLOSE_TIME = time(15, 0)

# Fixed P11 identities frozen with the registered release (they are asserted
# against the verified assets at assembly, never caller-declared).
POLICY_ID = "p11-d1b"
POLICY_VERSION = "1.0.0"
RULE_DAY_PRODUCER_ID = "p11.fixed-rule-day"
RULE_DAY_PRODUCER_VERSION = "1.1.0"


def _fail_config(message: str) -> None:
    raise FactError(
        "RULE_VERSION_REJECTED",
        "formal runner configuration invalid: " + message,
    )


def _require_text(obj: dict, key: str) -> str:
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip():
        _fail_config(key + " must be a non-empty string")
    return value


def load_formal_runner_config(path: Path) -> dict:
    """Strict-load the versioned formal-runner declaration.

    Returns the validated config mapping.  Any missing file, unreadable bytes,
    wrong schema or malformed field is a fail-closed FactError raised BEFORE
    any runner object exists - an undeclared or malformed config never admits
    the formal chain.
    """
    path = Path(path)
    if not path.is_file():
        _fail_config("config file does not exist: " + str(path))
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        _fail_config("config file is not parseable JSON: " + str(exc))
    if not isinstance(raw, dict):
        _fail_config("config root must be a JSON object")
    if raw.get("schema_version") != CONFIG_SCHEMA:
        _fail_config(
            "schema_version must be " + CONFIG_SCHEMA + ", got "
            + repr(raw.get("schema_version"))
        )
    if raw.get("runner") != FORMAL_RUNNER_SPEC:
        _fail_config(
            "runner must declare " + FORMAL_RUNNER_SPEC + ", got "
            + repr(raw.get("runner"))
        )
    for key in (
        "account_mode",
        "release_manifest_id",
        "anchor_mode",
        "window_ref",
    ):
        _require_text(raw, key)
    if raw["anchor_mode"] not in ("strict", "equivalent_day"):
        _fail_config("anchor_mode must be strict or equivalent_day")
    if raw["account_mode"] != "simulation":
        _fail_config(
            "account_mode must be simulation for the formal P11 chain, got "
            + repr(raw["account_mode"])
        )
    history_start_raw = raw.get("history_start")
    try:
        history_start = date.fromisoformat(str(history_start_raw))
    except (TypeError, ValueError):
        _fail_config("history_start must be an ISO date")
    identity = raw.get("input_identity")
    if not isinstance(identity, dict):
        _fail_config("input_identity must be an object")
    for key in ("source_id", "source_version", "calendar_version", "price_basis"):
        _require_text(identity, key)
    cutoff_rule = raw.get("decision_cutoff_time")
    if not isinstance(cutoff_rule, str) or len(cutoff_rule) != 5 or ":" not in cutoff_rule:
        _fail_config("decision_cutoff_time must be an HH:MM Asia/Shanghai clock rule")
    try:
        hh, mm = (int(part) for part in cutoff_rule.split(":"))
    except ValueError:
        _fail_config("decision_cutoff_time must be an HH:MM clock")
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        _fail_config("decision_cutoff_time out of range")
    window_rule = raw.get("window_rule")
    if window_rule != "next_session_full_session":
        _fail_config(
            "window_rule must be next_session_full_session, got " + repr(window_rule)
        )
    normalized = {
        "schema_version": CONFIG_SCHEMA,
        "runner": FORMAL_RUNNER_SPEC,
        "account_mode": raw["account_mode"],
        "repo_root": raw.get("repo_root"),
        "release_manifest_id": raw["release_manifest_id"],
        "anchor_mode": raw["anchor_mode"],
        "history_start": history_start,
        "policy": {
            "policy_id": POLICY_ID,
            "version": POLICY_VERSION,
            "producer_id": RULE_DAY_PRODUCER_ID,
            "producer_version": RULE_DAY_PRODUCER_VERSION,
        },
        "decision_cutoff_time": cutoff_rule,
        "window_rule": window_rule,
        "window_ref": raw["window_ref"],
        "input_identity": {
            "source_id": identity["source_id"],
            "source_version": identity["source_version"],
            "calendar_version": identity["calendar_version"],
            "price_basis": identity["price_basis"],
        },
        "harness_output_dir": raw.get("harness_output_dir"),
        "config_sha256": "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest(),
    }
    if raw.get("runner_id"):
        normalized["runner_id"] = _require_text(raw, "runner_id")
    if raw.get("coverage_input") is not None:
        # Round coverage-admission-fix-dev1-succ6-r1: the versioned coverage
        # input declaration rides the normalized config verbatim (validated
        # at run time against the artifact bytes and the run context; an
        # absent declaration fails closed inside run(), never here, so the
        # legacy assembly-time refusal matrix keeps its exact shape).
        cov_decl = raw["coverage_input"]
        if not isinstance(cov_decl, dict):
            _fail_config("coverage_input must be an object when declared")
        normalized["coverage_input"] = dict(cov_decl)
    if raw.get("historical_replay_input") is not None:
        # Round smoke-clock-wiring-dev1-succ6-r1 (ruling a18b1269): the
        # versioned historical isolated-replay declaration.  Shape validation
        # happens here (missing schema/context/purpose/authority keys refuse
        # at assembly); the deep validation - recomputed authority digests,
        # run-context binding - happens inside run() BEFORE the context token
        # is minted.  An absent declaration reproduces the byte-identical
        # strict/daily call shape: zero behavior change without declaration.
        hist_decl = raw["historical_replay_input"]
        if not isinstance(hist_decl, dict):
            _fail_config("historical_replay_input must be an object when declared")
        if hist_decl.get("schema_version") != "quanthus.p12.historical-replay-input.v1":
            _fail_config(
                "historical_replay_input.schema_version must be "
                "quanthus.p12.historical-replay-input.v1, got "
                + repr(hist_decl.get("schema_version"))
            )
        if hist_decl.get("context_id") != "historical_replay_as_observed":
            _fail_config(
                "historical_replay_input.context_id must be "
                "historical_replay_as_observed, got "
                + repr(hist_decl.get("context_id"))
            )
        purpose = hist_decl.get("upstream_data_purpose")
        if not isinstance(purpose, str) or not purpose.strip():
            _fail_config(
                "historical_replay_input.upstream_data_purpose must be the "
                "P11-ratified historical purpose string"
            )
        authority = hist_decl.get("authority")
        if not isinstance(authority, dict):
            _fail_config("historical_replay_input.authority must be an object")
        for key in (
            "p11_use_authorization",
            "run_sheet",
            "batch_originals_verification",
        ):
            entry = authority.get(key)
            if not isinstance(entry, dict):
                _fail_config(
                    "historical_replay_input.authority." + key + " must be an object"
                )
            for sub in ("path", "sha256"):
                if not isinstance(entry.get(sub), str) or not entry[sub].strip():
                    _fail_config(
                        "historical_replay_input.authority." + key + "." + sub
                        + " must be a non-empty string"
                    )
        normalized["historical_replay_input"] = dict(hist_decl)
    return normalized


def _parse_instant(raw: str, label: str) -> datetime:
    """Parse one evidence instant, tz-aware or fail-closed."""
    try:
        instant = datetime.fromisoformat(
            raw[:-1] + "+00:00" if raw.endswith("Z") else raw
        )
    except ValueError as exc:
        raise FactError(
            HISTORY_INPUTS_UNAVAILABLE,
            label + " is not an ISO instant: " + repr(raw),
        ) from exc
    if instant.tzinfo is None:
        raise FactError(
            HISTORY_INPUTS_UNAVAILABLE,
            label + " is tz-naive; intake clocks must be aware",
        )
    return instant


class P11FormalProductionRunner:
    """StrategyRuleRunner backed by the verified P11 fixed-rule chain.

    Construction binds the release-verified static assets once; run() builds
    THIS run's DailyFactsView / AdvicePolicy / AccountFactsView / split /
    source / panel factory from the RunnerRequest and the injection evidence
    the assembler carried, then delegates to the P11HistoryRunner projection.
    """

    def __init__(
        self,
        *,
        runner_ref_id: str,
        runner_version: str,
        config: dict,
        assets: Any,
        injection_evidence: dict | None = None,
        account_id: str = "SYN-PAPER-A",
    ) -> None:
        self._config = config
        self._assets = assets
        self._injection = dict(injection_evidence or {})
        self._account_id = account_id
        self.last_panel_report: Any | None = None
        self._inner = P11HistoryRunner(
            runner_ref_id=runner_ref_id,
            runner_version=runner_version,
            bindings=None,
        )

    @property
    def runner_ref(self):
        return self._inner.runner_ref

    def _intake_clock_triple(self) -> tuple[datetime, datetime, datetime]:
        """The three intake clocks, each bound to its own EVENT evidence.

        FR-IR-B3 (coordinator clarification 2026-11-28, ruling 4c68c791):

        * received_at is the intake RECEPTION fact - the batch_intake_at
          stamp the injection records when the consumer first touches the
          batch (source_map_binding.batch_intake_at).  The job-start
          pre-read observation (read_at) keeps its own role and is never
          promoted into reception.
        * first_read_at is the first member READ event - the earliest
          hash_started_at across consumed members (opening the member bytes
          IS the read event in this consumer); verification completion is a
          separate later event and can never stand in for the first read.
        * verified_at is the verification COMPLETION aggregate - the latest
          hash_finished_at across consumed members (the versioned per-member
          finish evidence; aggregation rule: max over consumed+verified
          members).

        Any missing event evidence is an honest fail-closed block - never
        one value filling three slots, never an observation substituting
        for an event.
        """
        binding = self._injection.get("source_map_binding") or {}
        raw_received = binding.get("batch_intake_at")
        if not isinstance(raw_received, str) or not raw_received:
            raise FactError(
                HISTORY_INPUTS_UNAVAILABLE,
                "the injection evidence carries no batch_intake_at reception "
                "event; the intake received clock cannot be evidenced - the "
                "run blocks rather than substituting the job-start observation",
            )
        received = _parse_instant(raw_received, "batch_intake_at")
        coverage = self._injection.get("coverage") or {}
        consumption = coverage.get("member_consumption") or {}
        members = consumption.get("members") or []
        read_instants = []
        finish_instants = []
        missing = []
        for row in members:
            if not isinstance(row, dict):
                continue
            if row.get("status") != "READ" or row.get("sha_match") is not True:
                continue
            member_id = str(row.get("member_id"))
            raw_read = row.get("read_started_at")
            raw_finish = row.get("hash_finished_at")
            if not isinstance(raw_read, str) or not raw_read:
                missing.append(member_id + " (no read event)")
                continue
            if not isinstance(raw_finish, str) or not raw_finish:
                missing.append(member_id + " (no verification finish event)")
                continue
            read_instants.append(_parse_instant(raw_read, "read_started_at"))
            finish_instants.append(_parse_instant(raw_finish, "hash_finished_at"))
        if missing:
            raise FactError(
                HISTORY_INPUTS_UNAVAILABLE,
                "consumed members lack distinguishable read/verification "
                "events: " + ", ".join(missing[:4])
                + "; the intake read/verified clocks cannot be evidenced "
                "honestly",
            )
        if not read_instants or not finish_instants:
            raise FactError(
                HISTORY_INPUTS_UNAVAILABLE,
                "the injection coverage carries no verified member consumption; "
                "the intake verified clock cannot be fixed honestly",
            )
        first_read = min(read_instants)
        verified = max(finish_instants)
        if not (received <= first_read <= verified):
            raise FactError(
                HISTORY_INPUTS_UNAVAILABLE,
                "intake clock ordering inverted: received "
                + received.isoformat() + " first_read " + first_read.isoformat()
                + " verified " + verified.isoformat()
                + "; the consumption evidence contradicts the declared events",
            )
        return received, first_read, verified

    def _build_run_objects(self, request: RunnerRequest) -> dict:
        """Project THIS run's facts into the P11 binding objects."""
        from quanthus.forward_validation.base24_runtime import (
            AfterCloseDecisionClock,
            P6Base24CandidatePolicy,
        )
        from quanthus.forward_validation.prospective_source import (
            P6ProspectiveSplitPolicy,
        )
        from quanthus.product_daily.recommendation.contracts import (
            DailyFactsView,
            MemberEvidence,
        )
        from quanthus.product_daily.recommendation.producer import (
            AccountFactsView,
            AdvicePolicy,
        )

        snapshot = request.snapshot
        raw_history = request.raw_history
        cutoff = request.decision_cutoff
        market_date = snapshot.market_date
        next_session = request.next_session
        if next_session is None:
            raise FactError(
                HISTORY_INPUTS_UNAVAILABLE,
                "the governed forward calendar supplied no next_session; the "
                "entry window cannot be fixed",
            )
        if cutoff is None or cutoff.tzinfo is None:
            raise FactError(
                HISTORY_INPUTS_UNAVAILABLE,
                "decision_cutoff must be tz-aware",
            )
        # Configured cutoff clock rule: the CLI-supplied cutoff must sit at the
        # declared Asia/Shanghai clock of the signal day; a cutoff on a
        # different day or clock contradicts the versioned declaration.
        hh, mm = (int(part) for part in self._config["decision_cutoff_time"].split(":"))
        declared_cutoff = datetime.combine(market_date, time(hh, mm), SHANGHAI)
        if cutoff != declared_cutoff:
            raise FactError(
                HISTORY_INPUTS_UNAVAILABLE,
                "decision_cutoff " + cutoff.isoformat()
                + " differs from the configured clock rule "
                + declared_cutoff.isoformat()
                + "; the window construction refuses a silent re-anchor",
            )
        intake_received, intake_first_read, intake_verified = (
            self._intake_clock_triple()
        )
        members_raw = raw_history.get("source_members") or ()
        members = []
        member_ids = []
        for index, row in enumerate(members_raw):
            if not isinstance(row, dict):
                raise FactError(
                    HISTORY_INPUTS_UNAVAILABLE,
                    "envelope source_members[%d] is not an object" % index,
                )
            try:
                _vis = str(row["visible_at"])
                available_at = datetime.fromisoformat(
                    _vis[:-1] + "+00:00" if _vis.endswith("Z") else _vis
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise FactError(
                    HISTORY_INPUTS_UNAVAILABLE,
                    "envelope source_members[%d] has no parseable visible_at" % index,
                ) from exc
            members.append(
                MemberEvidence(
                    member_id=str(row.get("member_id")),
                    version=str(row.get("version") or "unspecified"),
                    digest=str(row.get("sha256") or ""),
                    available_at=available_at,
                    required=True,
                )
            )
            member_ids.append(str(row.get("member_id")))
        if not member_ids:
            raise FactError(
                HISTORY_INPUTS_UNAVAILABLE,
                "the envelope carries no source members; the signed-off batch "
                "cannot name required members",
            )
        identity = self._config["input_identity"]
        facts = DailyFactsView(
            batch_id=str(snapshot.package_id),
            market_date=market_date,
            next_session=next_session,
            source_id=identity["source_id"],
            source_version=identity["source_version"],
            calendar_version=identity["calendar_version"],
            price_basis=identity["price_basis"],
            members=tuple(members),
            required_member_ids=tuple(sorted(set(member_ids))),
            intake_receipt_id=(
                "p12-h1-intake:" + str(self._injection.get("envelope_sha256") or "unbound")
            ),
            intake_received_at=intake_received,
            intake_first_read_at=intake_first_read,
            intake_verified_at=intake_verified,
        )
        next_open = datetime.combine(next_session, SESSION_OPEN_TIME, SHANGHAI)
        next_close = datetime.combine(next_session, SESSION_CLOSE_TIME, SHANGHAI)
        policy = AdvicePolicy(
            policy_id=self._config["policy"]["policy_id"],
            version=self._config["policy"]["version"],
            decision_cutoff=cutoff,
            published_at=cutoff,
            window_ref=self._config["window_ref"],
            eligible_at=next_open,
            expires_at=next_close,
            candidate_rule_digest=self._assets.card.semantic_digest,
            trusted_producer_ids=(RULE_DAY_PRODUCER_ID,),
        )
        held_codes = [h.security_code for h in (request.holdings or ())]
        pending_codes = [p.security_code for p in (request.pending_securities or ())]
        account = AccountFactsView(
            account_id=self._account_id,
            as_of=cutoff,
            # The P12 ledger snapshot handed to the runner does not materialize
            # cash or commitment totals; None is the honest absent annotation
            # (sizing stays on the P11 cardinality, never on these fields).
            cash_available=None,
            active_or_reserved_security_codes=tuple(
                sorted(set(held_codes) | set(pending_codes))
            ),
            active_industry_counts=(),
            # The ledger does not materialize same-day bucket creation in the
            # snapshot handed here; zero is the honest absent count, annotative
            # only.
            new_buckets_today=0,
            pending_commitment_total=None,
        )
        split_policy = P6ProspectiveSplitPolicy(
            activation_market_date=date(2026, 1, 1), signal_market_date=market_date
        )
        # FR-IR-B2: source_available_at binds the same-batch qualified signal
        # row and THAT ROW own availability evidence - the signal bar
        # knowledge_from for market_date.  The venue calendar knowledge_from
        # stays in its own calendar slot (knowledge_cutoff_by_date) and the
        # close observation keeps its own meaning; neither is ever promoted
        # into signal availability.  No qualified signal row or a row without
        # its knowledge instant is a named block, never a 15:00/close-time
        # substitute.
        signal_knowledge = []
        signal_row_missing = 0
        for sec in raw_history.get("securities") or ():
            if not isinstance(sec, dict):
                continue
            sec_rows = [
                b for b in (sec.get("bars") or ())
                if isinstance(b, dict)
                and str(b.get("session_date") or "")[:10] == market_date.isoformat()
            ]
            if not sec_rows:
                signal_row_missing += 1
                continue
            raw_knowledge = sec_rows[0].get("knowledge_from")
            if isinstance(raw_knowledge, str) and raw_knowledge:
                try:
                    signal_knowledge.append(
                        datetime.fromisoformat(
                            raw_knowledge[:-1] + "+00:00"
                            if raw_knowledge.endswith("Z")
                            else raw_knowledge
                        )
                    )
                except ValueError:
                    pass
        if not signal_knowledge:
            raise FactError(
                HISTORY_INPUTS_UNAVAILABLE,
                "no qualified same-batch signal row carries its own knowledge "
                "instant for " + market_date.isoformat()
                + " (missing signal rows: " + str(signal_row_missing) + "); "
                "source availability cannot be evidenced - the day blocks "
                "rather than borrowing the close observation as availability",
            )
        source_available_at = max(signal_knowledge)
        clock = AfterCloseDecisionClock(
            market_date=market_date,
            source_available_at=source_available_at,
            decision_at=cutoff,
            next_session_open=next_open,
        )
        source_policy = P6Base24CandidatePolicy(
            clock=clock,
            history_start=self._config["history_start"],
            inputs_manifest_sha256=str(snapshot.core_manifest_sha256),
        )
        return {
            "facts": facts,
            "policy": policy,
            "account": account,
            "split_policy": split_policy,
            "source_policy": source_policy,
            "snapshot_id": str(snapshot.package_id) + "/" + market_date.isoformat(),
        }

    def resolve_coverage(
        self,
        *,
        market_date,
        decision_cutoff,
        core_manifest_sha256: str,
        raw_history,
    ):
        """Resolve the versioned signed coverage input ONCE for one market
        date (round fullpool-evaluation-dev1-r1 / SMOKE-F11-DECISION sha256
        6e433cfb): the F11 corporate-action projection and the evaluation
        admission consume the SAME resolved object - one source, two shapes.
        run() reuses a same-identity resolution when the caller already
        resolved it for this market date; the resolution logic lives in
        exactly one place.  Returns cov_input/verdicts/resolution/parsed_sha/
        window_defects.  Fail-closed FactError on any defect, verbatim."""

        from quanthus.p12_daily.coverage_admission import (
            derive_admission,
            verify_binding,
        )
        from quanthus.p12_daily.coverage_registration import (
            resolve_registered_coverage,
        )
        from quanthus.p12_daily.coverage_admission import parse_coverage_input as _parse_cov
        coverage_decl = self._config.get("coverage_input")
        registration_decl = (
            coverage_decl.get("registration") if isinstance(coverage_decl, dict) else None
        )
        resolution = None
        if isinstance(registration_decl, dict):
            # Combined acceptance checklist (ruling lines 97-99): the signed
            # coverage input's registration carrier is the versioned batch
            # root + append index quanthus.p12.726.coverage-registration.v1 -
            # never a bare file slot.  The consumer independent read-verify
            # order is fixed: index registration read first (registration
            # precedes verification), as-of cutoff selection reusing the
            # sidecar verified semantics, original bytes located inside the
            # batch member root, digest recomputed against the registration
            # pin, receive/first-read/verify clocks recorded.  The
            # authoritative publication receipt anchors the same-batch scope,
            # the actual-cutoff authoritative version and the index head
            # digest three-way - absent, the authoritative cutoff state is
            # unverifiable and the input gate refuses by name.
            if not registration_decl.get("index_path"):
                raise FactError(
                    HISTORY_INPUTS_UNAVAILABLE,
                    "coverage_input.registration carries no index_path; the "
                    "registration index is the authoritative locator for the "
                    "versioned batch root",
                )
            receipt_path = registration_decl.get("publication_receipt_path")
            if not receipt_path:
                raise FactError(
                    HISTORY_INPUTS_UNAVAILABLE,
                    "coverage_input.registration binds no authoritative "
                    "publication receipt: without it the index completeness "
                    "and the authoritative cutoff state cannot be verified "
                    "(ordinal skips are undetectable by design - the receipt "
                    "three-way anchor is the only completeness proof), so "
                    "the input gate refuses by name",
                )
            # Coverage version-visibility selection instant (chief-planner
            # product ruling on the launch-intervention smoke chain): under
            # the declared historical_replay_as_observed context the
            # artifact's sign/visibility/receive/read/verify clocks are the
            # real consumption instants, so the version is selected as of
            # THIS run's actual clock; content validity (event/window/term
            # effective times) still resolves against the T cutoff.  The
            # strict daily path declares no historical context, passes no
            # override, and stays byte-identical.
            _selection_as_of = None
            if self._config.get("historical_replay_input") is not None:
                _selection_as_of = datetime.now(SHANGHAI)
            resolution = resolve_registered_coverage(
                index_path=registration_decl["index_path"],
                batch_id=str(registration_decl.get("batch_id") or ""),
                decision_cutoff=decision_cutoff,
                core_manifest_sha256=str(core_manifest_sha256),
                receipt_path=receipt_path,
                selection_as_of=_selection_as_of,
            )
            try:
                # Addendum-1 item 1 (P11 disposition 098b9888 item 3): the
                # ACTUAL parsed bytes are the same verified byte object the
                # registration resolution already digested - no second disk
                # read, so byte substitution after verification cannot
                # re-enter silently.  The digest is recomputed here over the
                # exact bytes being parsed and compared against the
                # registration pin: equality closure by original evidence,
                # mismatch refuses at the shared input gate.
                resolved_bytes = resolution.original_bytes
                doc = json.loads(resolved_bytes.decode("utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise FactError(
                    HISTORY_INPUTS_UNAVAILABLE,
                    "registered coverage original is not parseable JSON: " + str(exc),
                ) from exc
            parsed_sha = "sha256:" + hashlib.sha256(resolved_bytes).hexdigest()
            if parsed_sha != resolution.original_bytes_sha256:
                raise FactError(
                    HISTORY_INPUTS_UNAVAILABLE,
                    "the actual parsed coverage bytes digest " + parsed_sha[:26]
                    + "... != the registration-verified digest "
                    + resolution.original_bytes_sha256[:26] + "..."
                    + "; the verified byte identity chain is broken",
                )
            cov_input = _parse_cov(
                doc,
                path=resolution.original_path,
                input_sha256=parsed_sha,
            )
            # Cross-consistency: the artifact's own declared identity must
            # agree with the registration selection - a registered artifact
            # that names a different coverage identity or signed version is
            # a substitution, never a same-version read.
            if str(cov_input.signed_original.get("coverage_id") or "") != resolution.index.coverage_id:
                raise FactError(
                    HISTORY_INPUTS_UNAVAILABLE,
                    "registered coverage artifact coverage_id "
                    + repr(cov_input.signed_original.get("coverage_id"))
                    + " != the registration identity " + repr(resolution.index.coverage_id),
                )
            if str(cov_input.signed_original.get("signed_version") or "") != resolution.signed_version:
                raise FactError(
                    HISTORY_INPUTS_UNAVAILABLE,
                    "registered coverage artifact signed_version "
                    + repr(cov_input.signed_original.get("signed_version"))
                    + " != the registration selected version " + repr(resolution.signed_version),
                )
            if cov_input.batch_id != resolution.index.batch_id:
                raise FactError(
                    HISTORY_INPUTS_UNAVAILABLE,
                    "registered coverage artifact batch_id " + repr(cov_input.batch_id)
                    + " != the registration batch scope " + repr(resolution.index.batch_id),
                )
        elif isinstance(coverage_decl, dict) and coverage_decl.get("path"):
            # Direct file-slot declarations cannot prove the as-of version,
            # chain integrity or the authoritative three-way anchor: under
            # the combined acceptance registration contract they are refused
            # for the formal evaluation entry.
            raise FactError(
                HISTORY_INPUTS_UNAVAILABLE,
                "coverage_input declares a direct file slot; the combined "
                "acceptance registration contract requires the versioned "
                "batch root + append index carrier "
                "(coverage_input.registration{index_path,batch_id,"
                "publication_receipt_path}) for the formal evaluation entry",
            )
        else:
            raise FactError(
                HISTORY_INPUTS_UNAVAILABLE,
                "formal coverage input is not bound: the versioned declaration "
                "coverage_input.registration is required for the formal evaluation "
                "entry; without verified coverage the adjustment flags cannot "
                "honestly distinguish verified-none from unknown (consumption "
                "convention v1: shared coverage unverifiable keeps the original "
                "blocked receipt)",
            )

        venue_open: dict[str, list] = {}
        for row in raw_history.get("calendar_rows") or ():
            if not isinstance(row, dict) or row.get("is_open") is not True:
                continue
            try:
                rdate = date.fromisoformat(str(row.get("session_date"))[:10])
            except ValueError:
                continue
            venue_open.setdefault(str(row.get("venue_id") or ""), []).append(rdate)
        venue_open_sessions = {
            venue: tuple(sorted(days)) for venue, days in venue_open.items()
        }
        window_defects = verify_binding(
            cov_input,
            market_date=market_date,
            decision_cutoff=decision_cutoff,
            core_manifest_sha256=str(core_manifest_sha256),
            venue_open_sessions=venue_open_sessions,
        )
        cov_verdicts = derive_admission(
            cov_input,
            envelope_securities=tuple(raw_history.get("securities") or ()),
            market_date=market_date,
            window_defects=window_defects,
        )
        return {
            "cov_input": cov_input,
            "verdicts": cov_verdicts,
            "resolution": resolution,
            "parsed_sha": parsed_sha,
            "window_defects": window_defects,
        }

    def run(self, request: RunnerRequest) -> RunnerOutput:
        raw_history = request.raw_history
        if (
            not isinstance(raw_history, dict)
            or raw_history.get("schema_version") not in ("p11.raw-history-input.v1", "p11.raw-history-input.v2")
        ):
            raise FactError(
                HISTORY_INPUTS_UNAVAILABLE,
                "raw_history envelope missing or wrong schema_version; "
                "the job blocks the day rather than fabricating history",
            )
        # Round formal-runner-rework-dev1-succ6-r1 (FR-IR-B1): the transport
        # bytes are consumed verbatim - the per-session qualification rows are
        # projected explicitly inside the H1 layer at read time, never by a
        # post-transport rewrite here.  The former _expand_session_limits
        # shape is abolished.
        objects = self._build_run_objects(request)
        from quanthus.event_library.contracts import sha256_digest
        from quanthus.product_daily.recommendation.e1_runtime import (
            _panel_report_for,
            _pending_panel_placeholder,
        )
        from quanthus.product_daily.recommendation.rule_seam import SeamResources

        # Round coverage-admission-fix-dev1-succ6-r1 (product ruling a4703401 +
        # P11 consumption convention v1 5fc6fba9): the formal entry requires the
        # separately declared, versioned signed coverage input.  An unbound or
        # mismatched input is a shared fail-closed block BEFORE any evaluation
        # (consumption convention: shared coverage unverifiable / zero qualified
        # scope keeps the original blocked receipt).  The H1 envelope itself is
        # never annotated or neutralized - derivation rides typed in-memory
        # inputs only, inside the P11 consumption layer.
        from quanthus.p12_daily.coverage_admission import (
            derive_admission,
            load_coverage_input,
            verify_binding,
        )
        from quanthus.p12_daily.coverage_registration import (
            resolve_registered_coverage,
        )
        from quanthus.p12_daily.coverage_admission import parse_coverage_input as _parse_cov

        cache_key = (
            request.snapshot.market_date.isoformat(),
            str(request.snapshot.core_manifest_sha256),
        )
        cached = getattr(self, "_coverage_resolution_cache", None)
        if cached is not None and cached.get("key") == cache_key:
            resolved_cov = cached["value"]
        else:
            resolved_cov = self.resolve_coverage(
                market_date=request.snapshot.market_date,
                decision_cutoff=request.decision_cutoff,
                core_manifest_sha256=str(request.snapshot.core_manifest_sha256),
                raw_history=raw_history,
            )
        cov_input = resolved_cov["cov_input"]
        cov_verdicts = resolved_cov["verdicts"]
        resolution = resolved_cov["resolution"]
        parsed_sha = resolved_cov["parsed_sha"]
        window_defects = resolved_cov["window_defects"]
        envelope_sha256 = sha256_digest(_wire_norm(raw_history))

        injection_cov_sha = None
        if isinstance(self._injection, dict):
            injection_cov_sha = self._injection.get("coverage_sha256")
        coverage_admission = {
            "input": cov_input,
            "verdicts": cov_verdicts,
            "identity": {
                "h1_envelope_sha256": envelope_sha256,
                "h1_injection_coverage_sha256": injection_cov_sha,
                "run_id": request.run_id or "",
            },
        }
        if resolution is not None:
            # Registration resolution evidence (combined acceptance item 3):
            # the consumer independent read-verify clocks and the as-of
            # selection are bound into the closure identity so the same-run
            # receipt traces which registered version was adopted, when it
            # was received/read/verified, and on what selection basis.
            coverage_admission["registration"] = {
                "index_sha256": resolution.index.index_sha256,
                "index_head_digest": resolution.index.head_digest,
                "batch_id": resolution.index.batch_id,
                "coverage_id": resolution.index.coverage_id,
                "selection": resolution.selection,
                "original_sha256": resolution.original_sha256,
                # parsed_sha256: the digest recomputed over the ACTUAL parsed
                # byte object (same object the registration resolution
                # verified - no second disk read), per addendum-1 item 1.
                "parsed_sha256": parsed_sha,
                "clocks": dict(resolution.clocks),
                "receipt": (
                    {k: resolution.receipt.get(k) for k in ("batch_id", "authoritative_version", "index_head_sha256", "cutoff")}
                    if resolution.receipt else None
                ),
            }

        assets = self._assets
        cutoff = request.decision_cutoff
        envelope_digest = sha256_digest(_wire_norm(raw_history))
        snapshot_manifest_digest = envelope_digest
        report_holder: dict[str, Any] = {}

        # Round smoke-clock-wiring-dev1-succ6-r1 (ruling a18b1269): the
        # versioned historical isolated-replay admission wiring.  Everything
        # in this block exists ONLY when the config declares
        # historical_replay_input; an undeclared run never mints the token,
        # never carries consumption evidence and keeps the cutoff-pinned
        # completion clock - the byte-identical strict/daily call shape.
        #
        # Deep validation precedes minting (trusted entry duty): each
        # authority artifact digest is recomputed from disk and required to
        # equal the declared pin - a missing file, unreadable bytes or a
        # digest mismatch is a typed fail-closed FactError, never a raw
        # exception and never a minted token.  Mutual binding per ruling:
        # market_date/logical_cutoff are cross-verified by the consumer
        # machinery against facts/policy at the seam; account/rule-version/
        # purpose are asserted here against the run-bound objects; the
        # authority chain itself (P11 use authorization + approved run sheet
        # + P10 batch-originals verification) is bound by recomputed digest
        # exactly as the ruling prescribes - no October signing-chain
        # replication.
        replay_token = None
        consumption_evidence = None
        evaluation_observed_at = None
        hist_decl = self._config.get("historical_replay_input")
        if hist_decl is not None:
            from quanthus.product_daily.recommendation.contracts import (
                _new_historical_replay_context,
            )

            authority_digests: dict[str, str] = {}
            authority_paths: dict[str, str] = {}
            for key in (
                "p11_use_authorization",
                "run_sheet",
                "batch_originals_verification",
            ):
                entry = hist_decl["authority"][key]
                artifact_path = Path(entry["path"]).expanduser()
                declared_sha = entry["sha256"]
                if declared_sha.startswith("sha256:"):
                    declared_sha = declared_sha[len("sha256:"):]
                try:
                    artifact_bytes = artifact_path.read_bytes()
                except OSError as exc:
                    raise FactError(
                        HISTORY_INPUTS_UNAVAILABLE,
                        "historical_replay_input authority." + key
                        + " unreadable: " + str(exc)
                        + "; the replay admission context cannot be evidenced "
                        "- the run refuses rather than minting an unproven "
                        "context",
                    ) from exc
                actual_sha = hashlib.sha256(artifact_bytes).hexdigest()
                if actual_sha != declared_sha:
                    raise FactError(
                        HISTORY_INPUTS_UNAVAILABLE,
                        "historical_replay_input authority." + key
                        + " digest mismatch: declared sha256:" + declared_sha[:16]
                        + "... recomputed sha256:" + actual_sha[:16]
                        + "...; the authority chain binding is broken - the "
                        "run refuses rather than minting an unproven context",
                    )
                authority_digests[key + "_sha256"] = "sha256:" + actual_sha
                authority_paths[key + "_path"] = str(entry["path"])
            # Run-context binding assertions: the declaration must agree with
            # THIS run's decision coordinates and binding identities.  A
            # declaration pinned to another day/account/version is a typed
            # refusal, never a silently-minted context.
            if hist_decl.get("market_date") is not None and (
                str(hist_decl["market_date"]) != objects["facts"].market_date.isoformat()
            ):
                raise FactError(
                    HISTORY_INPUTS_UNAVAILABLE,
                    "historical_replay_input.market_date "
                    + repr(hist_decl.get("market_date"))
                    + " != this run's market_date "
                    + objects["facts"].market_date.isoformat(),
                )
            if hist_decl.get("account_id") is not None and (
                str(hist_decl["account_id"]) != self._account_id
            ):
                raise FactError(
                    HISTORY_INPUTS_UNAVAILABLE,
                    "historical_replay_input.account_id "
                    + repr(hist_decl.get("account_id"))
                    + " != this run's isolation account " + repr(self._account_id),
                )
            # The evaluation-reference instant: this run's REAL physical
            # clock, captured exactly once here and shared by the proof and
            # the completion-clock binding (the October shared_observed_clock
            # precedent - evaluation is as-of this verified physical
            # observation, so the receipt's completed_at is this instant by
            # construction and never exceeds the admission bound).
            evaluation_observed_at = datetime.now(timezone.utc)
            source_read_at = objects["facts"].intake_first_read_at
            replay_token = _new_historical_replay_context("historical_replay_as_observed")
            consumption_evidence = {
                "schema_version": "p11.historical-replay-consumption-evidence.v1",
                "package_clock": {
                    "schema_version": "p11.historical-replay-package-clock.v1",
                    "context_id": "historical_replay_as_observed",
                    "market_date": objects["facts"].market_date.isoformat(),
                    "logical_cutoff": cutoff.isoformat(),
                    "account_id": self._account_id,
                    "rule_version": POLICY_ID + "/" + POLICY_VERSION,
                    "upstream_data_purpose": hist_decl["upstream_data_purpose"],
                    "source_read_at": source_read_at.isoformat(),
                    "evaluation_observed_at": evaluation_observed_at.isoformat(),
                    "envelope_sha256": envelope_digest,
                    "authority": {**authority_digests, **authority_paths},
                },
            }

        def _factory(features_by_security):
            report = _panel_report_for(
                assets=assets,
                features_by_security=features_by_security,
                signal_date=objects["facts"].market_date,
                snapshot_id=objects["snapshot_id"],
                snapshot_manifest_digest=snapshot_manifest_digest,
            )
            report_holder["report"] = report
            return report

        resources = SeamResources(
            feature_registry=assets.feature_registry,
            panel_report=_pending_panel_placeholder(assets),
            trend_config=assets.trend_config,
            trend_spec=assets.trend_spec,
        )
        # Round evidence-grade-wiring-dev1-succ6-r1: the versioned same-batch
        # grade evidence object is projected strictly from THIS run own facts,
        # injection-bound intake clocks and run identity - never from any
        # caller-declared value.  The write point inside the producer decides
        # the grade by facet verification against these objects themselves;
        # absent or refused evidence keeps the original tier recorded honestly.
        # The paper ledger namespace in this lineage is the local-paper:v1
        # store binding (daily_job._account_facts); no other ledger identity
        # exists in this tree.
        from quanthus.product_daily.recommendation.formal_grade import (
            build_grade_evidence,
        )

        grade_evidence = build_grade_evidence(
            facts=objects["facts"],
            account=objects["account"],
            ledger_namespace="local-paper:v1",
            run_id=request.run_id or "",
            upstream_data_purpose=(
                hist_decl["upstream_data_purpose"]
                if hist_decl is not None
                else "production_daily"
            ),
        )
        bindings = P11Bindings(
            runner=assets.runner,
            resources=resources,
            facts=objects["facts"],
            policy=objects["policy"],
            account=objects["account"],
            card=assets.card,
            grade_evidence=grade_evidence,
            split_policy=objects["split_policy"],
            source_policy=objects["source_policy"],
            snapshot_id=objects["snapshot_id"],
            snapshot_manifest_digest=snapshot_manifest_digest,
            # Completion clock (ruling a18b1269 point 5): inside the verified
            # historical admission context the clock pins to the same real
            # evaluation-reference instant minted into the package_clock proof
            # - the October shared_observed_clock precedent, so the receipt's
            # completed_at is honestly that instant by construction.  Without
            # the admission context the cutoff-pinned clock stands byte-
            # unchanged and candidate_evaluation_after_cutoff keeps its exact
            # existing force (a free-running clock there would reject every
            # completion instantly).
            clock=(
                (lambda: evaluation_observed_at)
                if replay_token is not None
                else (lambda: cutoff)
            ),
            anchor_mode=self._config["anchor_mode"],
            panel_report_factory=_factory,
            coverage_admission=coverage_admission,
            replay_context_token=replay_token,
            consumption_evidence=consumption_evidence,
            # Round fullpool-evaluation-dev1-r1 fix2 (P11 disposition 1beaa95b
            # item 2): inside the verified historical admission context the
            # readability verdicts bind the same real evaluation-reference
            # instant minted into the package_clock proof (the October
            # shared_observed_clock precedent).  Without the context None
            # keeps the legacy call shape byte-identical.
            as_observed_at=(
                evaluation_observed_at if replay_token is not None else None
            ),
        )
        inner = P11HistoryRunner(
            runner_ref_id=self._inner.runner_ref.ref_id,
            runner_version=self._inner.runner_ref.version,
            bindings=bindings,
            runner_digest=self._inner.runner_ref.digest,
        )
        output = inner.run(request)
        report = report_holder.get("report")
        self.last_panel_report = report
        self._write_harness_artifacts(request, output, report, envelope_digest)
        return output

    def _write_harness_artifacts(
        self,
        request: RunnerRequest,
        output: RunnerOutput,
        report: Any,
        envelope_digest: str,
    ) -> None:
        """Persist the same-run panel/binding evidence for the validation harness.

        Written only when the config declares harness_output_dir; artifacts are
        keyed by run_id so concurrent or repeated attempts never overwrite one
        another.  A write failure never masks the run outcome - the panel
        remains retained on last_panel_report.
        """
        out_dir = self._config.get("harness_output_dir")
        if not out_dir:
            return
        try:
            import dataclasses

            target = Path(out_dir)
            target.mkdir(parents=True, exist_ok=True)
            run_id = request.run_id or "unbound"
            payload = {
                "schema_version": "quanthus.p12.formal-runner-panel-proof.v1",
                "run_id": run_id,
                "envelope_sha256": envelope_digest,
                "snapshot_id": getattr(report, "bundle_snapshot_id", None),
                "snapshot_manifest_digest": getattr(report, "bundle_digest", None),
                "panel_report": (
                    dataclasses.asdict(report) if report is not None else None
                ),
            }
            if isinstance(payload.get("panel_report"), dict):
                for key in ("scope_start", "scope_end"):
                    value = payload["panel_report"].get(key)
                    if isinstance(value, date):
                        payload["panel_report"][key] = value.isoformat()
            (target / ("panel-proof-" + run_id + ".json")).write_text(
                json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
                encoding="utf-8",
            )
        except Exception:
            # Audit surface only; never let an evidence-write failure rewrite
            # the run outcome.
            pass


def _wire_norm(value: Any) -> Any:
    """Project wire payloads onto JSON-native values for canonical hashing."""
    if isinstance(value, dict):
        return {key: _wire_norm(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_wire_norm(item) for item in value]
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def assemble_formal_runner(
    config: dict,
    *,
    injection_evidence: dict | None = None,
    repo_root: Path | None = None,
    account_id: str = "SYN-PAPER-A",
) -> P11FormalProductionRunner:
    """Assemble the production formal runner from the validated config.

    The release is verified once through load_e1_rule_assets (registered
    manifest identity + Git closure); the config's release_manifest_id is an
    assertion against the pinned E1 manifest so a drifted declaration refuses
    before any run.
    """
    from quanthus.product_daily.recommendation.e1_runtime import (
        load_e1_rule_assets,
    )
    from quanthus.product_daily.recommendation.e1_runtime import (
        _E1_RELEASE_MANIFEST_ID,
    )

    if config.get("release_manifest_id") != _E1_RELEASE_MANIFEST_ID:
        raise FactError(
            "RULE_VERSION_REJECTED",
            "release_manifest_id " + repr(config.get("release_manifest_id"))
            + " does not match the pinned E1 release manifest "
            + repr(_E1_RELEASE_MANIFEST_ID),
        )
    root = Path(repo_root) if repo_root is not None else None
    if root is None:
        raw_root = config.get("repo_root")
        if raw_root:
            root = Path(str(raw_root))
    if root is None:
        from quanthus.policy import find_project_root
        root = find_project_root(Path(__file__).resolve())
    assets = load_e1_rule_assets(root)
    runner_ref_id = "p11.formal-production-runner"
    runner_version = (
        "release:" + str(config.get("release_manifest_id"))
        + "+code:" + assets.code_commit[:12]
    )
    return P11FormalProductionRunner(
        runner_ref_id=runner_ref_id,
        runner_version=runner_version,
        config=config,
        assets=assets,
        injection_evidence=injection_evidence,
        account_id=account_id,
    )

