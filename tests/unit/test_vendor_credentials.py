import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from quanthus import vendor_credentials as credentials


def credential_file(tmp_path: Path) -> Path:
    directory = tmp_path / "secrets"
    directory.mkdir(mode=0o700)
    path = directory / "vendor-keys.json"
    path.write_text(json.dumps({
        "schema": "quanthus-secrets/v1",
        "providers": {
            "finnhub": {"env_var": "NAMES_FROM_CONFIG", "key": "mock-value", "criticality": "optional"},
            "wind": {"env_var": "WIND_API_KEY", "key": "legacy-value", "criticality": None},
            "eia": {"env_var": "EIA_API_KEY", "key": "", "criticality": "required"},
            "alphavantage": {"env_var": "ALPHAVANTAGE_API_KEY", "key": "", "criticality": "optional"},
        },
    }))
    path.chmod(0o600)
    return path


def test_scope_and_required_gate(tmp_path, capsys):
    path = credential_file(tmp_path)
    args = ["--provider", "finnhub", "--provider", "eia", "--", "must-not-start"]
    with patch.object(credentials, "VENDOR_KEYS", path), patch.object(os, "execvpe") as launch:
        assert credentials.main(args) == 2
    launch.assert_not_called()
    message = capsys.readouterr().err
    assert '"finnhub": "AVAILABLE"' in message
    assert '"eia": "MISSING_REQUIRED"' in message
    assert "mock-value" not in message


def test_cli_injects_selected_names_and_clears_missing_optional(tmp_path, monkeypatch, capsys):
    path = credential_file(tmp_path)
    monkeypatch.setenv("ALPHAVANTAGE_API_KEY", "stale-value")
    monkeypatch.setenv("EIA_API_KEY", "unselected-value")
    with patch.object(credentials, "VENDOR_KEYS", path), patch.object(os, "execvpe") as launch:
        credentials.main(["--provider", "finnhub", "--provider", "alphavantage", "--", "example"])
    env = launch.call_args.args[2]
    assert env["NAMES_FROM_CONFIG"] == "mock-value"
    assert "ALPHAVANTAGE_API_KEY" not in env
    assert "EIA_API_KEY" not in env
    assert '"alphavantage": "MISSING_OPTIONAL"' in capsys.readouterr().err


def test_docker_env_assignments_do_not_enter_arguments(tmp_path):
    path = credential_file(tmp_path)
    args = ["--provider", "finnhub", "--docker-env-stdin", "--", sys.executable,
            "-c", "import sys; assert sys.stdin.read() == 'NAMES_FROM_CONFIG=mock-value\\n'",
            "--env-file", "/dev/stdin"]
    with patch.object(credentials, "VENDOR_KEYS", path):
        assert credentials.main(args) == 0


def test_legacy_provider_without_criticality_is_injected_as_optional(tmp_path):
    path = credential_file(tmp_path)
    with patch.object(credentials, "VENDOR_KEYS", path), patch.object(os, "execvpe") as launch:
        credentials.main(["--provider", "wind", "--", "example"])
    assert launch.call_args.args[2]["WIND_API_KEY"] == "legacy-value"


def test_refuses_broad_permissions_and_symlink(tmp_path):
    path = credential_file(tmp_path)
    path.chmod(0o644)
    with pytest.raises(ValueError, match="MODE_OR_OWNER"):
        credentials.selected_environment(path, ("finnhub",))
    link = path.with_name("link.json")
    link.symlink_to(path)
    with pytest.raises(OSError):
        credentials.selected_environment(link, ("finnhub",))
