import json
from pathlib import Path

from scripts.p11_dag_flash_compare import compare, freeze


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def test_freeze_strips_dag_labels(tmp_path):
    source = tmp_path / "records.jsonl"
    write_jsonl(source, [{"article_id": 1, "title": "Quantum", "route": "DROP_LOW_VALUE"}])
    binding = tmp_path / "binding.json"
    binding.write_text(json.dumps({"result_date": "2026-12-07", "decision_cutoff": "09:25"}))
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
