"""Isolated dry-run reproduction of the P11 formal market-sealed daily build.

This runner never touches production: it hardlink-copies one production input
folder into an isolated workdir, then invokes the exact formal entries — the
daily_eval seal evaluation entry and the pre-transport operator_mail build —
so MARKET-FACTS.json is written and digest-bound by the production code path
itself. No member is hand-assembled. Nothing is sent: the build step is the
same pre-transport entry the notifier uses before any transport, and the
resend sender is never invoked, so no TRANSPORT-RECEIPT.json is produced.

The EMAIL-PACKAGE send_enabled/transport fields describe what the formal
notifier would do with the package downstream; they are schema constants of
the package format and do not indicate any send in this run.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

STRIP_MEMBERS = (
    "SEALED.json",
    "PUBLICATION.json",
    "MARKET-FACTS.json",
    "MATTERS.json",
    "FORECASTS.json",
    "BRIEF-CARDS.json",
)


def sha256_file(path: Path) -> str:
    body = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            body.update(chunk)
    return body.hexdigest()


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True)
    parser.add_argument("--result-date", required=True)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--production-root", type=Path, required=True)
    parser.add_argument("--adapter-path", type=Path, required=True)
    parser.add_argument("--receipt-root", type=Path, required=True)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--label-note", default="")
    args = parser.parse_args(argv)

    case_root = args.workdir / args.case
    shutil.rmtree(case_root, ignore_errors=True)
    (case_root / "control").mkdir(parents=True)
    result_date = args.result_date
    shutil.copy2(
        args.production_root / "control" / f"{result_date}.json",
        case_root / "control" / f"{result_date}.json",
    )
    source = args.production_root / "sealed" / result_date
    input_sealed_sha = sha256_file(source / "SEALED.json")
    target = case_root / "sealed" / result_date
    shutil.copytree(source, target, copy_function=os.link)
    for member in STRIP_MEMBERS:
        candidate = target / member
        if candidate.exists():
            os.unlink(candidate)

    # Formal evaluation entry, identical to the argv the cron launch wrapper
    # builds for the daily_eval seal mode; the candidate repo provides the
    # sentiment modules while the pinned adapter package provides the
    # decision runtime through the namespace path, exactly as production.
    sys.path.insert(0, str(args.repo / "src"))
    import quanthus  # noqa: E402

    quanthus.__path__.insert(0, str(args.adapter_path))
    from quanthus.sentiment.daily_eval import main as evaluate  # noqa: E402

    os.environ["P11_TDX_RECEIPT_ROOT"] = str(args.receipt_root)
    provider = args.production_root / "adapter/config/decision-providers-three-model.v2.json"
    sys.argv = [
        "daily_eval",
        "seal",
        "--config",
        str(args.repo / "config/sentiment"),
        "--control",
        str(case_root / "control" / (result_date + ".json")),
        "--out",
        str(case_root / "sealed"),
        "--adapter",
        str(provider),
    ]
    evaluate()

    receipt_path = target / "SEALED.json"
    if not receipt_path.is_file():
        print(json.dumps({"status": "SEALED_NOT_WRITTEN", "case": args.case}, ensure_ascii=False))
        return 1

    # Pre-transport formal build: exactly what the notifier invokes before
    # sending; the sender itself is never invoked in this run.
    operator_mail = _load_module(
        "operator_mail_dryrun", args.repo / "config/sentiment/daily-eval/operator_mail.py"
    )
    outdir = case_root / "out"
    operator_mail.build(target, outdir)

    receipt = json.loads(receipt_path.read_bytes())
    members = receipt.get("members", {})
    package = json.loads((outdir / "EMAIL-PACKAGE.json").read_bytes())
    binding = package.get("market_facts_binding") or {}
    projection = package["global_projection"]
    card = next(
        row for row in projection["fixed_global_cards"] if row["perspective"] == "market_temperature"
    )

    head = subprocess.run(
        ["git", "-C", str(args.repo), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    tree = subprocess.run(
        ["git", "-C", str(args.repo), "rev-parse", "HEAD^{tree}"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    contract_path = args.repo / "config/sentiment/market-temperature-minimum.v1.json"

    receipt_doc_dir = args.receipt_root / receipt.get("previous_session", "").replace("-", "")
    receipt_doc = receipt_doc_dir / "ADAPTER-RECEIPT.json"
    tdx_evidence = {}
    if receipt_doc.is_file():
        adapter_receipt = json.loads(receipt_doc.read_bytes())
        tdx_evidence = {
            "market_date": adapter_receipt.get("market_date"),
            "received_at": adapter_receipt.get("received_at"),
            "raw_sha256": adapter_receipt.get("raw_sha256"),
            "records_sha256": adapter_receipt.get("records_sha256"),
        }

    manifest = {
        "schema": "quanthus.sentiment.market-tdx-dryrun-manifest.v1",
        "case": args.case,
        "label_note": args.label_note,
        "candidate": {"commit": head, "tree": tree, "repo": str(args.repo)},
        "contract": {
            "path": "config/sentiment/market-temperature-minimum.v1.json",
            "sha256": sha256_file(contract_path) if contract_path.is_file() else None,
        },
        "isolated_receipt_root": str(args.receipt_root),
        "production_input": {
            "result_date": result_date,
            "sealed_sha256_before_strip": input_sealed_sha,
            "control_copy": str(case_root / "control" / (result_date + ".json")),
        },
        "tdx_evidence": tdx_evidence,
        "seal_output": {
            "decision_cutoff": receipt.get("decision_cutoff"),
            "planned_cutoff": receipt.get("cutoff"),
            "sealed_at": receipt.get("sealed_at"),
            "previous_session": receipt.get("previous_session"),
            "sealed_sha256": sha256_file(receipt_path),
            "publication_sha256": sha256_file(target / "PUBLICATION.json"),
            "market_member_sha256": members.get("MARKET-FACTS.json"),
            "market_file_present": (target / "MARKET-FACTS.json").is_file(),
        },
        "build_output": {
            "binding_status": binding.get("status"),
            "binding_reason": binding.get("reason"),
            "effective_cutoff": binding.get("effective_cutoff"),
            "card_status": card["status"],
            "card_summary": card["fact_summary"][:200],
            "draft_sha256": sha256_file(outdir / "EMAIL-DRAFT.md"),
            "package_sha256": sha256_file(outdir / "EMAIL-PACKAGE.json"),
        },
        "no_send_evidence": {
            "sender_invoked": False,
            "transport_receipt_exists": (outdir / "TRANSPORT-RECEIPT.json").exists(),
            "field_semantics": (
                "EMAIL-PACKAGE send_enabled/transport are schema constants describing what the "
                "formal notifier would do downstream; this run stops at the pre-transport build "
                "and never invokes the resend sender, so no TRANSPORT-RECEIPT.json exists."
            ),
        },
        "workdir": str(case_root),
    }
    manifest_path = case_root / "DRYRUN-MANIFEST.json"
    manifest_path.write_bytes(
        (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    )
    print(json.dumps({
        "status": "OK",
        "case": args.case,
        "manifest": str(manifest_path),
        "binding_status": manifest["build_output"]["binding_status"],
        "card_status": manifest["build_output"]["card_status"],
        "market_member_sha256": manifest["seal_output"]["market_member_sha256"],
    }, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

