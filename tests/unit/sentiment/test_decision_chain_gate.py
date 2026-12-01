"""Gate tests for the unified six-channel decision chain in #759 rolling."""

from datetime import datetime, timedelta
from types import SimpleNamespace

from quanthus.decision_api import DecisionRequest, DecisionResponse, PredicateQuestion, TokenUsage
from quanthus.sentiment.daily_eval import (
    DECISION_CHAIN_MODELS,
    DECISION_CHAIN_PROVIDER_IDS,
    Calls,
    read,
    validate_decision_chain,
)
from quanthus.sentiment.evaluation_market import BJT

EXPECTED_TYPES = ("openai-ga",) * 3 + ("opencode-go-ga",) * 3


def _spec(index, **overrides):
    values = {
        "id": DECISION_CHAIN_PROVIDER_IDS[index],
        "type": EXPECTED_TYPES[index],
        "model": DECISION_CHAIN_MODELS[index],
        "base_url": "https://gw.72live.com",
        "endpoint_path": "/v1/decisions",
        "api_key_env": "QUANTHUS_DECISION_KEY_MAGPIE",
        "input_price_usd_per_mtok": 0,
        "output_price_usd_per_mtok": 0,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _chain(spec_overrides=None):
    spec_overrides = spec_overrides or {}
    providers = tuple(
        _spec(index, **spec_overrides.get(index, {}))
        for index in range(len(DECISION_CHAIN_PROVIDER_IDS))
    )
    return SimpleNamespace(enabled=lambda: providers, max_attempts=6)


def test_validate_decision_chain_accepts_exact_unified_chain():
    assert len(validate_decision_chain(_chain())) == 6


def test_validate_decision_chain_rejects_any_drift():
    cases = [
        {0: {"model": "google/gemini-decision-1"}},
        {1: {"id": "opencode-go-gpt-6-luna-decision"}},
        {2: {"type": "opencode-go-ga"}},
        {3: {"base_url": "https://api.openai.com"}},
        {4: {"endpoint_path": "/v1/chat/completions"}},
        {5: {"api_key_env": "QUANTHUS_DECISION_KEY_OPENAI"}},
        {0: {"input_price_usd_per_mtok": 1}},
    ]
    for overrides in cases:
        try:
            validate_decision_chain(_chain(overrides))
        except ValueError as error:
            assert "DECISION_CHAIN_CONFIGURATION_MISMATCH" in str(error)
        else:
            raise AssertionError(f"accepted drifted chain {overrides}")
    shallow = _chain()
    shallow.max_attempts = 1
    try:
        validate_decision_chain(shallow)
    except ValueError as error:
        assert "DECISION_CHAIN_CONFIGURATION_MISMATCH" in str(error)
    else:
        raise AssertionError("accepted max_attempts drift")


def _attempt(provider_id, model, outcome="answer"):
    return {
        "provider_id": provider_id,
        "model": model,
        "response_model": model if outcome == "answer" else None,
        "dialect": "openai-ga",
        "outcome": outcome,
        "elapsed_seconds": 0.01,
        "usage": {"status": "metered", "input_tokens": 1, "output_tokens": 0},
    }


def _request():
    return DecisionRequest(
        "gemini-decision/gemini-decision-1",
        "public evidence",
        (PredicateQuestion("Is this public evidence?", "probe"),),
    )


def _run(calls, tmp_path):
    result = calls.request(_request(), tmp_path)
    checkpoint = read(tmp_path / "1.json")
    return result, checkpoint


def test_calls_accept_primary_answer_with_full_evidence(tmp_path):
    class PrimaryBackend:
        def decide(self, request, deadline=None):
            assert deadline is not None
            response = DecisionResponse(
                answers=(),
                model="gemini-decision/gemini-decision-1",
                usage=TokenUsage(input_tokens=1),
                raw={"model": "gemini-decision/gemini-decision-1", "answers": []},
            )
            object.__setattr__(
                response,
                "attempts",
                (
                    _attempt(
                        "gemini-decision-gemini-decision-1", "gemini-decision/gemini-decision-1"
                    ),
                ),
            )
            return response

    calls = Calls(PrimaryBackend(), datetime.now(BJT) + timedelta(seconds=30))
    result, checkpoint = _run(calls, tmp_path)
    assert result is not None
    assert checkpoint["state"] == "answer"
    assert checkpoint["attempts"][0]["provider_id"] == "gemini-decision-gemini-decision-1"
    assert checkpoint["usage"]["input_tokens"] == 1


def test_calls_accept_backup_answer_as_formal_with_full_evidence(tmp_path):
    class BackupBackend:
        def decide(self, request, deadline=None):
            attempts = (
                _attempt(
                    "gemini-decision-gemini-decision-1",
                    "gemini-decision/gemini-decision-1",
                    outcome="http_503",
                ),
                _attempt("magpie-gpt-6-luna", "gpt-6-luna"),
            )
            raw = {
                "model": "gpt-6-luna",
                "answers": [],
                "usage": {"input_tokens": 1, "output_tokens": 0},
            }
            response = DecisionResponse(
                answers=(), model="gpt-6-luna", usage=TokenUsage(input_tokens=1), raw=raw
            )
            object.__setattr__(response, "attempts", attempts)
            return response

    calls = Calls(BackupBackend(), datetime.now(BJT) + timedelta(seconds=30))
    result, checkpoint = _run(calls, tmp_path)
    assert result is not None
    assert result.model == "gpt-6-luna"
    assert checkpoint["state"] == "answer"
    assert checkpoint["raw"]["model"] == "gpt-6-luna"
    assert [row["provider_id"] for row in checkpoint["attempts"]] == [
        "gemini-decision-gemini-decision-1",
        "magpie-gpt-6-luna",
    ]
    assert checkpoint["attempts"][1]["response_model"] == "gpt-6-luna"
