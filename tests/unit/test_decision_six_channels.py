"""Offline contract tests for the six-channel three-model Decision adapter.

These tests use scripted transports only.  They pin the channel naming and
failover semantics that let a consumer treat Gemini, OpenAI and Jev as
three logical models while retaining six auditable wire routes as backup
and evidence channels.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from quanthus.decision_api import (
    ChoiceOption,
    ChoiceQuestion,
    DecisionHttpError,
    DecisionProviderExhaustedError,
    DecisionRequest,
    DecisionSchemaError,
    DecisionTimeoutError,
    PredicateQuestion,
    ReplayBackend,
    ScoreLevel,
    ScoreQuestion,
    build_priority_backend,
    load_channel_registry,
    load_provider_chain,
    parse_channel_registry,
    request_digest,
)

REGISTRY_PATH = Path("config/decision-channel-registry.v1.json")
CHAIN_PATH = Path("config/decision-providers-three-model.v2.json")

ENV = {
    "QUANTHUS_DECISION_KEY_MAGPIE": "magpie-test-key",
    "QUANTHUS_DECISION_KEY_OPENAI": "openai-test-key",
}

HOSTS = {
    "gemini-decision-gemini-decision-1": "https://gw.72live.com/v1/decisions",
    "magpie-gpt-6-luna": "https://gw.72live.com/v1/decisions",
    "magpie-jev-latest": "https://gw.72live.com/v1/decisions",
    "opencode-go-gemini-decision-1": "https://gw.72live.com/v1/decisions",
    "opencode-go-gpt-6-luna-decision": "https://gw.72live.com/v1/decisions",
    "opencode-go-jev-1-14": "https://gw.72live.com/v1/decisions",
}

MODELS = {
    "gemini-decision-gemini-decision-1": "gemini-decision/gemini-decision-1",
    "magpie-gpt-6-luna": "gpt-6-luna",
    "magpie-jev-latest": "typesafe/jev-latest",
    "opencode-go-gemini-decision-1": "opencode-go/gemini-decision-1",
    "opencode-go-gpt-6-luna-decision": "opencode-go/gpt-6-luna-decision",
    "opencode-go-jev-1-14": "opencode-go/jev-1.14",
}

RETURNED_MODELS = {
    "gemini-decision-gemini-decision-1": "gemini-decision/gemini-decision-1",
    "magpie-gpt-6-luna": "gpt-6-luna",
    "magpie-jev-latest": "jev-1.14.0",
    "opencode-go-gemini-decision-1": "gemini-decision-1",
    "opencode-go-gpt-6-luna-decision": "gpt-6-luna-decision",
    "opencode-go-jev-1-14": "jev-1.14",
}


def sample_questions() -> tuple:
    return (
        PredicateQuestion(instructions="判断输入是否描述公开政策事件。", name="is_policy"),
        ChoiceQuestion(
            instructions="该事件属于哪个影响层级？",
            name="event_tier",
            choices=(ChoiceOption("POLICY"), ChoiceOption("NOISE")),
        ),
        ScoreQuestion(
            instructions="评估冲击量级。",
            name="magnitude",
            levels=(ScoreLevel("none"), ScoreLevel("major")),
        ),
    )


def sample_request(**overrides) -> DecisionRequest:
    payload = {
        "model": "gemini-decision/gemini-decision-1",
        "input": "公开测试输入：某监管机构发布公开征求意见。",
        "questions": sample_questions(),
    }
    payload.update(overrides)
    return DecisionRequest(**payload)


def ga_response(route_id: str, *, usage: object = "default") -> dict:
    body = {
        "model": RETURNED_MODELS[route_id],
        "answers": [
            {"name": "is_policy", "type": "predicate", "probability": 0.91},
            {
                "name": "event_tier",
                "type": "choice",
                "choice": "POLICY",
                "confidence": 0.88,
                "probabilities": [
                    {"value": "POLICY", "probability": 0.88},
                    {"value": "NOISE", "probability": 0.12},
                ],
            },
            {
                "name": "magnitude",
                "type": "score",
                "score": 0.8,
                "confidence": 0.7,
                "probabilities": [
                    {"label": "none", "value": 0, "probability": 0.2},
                    {"label": "major", "value": 1, "probability": 0.8},
                ],
            },
        ],
    }
    if usage == "default":
        body["usage"] = {
            "input_tokens": 120,
            "output_tokens": 0,
            "input_tokens_details": {"cached_tokens": 0},
        }
    elif usage == "missing":
        pass
    elif isinstance(usage, dict):
        body["usage"] = usage
    return body


def scripted_transport(script):
    def post(url, payload, headers, timeout):
        key = (url, payload.get("model"))
        post.calls.append({"url": url, "payload": payload, "timeout": timeout})
        behavior = script[key]
        if isinstance(behavior, BaseException):
            raise behavior
        status, body = behavior
        raw = body if isinstance(body, str) else json.dumps(body)
        return status, raw

    post.calls = []
    return post


def key(route_id: str) -> tuple[str, str]:
    return HOSTS[route_id], MODELS[route_id]


def build_chain(transport):
    chain = load_provider_chain(CHAIN_PATH)
    return build_priority_backend(chain, transport=transport, environ=ENV)


class SixChannelRegistryTests(unittest.TestCase):
    def test_registry_loads_and_matches_executable_chain(self) -> None:
        registry = load_channel_registry(REGISTRY_PATH)
        chain = load_provider_chain(CHAIN_PATH)
        expected_cost_tiers = {
            "gemini-decision-gemini-decision-1": "independent-key-primary",
            "magpie-gpt-6-luna": "independent-key-primary",
            "magpie-jev-latest": "independent-key-primary",
            "opencode-go-gemini-decision-1": "opencode-go-subscription-backup",
            "opencode-go-gpt-6-luna-decision": "opencode-go-subscription-backup",
            "opencode-go-jev-1-14": "opencode-go-subscription-backup",
        }
        self.assertEqual(len(registry.channels), 6)
        self.assertEqual(len(chain.providers), 6)
        by_route = registry.by_route_id()
        self.assertEqual([spec.id for spec in chain.providers], list(by_route))
        for spec in chain.providers:
            record = by_route[spec.id]
            self.assertEqual(spec.model, record.wire_model)
            self.assertEqual(spec.base_url, record.base_url)
            self.assertEqual(spec.endpoint_path, record.endpoint_path)
            self.assertEqual(spec.api_key_env, record.api_key_env)
            self.assertEqual(spec.timeout_seconds, record.timeout_seconds)
            self.assertEqual(record.cost_tier, expected_cost_tiers[spec.id])
            self.assertTrue(record.evidence_ref)
            self.assertEqual(
                (record.gateway_id, record.dialect, record.wire_model),
                (record.gateway_id, record.dialect, spec.model),
            )

    def test_registry_rejects_duplicate_transport_identity(self) -> None:
        document = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
        duplicate = dict(document["channels"][0])
        duplicate["route_id"] = "copy"
        document["channels"].append(duplicate)
        with self.assertRaisesRegex(DecisionSchemaError, "IDENTITY_DUPLICATE"):
            parse_channel_registry(document)

    def test_registry_rejects_unknown_and_unqualified_without_blocker(self) -> None:
        document = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
        document["channels"][0]["unexpected"] = True
        with self.assertRaisesRegex(DecisionSchemaError, "CHANNEL_KEYS"):
            parse_channel_registry(document)
        document = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
        document["channels"][0]["status"] = "unqualified"
        with self.assertRaisesRegex(DecisionSchemaError, "BLOCKER_REQUIRED"):
            parse_channel_registry(document)


class SixChannelChainTests(unittest.TestCase):
    def test_all_six_channels_successful_wire_models(self) -> None:
        # one provider at a time: this verifies every configured wire model
        # and response binding without depending on failover order.
        for route_id in MODELS:
            with self.subTest(route_id=route_id):
                script = {key(route_id): (200, ga_response(route_id))}
                transport = scripted_transport(script)
                chain = load_provider_chain(CHAIN_PATH)
                enabled = [spec for spec in chain.providers if spec.id == route_id]
                self.assertEqual(len(enabled), 1)
                single = type(chain)(providers=tuple(enabled), max_attempts=1)
                backend = build_priority_backend(single, transport=transport, environ=ENV)
                response = backend.decide(sample_request(model=MODELS[route_id]))
                self.assertEqual(response.model, RETURNED_MODELS[route_id])
                self.assertEqual(len(response.answers), 3)
                self.assertEqual(len(transport.calls), 1)
                self.assertEqual(transport.calls[0]["payload"]["model"], MODELS[route_id])
                self.assertEqual(response.attempts[0]["provider_id"], route_id)
                self.assertEqual(response.attempts[0]["model"], MODELS[route_id])
                self.assertEqual(response.attempts[0]["dialect"], "openai-ga")

    def test_transient_primary_fails_over_across_models_before_backup(self) -> None:
        script = {
            key("gemini-decision-gemini-decision-1"): (503, {"error": "synthetic transient"}),
            key("magpie-gpt-6-luna"): (200, ga_response("magpie-gpt-6-luna")),
        }
        transport = scripted_transport(script)
        response = build_chain(transport).decide(sample_request())
        self.assertEqual(response.model, "gpt-6-luna")
        self.assertEqual(
            [call["payload"]["model"] for call in transport.calls],
            [
                "gemini-decision/gemini-decision-1",
                "gpt-6-luna",
            ],
        )
        self.assertEqual(response.attempts[0]["outcome"], "http_503")
        self.assertEqual(response.attempts[1]["outcome"], "answer")
        self.assertEqual(response.attempts[2]["outcome"], "not_dispatched")
        self.assertEqual(response.attempts[2]["skip_reason"], "answered_upstream")

    def test_timeout_uses_same_model_backup_only_after_other_primary_lanes(self) -> None:
        script = {
            key("gemini-decision-gemini-decision-1"): DecisionTimeoutError("synthetic timeout"),
            key("magpie-gpt-6-luna"): (503, {"error": "synthetic transient"}),
            key("magpie-jev-latest"): (503, {"error": "synthetic transient"}),
            key("opencode-go-gemini-decision-1"): (
                200,
                ga_response("opencode-go-gemini-decision-1"),
            ),
        }
        transport = scripted_transport(script)
        response = build_chain(transport).decide(sample_request())
        self.assertEqual(response.model, "gemini-decision-1")
        self.assertEqual(
            [call["payload"]["model"] for call in transport.calls],
            [
                "gemini-decision/gemini-decision-1",
                "gpt-6-luna",
                "typesafe/jev-latest",
                "opencode-go/gemini-decision-1",
            ],
        )

    def test_deterministic_statuses_do_not_failover(self) -> None:
        for status in (400, 401, 403, 404):
            with self.subTest(status=status):
                script = {
                    key("gemini-decision-gemini-decision-1"): (status, {"error": "deterministic"})
                }
                transport = scripted_transport(script)
                with self.assertRaises(DecisionHttpError) as raised:
                    build_chain(transport).decide(sample_request())
                self.assertEqual(raised.exception.status, status)
                self.assertEqual(len(transport.calls), 1)
                self.assertEqual(raised.exception.attempts[1]["outcome"], "not_dispatched")
                self.assertEqual(raised.exception.attempts[1]["skip_reason"], "deterministic_stop")

    def test_schema_rejection_does_not_failover(self) -> None:
        malformed = ga_response("gemini-decision-gemini-decision-1")
        malformed["answers"] = malformed["answers"][:2]
        script = {key("gemini-decision-gemini-decision-1"): (200, malformed)}
        transport = scripted_transport(script)
        with self.assertRaises(DecisionSchemaError):
            build_chain(transport).decide(sample_request())
        self.assertEqual(len(transport.calls), 1)

    def test_missing_usage_is_unknown_not_zero(self) -> None:
        body = ga_response("gemini-decision-gemini-decision-1", usage="missing")
        script = {key("gemini-decision-gemini-decision-1"): (200, body)}
        transport = scripted_transport(script)
        response = build_chain(transport).decide(sample_request())
        usage = response.attempts[0]["usage"]
        self.assertEqual(usage["status"], "unknown")
        self.assertEqual(usage["detail"], "usage_object_absent")

    def test_exhaustion_preserves_attempt_attribution(self) -> None:
        script = {
            key("gemini-decision-gemini-decision-1"): (503, "temporary"),
            key("magpie-gpt-6-luna"): (429, "rate limited"),
            key("magpie-jev-latest"): DecisionTimeoutError("timeout"),
            key("opencode-go-gemini-decision-1"): (500, "server"),
            key("opencode-go-gpt-6-luna-decision"): (502, "bad gateway"),
            key("opencode-go-jev-1-14"): (504, "gateway timeout"),
        }
        transport = scripted_transport(script)
        with self.assertRaises(DecisionProviderExhaustedError) as raised:
            build_chain(transport).decide(sample_request())
        attempts = raised.exception.attempts
        self.assertEqual(len(attempts), 6)
        self.assertEqual([item["provider_id"] for item in attempts], list(MODELS))
        self.assertEqual(attempts[0]["model"], "gemini-decision/gemini-decision-1")
        self.assertEqual(attempts[-1]["model"], "opencode-go/jev-1.14")
        self.assertEqual(len(transport.calls), 6)


class SixChannelReplayTests(unittest.TestCase):
    def test_replay_hit_and_miss_fail_closed(self) -> None:
        route_id = "opencode-go-jev-1-14"
        request = sample_request(model=MODELS[route_id])
        fixture = {
            "schema_version": "quanthus.decision-api-replay.v1",
            "responses": {
                request_digest(request): {
                    "dialect": "openai-ga",
                    "body": ga_response(route_id),
                    "recorded_at_epoch": 1,
                }
            },
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture.json"
            path.write_text(json.dumps(fixture), encoding="utf-8")
            replay = ReplayBackend(path, "openai-ga")
            response = replay.decide(request)
            self.assertEqual(response.model, RETURNED_MODELS[route_id])
            with self.assertRaisesRegex(DecisionSchemaError, "DECISION_REPLAY_MISS"):
                replay.decide(sample_request(model="opencode-go/gemini-decision-1"))

    def test_replay_schema_error_matches_live_binding(self) -> None:
        route_id = "opencode-go-jev-1-14"
        request = sample_request(model=MODELS[route_id])
        malformed = ga_response(route_id)
        malformed["answers"][1]["choice"] = "UNDECLARED"
        fixture = {
            "schema_version": "quanthus.decision-api-replay.v1",
            "responses": {
                request_digest(request): {
                    "dialect": "openai-ga",
                    "body": malformed,
                    "recorded_at_epoch": 1,
                }
            },
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture.json"
            path.write_text(json.dumps(fixture), encoding="utf-8")
            with self.assertRaisesRegex(DecisionSchemaError, "DECISION_CHOICE_UNDECLARED"):
                ReplayBackend(path, "openai-ga").decide(request)


if __name__ == "__main__":
    unittest.main()
