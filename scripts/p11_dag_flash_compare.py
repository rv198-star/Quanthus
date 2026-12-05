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
BUCKETS = {
    "MATCHED_AND_CARDED",
    "MATCHED_BUT_NOT_CARDED",
    "ROUTED_LOW_VALUE",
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


def freeze(
    input_path: Path, output: Path, *, knowledge_cutoff: str | None = None
) -> dict[str, Any]:
    rows = load_jsonl(input_path)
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
        "knowledge_cutoff": knowledge_cutoff,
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


def is_carded(row: dict[str, Any]) -> bool:
    return bool(
        row.get("carded")
        or row.get("card_id")
        or row.get("card_slot")
        or str(row.get("route") or "").upper() in {"CARD", "CARDED", "PROMOTE"}
    )


def is_low_value(row: dict[str, Any]) -> bool:
    value = _route_value(row)
    return any(token in value for token in ("low_value", "drop", "ordinary_stock", "no_event"))


def compare(
    frozen_path: Path,
    dag_path: Path,
    flash_path: Path,
    output: Path,
) -> dict[str, Any]:
    frozen = load_jsonl(frozen_path)
    input_by_id = {event_id(row, index): row for index, row in enumerate(frozen)}
    dag_rows = load_payload(dag_path, keys=("events", "records", "routes"))
    dag_by_id = {event_id(row, index): row for index, row in enumerate(dag_rows)}
    flash_rows = load_payload(flash_path, keys=("clusters", "events", "records"))
    flash_members: dict[str, dict[str, Any]] = {}
    for cluster in flash_rows:
        cluster_id = str(
            cluster.get("flash_cluster_id") or cluster.get("cluster_id") or event_id(cluster)
        )
        members = cluster.get("member_event_ids") or cluster.get("event_ids") or [event_id(cluster)]
        for member in members:
            flash_members[str(member)] = {**cluster, "flash_cluster_id": cluster_id}

    table = []
    for flash_event_id, flash in sorted(flash_members.items()):
        source = input_by_id.get(flash_event_id)
        dag = dag_by_id.get(flash_event_id)
        if source is None:
            bucket = "NOT_IN_INPUT"
        elif dag is None or is_low_value(dag):
            bucket = "ROUTED_LOW_VALUE"
        elif is_carded(dag):
            bucket = "MATCHED_AND_CARDED"
        else:
            bucket = "MATCHED_BUT_NOT_CARDED"
        table.append(
            {
                "event_id": flash_event_id,
                "flash_cluster_id": flash.get("flash_cluster_id"),
                "flash_headline": flash.get("headline") or flash.get("title"),
                "flash_materiality": flash.get("materiality"),
                "flash_impacted_scope": flash.get("impacted_scope"),
                "dag_route": dag.get("route") if dag else None,
                "dag_card_id": dag.get("card_id") if dag else None,
                "comparison_bucket": bucket,
                "source_present": source is not None,
            }
        )

    reverse_dag_only = [
        {"event_id": identifier, "dag_route": row.get("route"), "dag_card_id": row.get("card_id")}
        for identifier, row in sorted(dag_by_id.items())
        if is_carded(row) and identifier not in flash_members
    ]
    output.mkdir(parents=True, exist_ok=True)
    table_sha = write_jsonl(output / "EVENT-COMPARISON-TABLE.jsonl", table)
    (output / "EVENT-COMPARISON-TABLE.json").write_bytes(canonical(table))
    (output / "REVERSE-DAG-ONLY.json").write_bytes(canonical(reverse_dag_only))
    result = {
        "schema": SCHEMA,
        "mode": "compare",
        "production_mutation": False,
        "frozen_input_sha256": sha256(frozen_path.read_bytes()),
        "dag_input_sha256": sha256(dag_path.read_bytes()),
        "flash_input_sha256": sha256(flash_path.read_bytes()),
        "record_count": len(table),
        "reverse_dag_only_count": len(reverse_dag_only),
        "bucket_counts": {
            bucket: sum(row["comparison_bucket"] == bucket for row in table)
            for bucket in sorted(BUCKETS)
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
    freeze_parser.add_argument("--knowledge-cutoff")
    prompt_parser = subparsers.add_parser("prompt")
    prompt_parser.add_argument("--flash-input", type=Path, required=True)
    prompt_parser.add_argument("--output", type=Path, required=True)
    compare_parser = subparsers.add_parser("compare")
    compare_parser.add_argument("--frozen-input", type=Path, required=True)
    compare_parser.add_argument("--dag", type=Path, required=True)
    compare_parser.add_argument("--flash", type=Path, required=True)
    compare_parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "freeze":
        print(
            json.dumps(
                freeze(args.input, args.output, knowledge_cutoff=args.knowledge_cutoff),
                ensure_ascii=False,
            )
        )
    elif args.command == "prompt":
        print(json.dumps({"prompt": str(build_flash_prompt(args.flash_input, args.output))}))
    else:
        print(
            json.dumps(
                compare(args.frozen_input, args.dag, args.flash, args.output), ensure_ascii=False
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
