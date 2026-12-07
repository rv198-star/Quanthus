"""Pre-generate P11 explanation artifacts outside the formal seal window.

This script is the only live-model path. The formal operator/notifier path only
reads the artifact produced here. Missing, corrupt, stale-policy or fact-key
mismatched rows remain 暂缺 in the formal output.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from quanthus.sentiment.explanations import (
    POLICY_VERSION,
    SCHEMA,
    apply_explanations,
    chat_json_completion,
    collect_rows,
    write_cache,
)


def load_operator_mail(code_root: Path):
    spec = importlib.util.spec_from_file_location(
        "operator_mail", code_root / "config/sentiment/daily-eval/operator_mail.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--code-root", type=Path, required=True)
    parser.add_argument("--sealed", type=Path, required=True)
    parser.add_argument("--control", type=Path, default=None)
    parser.add_argument("--watchlist", type=Path, default=None)
    parser.add_argument("--artifact", type=Path, required=True)
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--model", default="deepseek-v4.1-flash")
    parser.add_argument("--base-url", default="https://gw.72live.com")
    parser.add_argument("--total-seconds", type=float, default=180.0)
    args = parser.parse_args()

    api_key = os.environ.get("QUANTHUS_DECISION_KEY_MAGPIE", "").strip()
    if not api_key:
        raise SystemExit("QUANTHUS_DECISION_KEY_MAGPIE missing")
    operator_mail = load_operator_mail(args.code_root)
    import time

    deadline = time.monotonic() + max(1.0, args.total_seconds)
    started = time.monotonic()

    def generator(messages):
        remaining = deadline - time.monotonic()
        if remaining <= 0.5:
            raise TimeoutError("PREGENERATION_TOTAL_DEADLINE")
        return chat_json_completion(
            messages,
            api_key=api_key,
            base_url=args.base_url,
            model=args.model,
            timeout_seconds=min(60.0, remaining),
        )

    # Build once without an artifact. This deliberately does no model I/O and
    # leaves placeholder rows; the rows are then fed to the offline pregeneration
    # cache updater below.
    package = operator_mail.build(
        args.sealed,
        args.scratch,
        control=args.control,
        watchlist=args.watchlist,
        explanation_cache=args.scratch / "missing-artifact.json",
    )
    rows = collect_rows(package["global_projection"])
    update_rows: dict[str, dict[str, str]] = {}
    apply_explanations(
        package["global_projection"],
        generator=generator,
        update_cache=update_rows,
    )
    write_cache(
        args.artifact,
        update_rows,
        model=args.model,
        generated_at=datetime.now(timezone.utc).isoformat(),
    )
    receipt = {
        "schema": "quanthus.sentiment.explanation-pregeneration-receipt.v1",
        "policy_version": POLICY_VERSION,
        "artifact_schema": SCHEMA,
        "artifact": str(args.artifact),
        "result_date": package["result_date"],
        "sealed_package_sha256": package["sealed_package_sha256"],
        "model": args.model,
        "row_count": len(rows),
        "written_count": len(update_rows),
        "missing_count": len(rows) - len(update_rows),
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    print(json.dumps(receipt, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()

