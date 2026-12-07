"""Isolated P11 MVP sample replay driver, intended to run on CN02 only.

Copies sealed production evaluation evidence into an isolated work directory,
deterministically re-seals result days that production never sealed (no model
calls; existing CARD.json verdicts are reused byte-for-byte), then builds the
Chinese five-plus-one operator draft per day and records SHA256 hashes.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import shutil
import sys
from datetime import date, datetime
from pathlib import Path


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_operator_mail(code_root: Path):
    spec = importlib.util.spec_from_file_location(
        "operator_mail", code_root / "config/sentiment/daily-eval/operator_mail.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def replay_day(
    code_root: Path,
    production: Path,
    control_dir: Path,
    day: str,
    isolated_root: Path,
    watchlist: Path | None,
    explanation_cache: Path | None = None,
) -> dict[str, object]:
    """Copy one result day into isolation, reseal if needed, build the draft."""
    from quanthus.sentiment.daily_eval import Day, seal, verify_versions

    source = production / day
    target = isolated_root / "sealed" / day
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(source, target)
    for root_dir, _dirs, files in os.walk(target):
        os.chmod(root_dir, 0o755)
        for filename in files:
            os.chmod(os.path.join(root_dir, filename), 0o644)
    control_path = control_dir / f"{day}.json"
    control = json.loads(control_path.read_text())
    titles_path = target / "TITLES.json"
    if not titles_path.is_file():
        titles: dict[str, dict[str, str]] = {}
        for name in sorted(control.get("slots", {})):
            slot = control["slots"][name]
            owner_path = Path(slot["owner_path"])
            expected = slot.get("owner_sha256")
            if expected and sha256(owner_path) != expected:
                raise ValueError("OWNER_RETURN_DIGEST_MISMATCH")
            owner = json.loads(owner_path.read_text())
            for row in owner.get("window", {}).get("rows", []):
                title = str(row.get("title") or "").strip()
                if title:
                    kind = str(row.get("kind") or "")
                    grade = "official" if kind == "announcement-extracted-markdown" else "attributed"
                    titles.setdefault(
                        str(row["source_document_id"]),
                        {"title": title, "grade": grade, "source_id": str(row.get("source") or "")},
                    )
        titles_path.write_text(
            json.dumps(titles, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        )
    resealed = False
    if not (target / "SEALED.json").is_file():
        session = json.loads((target / "SESSION.json").read_text())
        day_obj = Day(
            date.fromisoformat(session["previous_session"]),
            date.fromisoformat(session["result_date"]),
        )
        slots = json.loads((target / "INPUTS.json").read_text())
        versions = verify_versions(code_root / "config/sentiment")
        seal(target, day_obj, versions, slots, control["preregistration_sha256"])
        resealed = True
    operator_mail = load_operator_mail(code_root)
    out_root = isolated_root / "operator-mail"
    package = operator_mail.build(
        target,
        out_root / day,
        control=control_path,
        watchlist=watchlist,
        explanation_cache=explanation_cache,
    )
    draft = out_root / day / "EMAIL-DRAFT.md"
    bundle = out_root / day / "EMAIL-PACKAGE.json"
    return {
        "result_date": day,
        "resealed_in_isolation": resealed,
        "draft": str(draft),
        "draft_sha256": sha256(draft),
        "package": str(bundle),
        "package_sha256": sha256(bundle),
        "sealed_receipt_sha256": sha256(target / "SEALED.json"),
        "publication_status": package["publication_status"],
        "cards": len(package["cards"]),
        "title_missing_count": package["global_projection"]["title_missing_count"],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--code-root", type=Path, required=True)
    parser.add_argument("--production", type=Path, required=True)
    parser.add_argument("--control-dir", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--days", nargs="+", required=True)
    parser.add_argument("--watchlist", type=Path, default=None)
    parser.add_argument("--explanation-cache-dir", type=Path, default=None)
    args = parser.parse_args()
    started = datetime.now().astimezone().isoformat(timespec="seconds")
    args.work.mkdir(parents=True, exist_ok=True)
    results = []
    failures = []
    for day in args.days:
        try:
            results.append(
                replay_day(
                    args.code_root,
                    args.production,
                    args.control_dir,
                    day,
                    args.work,
                    args.watchlist,
                    explanation_cache=(
                        args.explanation_cache_dir / f"{day}.json"
                        if args.explanation_cache_dir is not None
                        else None
                    ),
                )
            )
        except Exception as error:  # noqa: BLE001 - record bounded failure evidence
            failures.append({"result_date": day, "error": f"{type(error).__name__}: {error}"})
    receipt = {
        "schema": "quanthus.sentiment.isolated-sample-receipt.v1",
        "started_at": started,
        "completed_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "code_root": str(args.code_root),
        "production_source": str(args.production),
        "work": str(args.work),
        "days": results,
        "failures": failures,
    }
    receipt_path = args.work / "SAMPLE-RECEIPT.json"
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    print(json.dumps(receipt, ensure_ascii=False, sort_keys=True))
    if failures:
        sys.exit(1)


if __name__ == "__main__":
    main()

