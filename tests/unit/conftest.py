"""Shared test fixtures for the unit suite.

Pinned consumer root materialization (round enablement-finalization-dev1-succ6-r1):
the v2 consumer pin names a semantic commit with no standing checkout in the
shared worktree inventory.  Publish-path tests resolve the pinned loader through
resolve_pinned_v2_loader, which byte-verifies every pinned file in the resolved
root before any import - the environment override never weakens verification.
This session fixture materializes the pinned semantic commit once and exports
the override so tests exercise the real resolution chain; tests that manage
their own checkout (test_p11_real_p12_v2_939) keep overriding per-test and are
unaffected.  When the pin moves again the fixture follows the pin itself.
"""

from __future__ import annotations

import os
import subprocess

import pytest


@pytest.fixture(scope="session", autouse=True)
def _pinned_v2_consumer_root(tmp_path_factory):
    try:
        from quanthus.policy import find_project_root
        from quanthus.product_daily.recommendation.runtime_identity import consumer_identity_v2

        root = find_project_root()
        binding = consumer_identity_v2(root)
        if binding.get("pin_state") != "bound":
            yield None
            return
        commit = binding.get("source_commit", "")
        # a standing checkout at the exact pinned commit satisfies auto-discovery;
        # only materialize when none exists
        existing = subprocess.run(
            ["git", "worktree", "list", "--porcelain"],
            cwd=root, capture_output=True, text=True,
        ).stdout
        for block in existing.split("\n\n"):
            fields = dict(line.split(" ", 1) for line in block.splitlines() if " " in line)
            if fields.get("HEAD") == commit:
                yield None
                return
        dest = tmp_path_factory.mktemp("pinned-v2-consumer") / "checkout"
        subprocess.check_output(
            ["git", "worktree", "add", "--detach", str(dest), commit],
            cwd=root, text=True, stderr=subprocess.DEVNULL,
        )
        previous = os.environ.get("QUANTHUS_P12_CONSUMER_ROOT")
        os.environ["QUANTHUS_P12_CONSUMER_ROOT"] = str(dest)
        try:
            yield dest
        finally:
            if previous is None:
                os.environ.pop("QUANTHUS_P12_CONSUMER_ROOT", None)
            else:
                os.environ["QUANTHUS_P12_CONSUMER_ROOT"] = previous
            subprocess.run(
                ["git", "worktree", "remove", "--force", str(dest)],
                cwd=root, capture_output=True, text=True,
            )
    except Exception:
        # never mask a real test outcome with fixture infrastructure noise:
        # tests that genuinely need the pinned root surface their own failure
        yield None
