import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier, Event

from quanthus.decision_api import DecisionTimeoutError
from quanthus.sentiment.decisions import OnlineBudget, PublicCase, Reservation, batch_request


def test_two_same_day_batches_reserve_before_dispatch(tmp_path, batch, policy):
    start = Barrier(3)
    ledger = tmp_path / "shared.sqlite"
    request = batch_request("primary", (PublicCase("news", "Local control"),))
    calls = []
    deadline = time.monotonic() + 4

    def fail(_, absolute):
        calls.append(absolute)
        raise DecisionTimeoutError("unknown use")

    def run():
        budget = OnlineBudget(
            policy, lambda _: Reservation(Decimal(".12"), 1), fail, ledger_path=ledger
        )
        start.wait(timeout=3)
        return budget.invoke_recorded(batch.trade_date, False, False, request, deadline)

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda _: run(), range(3)))
    assert sorted(result.reason for result in results) == [
        "BUDGET_SKIPPED",
        "ONLINE_DECISION_TIMEOUT",
        "ONLINE_DECISION_TIMEOUT",
    ]
    assert calls == [deadline, deadline]
    assert sum(item.batch_receipt_id is not None for item in results) == 2
    budget = OnlineBudget(policy, lambda _: Reservation(Decimal("0"), 1), fail, ledger_path=ledger)
    review = budget.invoke_recorded(batch.trade_date, True, True, request, deadline)
    assert review.reason == "BUDGET_SKIPPED"
    assert len(calls) == 2


def test_budget_expired_and_late_accounting(tmp_path, batch, policy):
    entered, release = Event(), Event()
    request = batch_request("primary", (PublicCase("news", "Local control"),))
    quoted = []
    ledger = tmp_path / "late.sqlite"

    def quote(_):
        quoted.append(True)
        return Reservation(Decimal(".12"), 1)

    def blocked(_, _deadline):
        entered.set()
        assert release.wait(timeout=5)
        error = DecisionTimeoutError("late unknown")
        error.wire_dispatched = True
        raise error

    budget = OnlineBudget(policy, quote, blocked, ledger_path=ledger)
    expired = budget.invoke_recorded(batch.trade_date, False, False, request, time.monotonic() - 1)
    assert expired.reason == "ONLINE_DECISION_TIMEOUT"
    assert expired.batch_receipt_id is None and not quoted and not ledger.exists()
    try:
        result = budget.invoke_recorded(
            batch.trade_date, False, False, request, time.monotonic() + 0.3
        )
        assert entered.is_set() and result.reason == "ONLINE_DECISION_TIMEOUT"
        assert result.response is None and result.batch_receipt_id
        assert budget.receipt(result.batch_receipt_id)["outcome"] == "PENDING"
    finally:
        release.set()
    stop = time.monotonic() + 2
    while (row := budget.receipt(result.batch_receipt_id))["outcome"] == "PENDING":
        assert time.monotonic() < stop
        time.sleep(0.01)
    assert row["outcome"] == "ONLINE_DECISION_TIMEOUT"
    assert row["attempts"][0]["usage"]["status"] == "unknown"
    assert row["reserved_usd"] == "0.12"
    assert result.response is None


def test_known_never_dispatched_is_distinguished_from_unknown(tmp_path, batch, policy):
    request = batch_request("primary", (PublicCase("news", "Local control"),))

    def fail(_, _deadline):
        error = DecisionTimeoutError("local admission failure")
        error.wire_dispatched = False
        raise error

    budget = OnlineBudget(
        policy, lambda _: Reservation(Decimal(".07"), 5), fail, ledger_path=tmp_path / "zero.sqlite"
    )
    result = budget.invoke_recorded(batch.trade_date, False, False, request, None)
    row = budget.receipt(result.batch_receipt_id)
    assert row["attempts"][0]["usage"]["status"] == "zero"
    assert row["reserved_usd"] == "0.07"
