from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from quanthus.sentiment.contracts import (
    BatchKey,
    ListingBridge,
    ScanCandidate,
    SecurityKey,
    build_watch_envelope,
)
from quanthus.sentiment.trees import Policy

TZ = ZoneInfo("Asia/Shanghai")
POLICY_PATH = Path(__file__).resolve().parents[3] / "config/sentiment/dag.v1.json"


@pytest.fixture
def policy():
    return Policy.load(POLICY_PATH)


@pytest.fixture
def batch():
    close = datetime(2021, 3, 4, 15, tzinfo=TZ)
    next_day = datetime(2021, 3, 5, tzinfo=TZ)
    return BatchKey(
        "run",
        close.date(),
        next_day.date(),
        "snapshot",
        "close-to-next-open-v1",
        close,
        close,
        close,
        "1" * 40,
        *("2" * 64 for _ in range(5)),
    )


@pytest.fixture
def keys():
    return (
        SecurityKey("XSHE", "000001", "security-a"),
        SecurityKey("XSHG", "600001", "security-b"),
    )


@pytest.fixture
def bridges(batch, keys):
    return tuple(
        ListingBridge(key, "mapping-v1", batch.trade_date, None, batch.signal_close) for key in keys
    )


@pytest.fixture
def envelope(batch, keys, bridges):
    return build_watch_envelope(
        batch,
        tuple(ScanCandidate(key, "scan-" + key.security_id) for key in keys),
        (),
        bridges,
    )


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    import socket

    def blocked(*_args, **_kwargs):
        raise AssertionError("sentiment tests are offline")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)
