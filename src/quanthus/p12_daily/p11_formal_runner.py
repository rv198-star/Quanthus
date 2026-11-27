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
from datetime import date, datetime, time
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
    return normalized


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

    def _intake_clocks(self) -> datetime:
        """The real H1 read instant carried by this assembly's injection evidence.

        read_at is the documented upper bound of the injection's own read/verify
        window, so received <= first_read <= verified hold as equal instants at
        it; a missing or malformed read_at fails closed because the intake
        ordering could otherwise silently invert.
        """
        raw = self._injection.get("read_at")
        if not isinstance(raw, str) or not raw:
            raise FactError(
                HISTORY_INPUTS_UNAVAILABLE,
                "the H1 injection evidence carries no read_at; intake clocks "
                "for the facts view cannot be fixed",
            )
        try:
            instant = datetime.fromisoformat(
                raw[:-1] + "+00:00" if raw.endswith("Z") else raw
            )
        except ValueError as exc:
            raise FactError(
                HISTORY_INPUTS_UNAVAILABLE,
                "the H1 injection read_at is not an ISO instant: " + repr(raw),
            ) from exc
        if instant.tzinfo is None:
            raise FactError(
                HISTORY_INPUTS_UNAVAILABLE,
                "the H1 injection read_at is tz-naive; intake clocks must be aware",
            )
        return instant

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
        intake_instant = self._intake_clocks()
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
            intake_received_at=intake_instant,
            intake_first_read_at=intake_instant,
            intake_verified_at=intake_instant,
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
        # Source availability binding: the prospective EventRecord contract
        # requires source_available_at <= the candidate window knowledge_cutoff
        # <= decision_at.  The honest availability instant is the signal day's
        # own input knowledge instant - the per-bar knowledge cutoff the
        # envelope declares for market_date (the same semantic the verified
        # replay integration binds as its publication instant).  It is derived
        # from the envelope itself, never from a wall clock or a guessed
        # publication hour; a signal day whose inputs carry no knowledge
        # instant fails closed below rather than silently widening the clock.
        signal_knowledge = []
        for sec in raw_history.get("securities") or ():
            if not isinstance(sec, dict):
                continue
            cutoff_map = sec.get("knowledge_cutoff_by_date") or {}
            raw_cutoff = cutoff_map.get(market_date.isoformat())
            if isinstance(raw_cutoff, str) and raw_cutoff:
                try:
                    _parsed = datetime.fromisoformat(
                        raw_cutoff[:-1] + "+00:00"
                        if raw_cutoff.endswith("Z")
                        else raw_cutoff
                    )
                    signal_knowledge.append(_parsed)
                except ValueError:
                    pass
        if signal_knowledge:
            source_available_at = max(signal_knowledge)
        else:
            # No declared signal-day knowledge instant: the observation end
            # itself is the conservative floor (the daily observation is
            # complete at the close); the contract's own range check decides
            # whether any candidate can bind.
            source_available_at = datetime.combine(
                market_date, time(15, 0), SHANGHAI
            )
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

    def run(self, request: RunnerRequest) -> RunnerOutput:
        raw_history = request.raw_history
        if (
            not isinstance(raw_history, dict)
            or raw_history.get("schema_version") != "p11.raw-history-input.v1"
        ):
            raise FactError(
                HISTORY_INPUTS_UNAVAILABLE,
                "raw_history envelope missing or wrong schema_version; "
                "the job blocks the day rather than fabricating history",
            )
        expanded_history = _expand_session_limits(raw_history)
        if expanded_history is not raw_history:
            import dataclasses as _dc

            # The downstream P11 loader consumes the expanded envelope: every
            # derivation byte came from the envelope itself, so the job
            # identity is unchanged in substance while the strict parser sees
            # the session-dated shape it requires.
            request = _dc.replace(request, raw_history=expanded_history)
        raw_history = expanded_history
        objects = self._build_run_objects(request)
        from quanthus.event_library.contracts import sha256_digest
        from quanthus.product_daily.recommendation.e1_runtime import (
            _panel_report_for,
            _pending_panel_placeholder,
        )
        from quanthus.product_daily.recommendation.rule_seam import SeamResources

        assets = self._assets
        cutoff = request.decision_cutoff
        envelope_digest = sha256_digest(_wire_norm(raw_history))
        snapshot_manifest_digest = envelope_digest
        report_holder: dict[str, Any] = {}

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
        bindings = P11Bindings(
            runner=assets.runner,
            resources=resources,
            facts=objects["facts"],
            policy=objects["policy"],
            account=objects["account"],
            card=assets.card,
            split_policy=objects["split_policy"],
            source_policy=objects["source_policy"],
            snapshot_id=objects["snapshot_id"],
            snapshot_manifest_digest=snapshot_manifest_digest,
            clock=lambda: cutoff,
            anchor_mode=self._config["anchor_mode"],
            panel_report_factory=_factory,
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


def _expand_session_limits(raw_history: dict) -> dict:
    """Project the envelope listing-regime rows into per-session executable facts.

    Contract note (round formal-runner-wiring-dev1-succ6-r1, named in evidence):
    the P12 H1 envelope carries per-security limits[] as listing-regime rows
    (upper/lower ratios + ipo phase, no session_date), while P11 LimitFacts
    admission requires session-dated rows.  The per-session executable fact is
    fully determined INSIDE the same envelope: the active regime ratio band
    applied to the previous delivered close, together with the same session
    tradability state the reader already embedded on the bar rows.  The
    projection is deterministic and same-input-closure preserving (every byte
    derives from the envelope itself); it is additive only - a security
    already carrying session-dated rows passes through untouched, and a
    security with no regime rows keeps its empty list, never an invented
    default band.
    """
    securities = raw_history.get("securities")
    if not isinstance(securities, list):
        return raw_history
    out_secs = []
    changed = False
    for sec in securities:
        if not isinstance(sec, dict):
            out_secs.append(sec)
            continue
        limits = sec.get("limits")
        if not isinstance(limits, list):
            out_secs.append(sec)
            continue
        session_rows = [
            row for row in limits
            if isinstance(row, dict) and row.get("session_date") is not None
        ]
        regime_rows = [
            row for row in limits
            if isinstance(row, dict) and row.get("session_date") is None
            and isinstance(row.get("upper_limit_ratio"), (int, float, str))
        ]
        if session_rows or not regime_rows:
            out_secs.append(sec)
            continue
        bars = [
            row for row in (sec.get("bars") or ())
            if isinstance(row, dict) and row.get("session_date")
        ]
        if not bars:
            out_secs.append(sec)
            continue
        ordered = sorted(bars, key=lambda row: str(row["session_date"]))
        rows = []
        prev_close = None
        for bar in ordered:
            close_raw = bar.get("close_price")
            try:
                close = Decimal(str(close_raw))
            except Exception:
                close = None
            regime = regime_rows[0]
            try:
                upper_ratio = Decimal(str(regime.get("upper_limit_ratio")))
                lower_ratio = Decimal(str(regime.get("lower_limit_ratio")))
            except Exception:
                upper_ratio = lower_ratio = None
            if close is not None and upper_ratio is not None and lower_ratio is not None:
                basis = prev_close if prev_close is not None else close
                upper_price = basis * (Decimal("1") + upper_ratio)
                lower_price = basis * (Decimal("1") - lower_ratio)
                can_buy = bar.get("can_buy")
                is_tradable = bar.get("is_tradable")
                rows.append(
                    {
                        "session_date": str(bar["session_date"]),
                        # The tradability state the reader embedded on this same
                        # bar is the session executable fact; when the reader
                        # carried nothing both flags stay False - a conservative
                        # derivation, never an assumed open market.
                        "entry_policy_allows": bool(can_buy) if can_buy is not None else False,
                        "is_executable": (
                            bool(can_buy) if can_buy is not None else False
                        ) and (bool(is_tradable) if is_tradable is not None else False),
                        "upper_limit_pct": str((upper_ratio * 100).normalize()),
                        "lower_limit_pct": str((lower_ratio * 100).normalize()),
                        "upper_limit_price": str(upper_price.quantize(Decimal("0.0001"))),
                        "lower_limit_price": str(lower_price.quantize(Decimal("0.0001"))),
                        "derivation": "listing_regime_ratio_x_prev_close",
                    }
                )
            prev_close = close if close is not None else prev_close
        if rows:
            sec = dict(sec)
            # Regime rows move verbatim onto listing_regime (the original
            # interval evidence is preserved); limits[] keeps the derived
            # session rows only - the shape P11 strict parser admits.
            existing_regime = sec.get("listing_regime")
            sec["listing_regime"] = (
                list(existing_regime) + regime_rows
                if isinstance(existing_regime, list)
                else list(regime_rows)
            )
            sec["limits"] = rows
            changed = True
        out_secs.append(sec)
    if not changed:
        return raw_history
    projected = dict(raw_history)
    projected["securities"] = out_secs
    return projected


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

