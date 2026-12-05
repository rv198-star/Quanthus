"""Read-only DAG versus DeepSeek 4.1 Flash comparison harness."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

SCHEMA = "p11.dag-flash-comparison.v1"
LABEL_KEYS = {
    "category",
    "cluster_key",
    "cluster_keys",
    "event_cluster_keys",
    "event_link_role",
    "event_types",
    "industry_code",
    "risk_flag",
    "route",
    "route_reason",
    "card_id",
    "card_slot",
}
QUALITY_BUCKETS = {
    "MATCHED_AND_CARDED",
    "MATCHED_BUT_NOT_CARDED",
    "ROUTED_LOW_VALUE",
    "NOT_IN_INPUT",
}
DIAGNOSTIC_STATES = {
    "CARDED",
    "CLUSTERED_NOT_CARDED",
    "IN_POOL_NOT_PROMOTED",
    "FILTERED_EXPLICIT",
    "LINK_EVIDENCE_MISSING",
    "NOT_IN_INPUT",
}


def canonical(value: Any) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError("COMPARISON_JSONL_OBJECT_REQUIRED")
            rows.append(row)
    return rows


def event_id(row: dict[str, Any], index: int = 0) -> str:
    for key in ("event_id", "article_id", "id", "url"):
        value = row.get(key)
        if value not in (None, ""):
            return str(value)
    return "derived:" + sha256(canonical(row))[:24] + f":{index}"


def strip_dag_labels(row: dict[str, Any]) -> dict[str, Any]:
    result = {key: value for key, value in row.items() if key not in LABEL_KEYS}
    result["event_id"] = event_id(row)
    return result


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> str:
    payload = b"".join(canonical(row) for row in rows)
    path.write_bytes(payload)
    return sha256(payload)


def freeze(input_path: Path, output: Path, *, binding_path: Path) -> dict[str, Any]:
    rows = load_jsonl(input_path)
    binding = json.loads(binding_path.read_text(encoding="utf-8"))
    if not isinstance(binding, dict) or not binding.get("result_date"):
        raise ValueError("COMPARISON_BINDING_REQUIRED")
    frozen_rows = []
    flash_rows = []
    for index, row in enumerate(rows):
        copied = dict(row)
        copied["event_id"] = event_id(copied, index)
        frozen_rows.append(copied)
        flash_rows.append(strip_dag_labels(copied))
    output.mkdir(parents=True, exist_ok=True)
    frozen_sha = write_jsonl(output / "FROZEN-INPUT.jsonl", frozen_rows)
    flash_sha = write_jsonl(output / "FLASH-INPUT.jsonl", flash_rows)
    manifest = {
        "schema": SCHEMA,
        "mode": "freeze",
        "production_mutation": False,
        "source_path": str(input_path),
        "cutoff_binding": binding,
        "cutoff_binding_sha256": sha256(binding_path.read_bytes()),
        "record_count": len(frozen_rows),
        "frozen_input_sha256": frozen_sha,
        "flash_input_sha256": flash_sha,
        "label_keys_removed_for_flash": sorted(LABEL_KEYS),
    }
    (output / "RUN-MANIFEST.json").write_bytes(canonical(manifest))
    return manifest


def _rows_from_payload(payload: Any, *, keys: tuple[str, ...]) -> list[dict[str, Any]]:
    rows: Any
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        rows = next((payload.get(key) for key in keys if isinstance(payload.get(key), list)), None)
        if rows is None:
            rows = [
                dict(value, event_id=key)
                for key, value in payload.items()
                if isinstance(value, dict)
            ]
    else:
        rows = []
    if not isinstance(rows, list):
        raise ValueError("COMPARISON_PAYLOAD_OBJECTS_REQUIRED")
    validated: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("COMPARISON_PAYLOAD_OBJECTS_REQUIRED")
        validated.append(row)
    return validated


def load_payload(path: Path, *, keys: tuple[str, ...]) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return _rows_from_payload(payload, keys=keys)


def _route_value(row: dict[str, Any]) -> str:
    return " ".join(
        str(row.get(key) or "") for key in ("route", "reason", "reason_code", "status")
    ).lower()


def _member_ids(row: dict[str, Any]) -> set[str]:
    members = row.get("member_event_ids") or row.get("event_ids") or row.get("members")
    if not isinstance(members, list):
        value = row.get("event_id") or row.get("article_id") or row.get("id")
        return {str(value)} if value not in (None, "") else set()
    return {str(value) for value in members if value not in (None, "")}


def _cluster_rows(path: Path | None, *, keys: tuple[str, ...]) -> list[dict[str, Any]]:
    if path is None:
        return []
    return load_payload(path, keys=keys)


def _cluster_map(rows: list[dict[str, Any]]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for index, row in enumerate(rows):
        members = _member_ids(row)
        cluster_id = str(
            row.get("cluster_id")
            or row.get("flash_cluster_id")
            or row.get("event_cluster_id")
            or "derived-cluster:" + sha256(canonical(sorted(members)))[:24] + f":{index}"
        )
        for member in members:
            mapping[member] = cluster_id
    return mapping


def _carded_ids(rows: list[dict[str, Any]]) -> set[str]:
    carded: set[str] = set()
    for row in rows:
        carded.update(_member_ids(row))
    return carded


def is_explicit_filter(row: dict[str, Any]) -> bool:
    value = _route_value(row)
    return any(
        token in value
        for token in (
            "drop_low_value",
            "filter",
            "no_event_short_circuit",
            "ordinary_stock_short_circuit",
        )
    )


def diagnostic_state(
    row: dict[str, Any] | None,
    *,
    event_id_value: str,
    clustered_ids: set[str],
    carded_ids: set[str],
) -> str:
    if row is None:
        return "LINK_EVIDENCE_MISSING"
    if event_id_value in carded_ids:
        return "CARDED"
    if is_explicit_filter(row):
        return "FILTERED_EXPLICIT"
    if event_id_value in clustered_ids:
        return "CLUSTERED_NOT_CARDED"
    return "IN_POOL_NOT_PROMOTED"


def compare(
    frozen_path: Path,
    dag_path: Path,
    flash_path: Path,
    output: Path,
    *,
    cards_path: Path | None = None,
    clusters_path: Path | None = None,
    reference_path: Path | None = None,
) -> dict[str, Any]:
    frozen = load_jsonl(frozen_path)
    input_by_id = {event_id(row, index): row for index, row in enumerate(frozen)}
    dag_rows = load_payload(dag_path, keys=("events", "records", "routes"))
    dag_by_id = {event_id(row, index): row for index, row in enumerate(dag_rows)}
    card_rows = _cluster_rows(cards_path, keys=("cards", "events", "records"))
    cluster_rows = _cluster_rows(clusters_path, keys=("clusters", "events", "records"))
    carded_ids = _carded_ids(card_rows)
    clustered_map = _cluster_map(cluster_rows)
    clustered_ids = set(clustered_map)
    flash_rows = load_payload(flash_path, keys=("clusters", "events", "records"))
    flash_clusters: dict[str, dict[str, Any]] = {}
    for index, cluster in enumerate(flash_rows):
        cluster_id = str(
            cluster.get("flash_cluster_id")
            or cluster.get("cluster_id")
            or "flash-cluster:" + sha256(canonical(sorted(_member_ids(cluster))))[:24] + f":{index}"
        )
        existing = flash_clusters.setdefault(
            cluster_id,
            {**cluster, "flash_cluster_id": cluster_id, "member_event_ids": []},
        )
        existing["member_event_ids"] = sorted(
            set(existing["member_event_ids"]) | _member_ids(cluster)
        )

    table = []
    for flash_cluster_id, flash in sorted(flash_clusters.items()):
        members = [str(value) for value in flash.get("member_event_ids", [])]
        known_members = [value for value in members if value in input_by_id]
        missing_members = [value for value in members if value not in input_by_id]
        member_states = {
            value: diagnostic_state(
                dag_by_id.get(value),
                event_id_value=value,
                clustered_ids=clustered_ids,
                carded_ids=carded_ids,
            )
            for value in known_members
        }
        if not known_members:
            bucket = "NOT_IN_INPUT"
        elif any(state == "CARDED" for state in member_states.values()):
            bucket = "MATCHED_AND_CARDED"
        elif any(state == "FILTERED_EXPLICIT" for state in member_states.values()):
            bucket = "ROUTED_LOW_VALUE"
        elif any(state == "LINK_EVIDENCE_MISSING" for state in member_states.values()):
            bucket = "LINK_EVIDENCE_MISSING"
        else:
            bucket = "MATCHED_BUT_NOT_CARDED"
        table.append(
            {
                "flash_cluster_id": flash_cluster_id,
                "member_event_ids": members,
                "missing_input_event_ids": missing_members,
                "known_input_event_ids": known_members,
                "flash_headline": flash.get("headline") or flash.get("title"),
                "flash_materiality": flash.get("materiality"),
                "flash_impacted_scope": flash.get("impacted_scope"),
                "dag_states": member_states,
                "comparison_bucket": bucket,
            }
        )

    flash_input_ids = {
        member
        for cluster in flash_clusters.values()
        for member in cluster.get("member_event_ids", [])
    }
    reverse_dag_only: list[dict[str, Any]] = []
    carded_cluster_ids = {
        value for value in (clustered_map.get(identifier) for identifier in carded_ids) if value
    }
    for cluster_id in sorted(carded_cluster_ids):
        members = [
            identifier for identifier in carded_ids if clustered_map.get(identifier) == cluster_id
        ]
        if not flash_input_ids.intersection(members):
            reverse_dag_only.append(
                {
                    "cluster_id": cluster_id,
                    "member_event_ids": sorted(members),
                }
            )
    reference_rows = (
        load_payload(reference_path, keys=("events", "records")) if reference_path else []
    )
    input_ids = set(input_by_id)
    supply_gaps = [
        {"reference_event_id": event_id(row, index), "reason": "REFERENCE_EVENT_ABSENT_FROM_INPUT"}
        for index, row in enumerate(reference_rows)
        if event_id(row, index) not in input_ids
    ]
    output.mkdir(parents=True, exist_ok=True)
    table_sha = write_jsonl(output / "EVENT-COMPARISON-TABLE.jsonl", table)
    (output / "EVENT-COMPARISON-TABLE.json").write_bytes(canonical(table))
    (output / "REVERSE-DAG-ONLY.json").write_bytes(canonical(reverse_dag_only))
    (output / "SUPPLY-GAPS.json").write_bytes(canonical(supply_gaps))
    result = {
        "schema": SCHEMA,
        "mode": "compare",
        "production_mutation": False,
        "frozen_input_sha256": sha256(frozen_path.read_bytes()),
        "dag_input_sha256": sha256(dag_path.read_bytes()),
        "flash_input_sha256": sha256(flash_path.read_bytes()),
        "record_count": len(table),
        "reverse_dag_only_count": len(reverse_dag_only),
        "reference_status": "AVAILABLE" if reference_path else "UNAVAILABLE",
        "supply_gap_count": len(supply_gaps),
        "bucket_counts": {
            bucket: sum(row["comparison_bucket"] == bucket for row in table)
            for bucket in sorted(QUALITY_BUCKETS | {"LINK_EVIDENCE_MISSING"})
        },
        "event_comparison_table_sha256": table_sha,
    }
    (output / "RESULT.json").write_bytes(canonical(result))
    checksums = []
    for path in sorted(
        path for path in output.iterdir() if path.is_file() and path.name != "SHA256SUMS"
    ):
        checksums.append(f"{sha256(path.read_bytes())}  {path.name}")
    (output / "SHA256SUMS").write_text("\n".join(checksums) + "\n", encoding="utf-8")
    return result


def build_flash_prompt(flash_input_path: Path, output: Path) -> Path:
    rows = load_jsonl(flash_input_path)
    payload = {
        "schema": "p11.flash-screen.v1",
        "model": "deepseek-v4.1-flash",
        "instructions": [
            "Merge reports describing the same event.",
            "Select events materially relevant to markets, policy or industry.",
            "Return JSON clusters with flash_cluster_id, member_event_ids, headline, "
            "impacted_scope, materiality and reason.",
        ],
        "records": rows,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(canonical(payload))
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    freeze_parser = subparsers.add_parser("freeze")
    freeze_parser.add_argument("--input", type=Path, required=True)
    freeze_parser.add_argument("--output", type=Path, required=True)
    freeze_parser.add_argument("--binding", type=Path, required=True)
    prompt_parser = subparsers.add_parser("prompt")
    prompt_parser.add_argument("--flash-input", type=Path, required=True)
    prompt_parser.add_argument("--output", type=Path, required=True)
    compare_parser = subparsers.add_parser("compare")
    compare_parser.add_argument("--frozen-input", type=Path, required=True)
    compare_parser.add_argument("--dag", type=Path, required=True)
    compare_parser.add_argument("--flash", type=Path, required=True)
    compare_parser.add_argument("--output", type=Path, required=True)
    compare_parser.add_argument("--cards", type=Path)
    compare_parser.add_argument("--clusters", type=Path)
    compare_parser.add_argument("--reference", type=Path)
    args = parser.parse_args()
    if args.command == "freeze":
        print(
            json.dumps(
                freeze(args.input, args.output, binding_path=args.binding),
                ensure_ascii=False,
            )
        )
    elif args.command == "prompt":
        print(json.dumps({"prompt": str(build_flash_prompt(args.flash_input, args.output))}))
    else:
        print(
            json.dumps(
                compare(
                    args.frozen_input,
                    args.dag,
                    args.flash,
                    args.output,
                    cards_path=args.cards,
                    clusters_path=args.clusters,
                    reference_path=args.reference,
                ),
                ensure_ascii=False,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
