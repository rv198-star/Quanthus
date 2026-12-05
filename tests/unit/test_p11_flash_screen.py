import json

from scripts.p11_flash_screen import response_clusters


def test_flash_response_accepts_only_batch_ids():
    clusters, invalid = response_clusters(
        {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "clusters": [
                                    {
                                        "flash_cluster_id": "f1",
                                        "member_event_ids": ["a"],
                                        "headline": "Quantum policy",
                                        "impacted_scope": ["digital_assets"],
                                        "materiality": "high",
                                        "reason": "policy impact",
                                    }
                                ]
                            }
                        )
                    }
                }
            ]
        },
        {"a", "b"},
    )
    assert invalid == []
    assert clusters[0]["member_event_ids"] == ["a"]


def test_flash_response_reports_invalid_ids():
    _, invalid = response_clusters(
        {"choices": [{"message": {"content": '{"clusters":[{"member_event_ids":["x"]}]}'}}]},
        {"a"},
    )
    assert invalid == ["x"]
