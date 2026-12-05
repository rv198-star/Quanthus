import hashlib
import json
from pathlib import Path

from scripts.p11_dag_flash_compare import compare, freeze
from scripts.p11_flash_screen import run as run_flash


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def test_freeze_strips_dag_labels(tmp_path):
    source = tmp_path / "records.jsonl"
    write_jsonl(source, [{"article_id": 1, "title": "Quantum", "route": "DROP_LOW_VALUE"}])
    sealed = tmp_path / "SEALED.json"
    sealed.write_text("sealed", encoding="utf-8")
    owner = tmp_path / "OWNER-RETURN.json"
    owner.write_text("owner", encoding="utf-8")
    binding = tmp_path / "binding.json"
    binding.write_text(
        json.dumps(
            {
                "result_date": "2026-12-07",
                "decision_cutoff": "2026-12-07T09:25:00+08:00",
                "sealed_path": str(sealed),
                "sealed_sha256": hashlib.sha256(sealed.read_bytes()).hexdigest(),
                "input_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                "owner_batches": [
                    {
                        "batch_id": "batch-1",
                        "path": str(owner),
                        "sha256": hashlib.sha256(owner.read_bytes()).hexdigest(),
                        "received_at": "2026-12-07T08:00:00+08:00",
                        "readable_at": "2026-12-07T08:00:01+08:00",
                    }
                ],
            }
        )
    )
    manifest = freeze(source, tmp_path / "frozen", binding_path=binding)
    flash_row = json.loads((tmp_path / "frozen" / "FLASH-INPUT.jsonl").read_text())
    assert manifest["record_count"] == 1
    assert flash_row["event_id"] == "1"
    assert "route" not in flash_row


def test_compare_assigns_four_buckets_and_reverse_check(tmp_path):
    frozen = tmp_path / "FROZEN-INPUT.jsonl"
    write_jsonl(
        frozen,
        [
            {"event_id": "a", "title": "A"},
            {"event_id": "b", "title": "B"},
            {"event_id": "c", "title": "C"},
            {"event_id": "d", "title": "D"},
        ],
    )
    dag = tmp_path / "dag.json"
    dag.write_text(
        json.dumps(
            {
                "events": [
                    {"event_id": "a", "route": "CARD", "card_id": "card-1"},
                    {"event_id": "b", "route": "ROUTE"},
                    {"event_id": "c", "route": "DROP_LOW_VALUE"},
                    {"event_id": "d", "route": "CARD", "card_id": "card-2"},
                ]
            }
        ),
        encoding="utf-8",
    )
    cards = tmp_path / "cards.json"
    cards.write_text(
        json.dumps(
            {
                "cards": [
                    {"card_id": "card-1", "member_event_ids": ["a"]},
                    {"card_id": "card-2", "member_event_ids": ["d"]},
                ]
            }
        ),
        encoding="utf-8",
    )
    clusters = tmp_path / "clusters.json"
    clusters.write_text(
        json.dumps(
            {
                "clusters": [
                    {"cluster_id": "cluster-a", "member_event_ids": ["a"]},
                    {"cluster_id": "cluster-d", "member_event_ids": ["d"]},
                ]
            }
        ),
        encoding="utf-8",
    )
    flash = tmp_path / "flash.json"
    flash.write_text(
        json.dumps(
            {
                "clusters": [
                    {"flash_cluster_id": "f-a", "member_event_ids": ["a"]},
                    {"flash_cluster_id": "f-b", "member_event_ids": ["b"]},
                    {"flash_cluster_id": "f-c", "member_event_ids": ["c"]},
                    {"flash_cluster_id": "f-x", "member_event_ids": ["x"]},
                ]
            }
        ),
        encoding="utf-8",
    )
    result = compare(
        frozen,
        dag,
        flash,
        tmp_path / "comparison",
        cards_path=cards,
        clusters_path=clusters,
    )
    assert result["bucket_counts"] == {
        "MATCHED_AND_CARDED": 1,
        "MATCHED_BUT_NOT_CARDED": 1,
        "NOT_IN_INPUT": 1,
        "ROUTED_LOW_VALUE": 1,
        "LINK_EVIDENCE_MISSING": 0,
    }
    assert result["reverse_dag_only_count"] == 1


def test_freeze_flash_mock_compare_e2e_with_failed_batch(tmp_path, monkeypatch):
    source = tmp_path / "records.jsonl"
    write_jsonl(
        source, [{"event_id": value, "title": value} for value in ["a", "b", "c", "d", "e"]]
    )
    sealed = tmp_path / "SEALED.json"
    sealed.write_text("sealed", encoding="utf-8")
    owner = tmp_path / "OWNER-RETURN.json"
    owner.write_text("owner", encoding="utf-8")
    binding = tmp_path / "binding.json"
    binding.write_text(
        json.dumps(
            {
                "result_date": "2026-12-07",
                "decision_cutoff": "2026-12-07T09:25:00+08:00",
                "sealed_path": str(sealed),
                "sealed_sha256": hashlib.sha256(sealed.read_bytes()).hexdigest(),
                "input_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                "owner_batches": [
                    {
                        "batch_id": "batch-1",
                        "path": str(owner),
                        "sha256": hashlib.sha256(owner.read_bytes()).hexdigest(),
                        "received_at": "2026-12-07T08:00:00+08:00",
                        "readable_at": "2026-12-07T08:00:01+08:00",
                    }
                ],
            }
        )
    )
    freeze_dir = tmp_path / "freeze"
    freeze(source, freeze_dir, binding_path=binding)
    monkeypatch.setenv("QUANTHUS_DECISION_KEY_MAGPIE", "test-key")
    calls = {"count": 0}

    def fake_fetch(request, timeout):
        calls["count"] += 1
        if calls["count"] == 3:
            return 500, {}, b'{"error":"temporary"}'
        payload = json.loads(request.data)
        records = json.loads(payload["messages"][1]["content"])["records"]
        member = records[0]["event_id"]
        response = {
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "clusters": [
                                    {
                                        "flash_cluster_id": "cluster-1",
                                        "member_event_ids": [member],
                                        "headline": member,
                                        "impacted_scope": ["industry"],
                                        "materiality": "high",
                                        "reason": "test",
                                    }
                                ]
                            }
                        )
                    }
                }
            ],
        }
        return 200, {}, json.dumps(response).encode()

    flash_output = tmp_path / "flash"
    flash_result = run_flash(
        freeze_dir,
        flash_output,
        batch_size=2,
        fetcher=fake_fetch,
        sleep=lambda _: None,
    )
    assert flash_result["answered_batches"] == 2
    assert flash_result["failed_batches"] == 1
    dag = tmp_path / "dag.json"
    dag.write_text(json.dumps({"events": []}), encoding="utf-8")
    comparison = compare(
        freeze_dir / "FROZEN-INPUT.jsonl",
        dag,
        flash_output / "FLASH-RESPONSE.jsonl",
        tmp_path / "e2e-comparison",
    )
    assert comparison["record_count"] == 2
    assert comparison["flash_failed_batch_count"] == 1
    assert comparison["bucket_counts"]["NOT_IN_INPUT"] == 0
