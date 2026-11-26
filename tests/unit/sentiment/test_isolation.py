import json
import subprocess
from pathlib import Path

import pytest

from quanthus.blueprint_progress import ProgressError, check_append_only
from quanthus.product_daily.contracts import ProductDailyError
from quanthus.product_daily.recommendation.release_contract import REGISTRY, load_verified_release

ROOT = Path(__file__).resolve().parents[3]


def test_existing_release_rejects_sentiment_semantic_root():
    git_root = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=False,
    )
    if git_root.returncode or Path(git_root.stdout.strip()).resolve() != ROOT:
        pytest.skip("release closure requires a Git clone or linked worktree with manifest history")
    registry = json.loads((ROOT / REGISTRY).read_text())
    for registration in registry["releases"]:
        manifest = json.loads((ROOT / registration["manifest_path"]).read_text())
        commit = manifest["code_entry"]["code_commit"]
        present = subprocess.run(
            ["git", "-C", str(ROOT), "cat-file", "-e", f"{commit}^{{commit}}"],
            capture_output=True,
            check=False,
        )
        assert present.returncode == 0, f"fetch manifest commit {commit} into this checkout"
        with pytest.raises(ProductDailyError) as error:
            load_verified_release(ROOT, registration["manifest_id"])
        assert error.value.reason_code == "manifest_closure_unverified"
        assert "semantic closure drifted" in str(error.value)


def test_competing_append_only_prefix_rejected():
    common = {"schema_version": "schema"}
    prior = {**common, "records": [{"id": "agreed"}, {"id": "left"}]}
    competing = {**common, "records": [{"id": "agreed"}, {"id": "right"}]}
    with pytest.raises(ProgressError, match="prior checkpoints edited or removed"):
        check_append_only(prior, competing)
