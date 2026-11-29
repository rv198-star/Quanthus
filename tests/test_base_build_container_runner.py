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


def test_dry_run_writes_nothing_to_host(tmp_path, monkeypatch):
    """R4: dry-run renders the command without creating or chowning the work root."""
    import os
    source = tmp_path / "source"
    (source / ".git").mkdir(parents=True)
    work = tmp_path / "work-root"
    job = tmp_path / "job.json"
    job.write_text(json.dumps({
        "work_root": str(work),
        "frozen": str(tmp_path / "frozen.json"),
        "roots": str(tmp_path / "roots.json"),
    }))
    contract = tmp_path / "contract.json"
    contract.write_text("{}")

    # make docker/image inspection deterministic and side-effect free
    monkeypatch.setattr(runner, "docker_prefix", lambda: ["echo-docker"])
    import subprocess as _sp

    class Result:
        returncode = 0
        stdout = "linux/arm64"

    monkeypatch.setattr(runner.subprocess, "run", lambda *a, **k: Result())
    monkeypatch.setattr(runner.platform, "machine", lambda: "aarch64")
    argv = [
        "materialize", "--image", "img", "--source", str(source),
        "--job", str(job), "--contract", str(contract), "--dry-run",
    ]
    monkeypatch.setattr("sys.argv", ["run-base-build-container", *argv])
    import io
    import contextlib
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        rc = runner.main()
    assert rc == 0
    assert not work.exists(), "dry-run must not create the work root"
    assert work.stat().st_uid if work.exists() else True


def test_existing_user_owned_work_root_is_never_reowned(tmp_path, monkeypatch):
    """R4: even under root control, an existing non-root-owned work root keeps
    its owner; only roots created by (or already owned by) root are handed to
    the runtime user."""
    import os
    source = tmp_path / "source"
    (source / ".git").mkdir(parents=True)
    work = tmp_path / "work-root"
    work.mkdir()
    job = tmp_path / "job.json"
    job.write_text(json.dumps({
        "work_root": str(work),
        "frozen": str(tmp_path / "frozen.json"),
        "roots": str(tmp_path / "roots.json"),
    }))
    contract = tmp_path / "contract.json"
    contract.write_text("{}")
    monkeypatch.setattr(runner, "docker_prefix", lambda: ["echo-docker"])

    class Result:
        returncode = 0
        stdout = "linux/arm64"

    monkeypatch.setattr(runner.subprocess, "run", lambda *a, **k: Result())
    monkeypatch.setattr(runner.platform, "machine", lambda: "aarch64")
    monkeypatch.setattr(runner.os, "geteuid", lambda: 0)
    chowned = []
    monkeypatch.setattr(runner.os, "chown", lambda *a: chowned.append(a))
    argv = [
        "materialize", "--image", "img", "--source", str(source),
        "--job", str(job), "--contract", str(contract), "--dry-run",
    ]
    monkeypatch.setattr("sys.argv", ["run-base-build-container", *argv])
    import io
    import contextlib
    with contextlib.redirect_stdout(io.StringIO()):
        runner.main()
    # dry-run: no chown at all even under root
    assert chowned == []
    # real run path with a pre-existing user-owned root: still no chown
    monkeypatch.setattr("sys.argv", ["run-base-build-container", *argv[:-1]])
    with contextlib.redirect_stdout(io.StringIO()):
        runner.main()
    assert chowned == [], "existing non-root-owned work root must not be claimed"

