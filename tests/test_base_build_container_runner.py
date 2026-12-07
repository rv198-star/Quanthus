from __future__ import annotations

import importlib.machinery
import importlib.util
import json
from pathlib import Path

RUNNER_PATH = Path("ops/bin/run-base-build-container").resolve()
loader = importlib.machinery.SourceFileLoader("run_base_build_container", str(RUNNER_PATH))
spec = importlib.util.spec_from_loader("run_base_build_container", loader)
runner = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(runner)


def test_directory_checkout_git_metadata_is_only_dotgit(tmp_path):
    source = tmp_path / "source"
    (source / ".git").mkdir(parents=True)
    assert runner.git_metadata_roots(source) == [source / ".git"]


def test_linked_worktree_git_metadata_mounts_gitdir_and_commondir(tmp_path):
    common = tmp_path / "repo" / ".git"
    gitdir = common / "worktrees" / "linked"
    gitdir.mkdir(parents=True)
    (gitdir / "commondir").write_text("../..\n")
    source = tmp_path / "linked-source"
    source.mkdir()
    (source / ".git").write_text(f"gitdir: {gitdir}\n")

    assert runner.git_metadata_roots(source) == [gitdir, common]


def test_control_file_mounts_parent_once():
    command = []
    mounted = set()
    parent = Path("/controls")
    runner.add_control_file(command, parent / "job.json", mounted)
    runner.add_control_file(command, parent / "contract.json", mounted)

    assert command == [
        "--mount",
        "type=bind,source=/controls,target=/controls,readonly",
    ]
    assert json.dumps(command)
