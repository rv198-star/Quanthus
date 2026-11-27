"""Historical-daily-bar quote service for the replay desk (issue #748).

Fill rule authority: the written #724 replay-preparation section 4 rules
(round replay-scenarios-dev1-succ6-r1) supersede the earlier open-only
phase-1 matcher - open cross fills at the open, a buy low<=L<open or sell
high>=L>open fills AT THE LIMIT under the declared day-touch engineering
assumption, a one-way limit board (open=high=low=close at the amplitude
limit) is unfillable fail-closed, fills are whole-only, and T+1 sellable
plus fee 0.00 stay the ledger/paper account's own contracts.  The legacy
``match_limit`` keeps its frozen open-only signature for archived callers;
the engine fill path runs ``match_limit_v4``.  The service is
session-scoped: each instance is built for ONE trading date,
``quote_time`` is that session's real 15:00 close, and ``previous_close``
comes from the prior session's bar in the same slice.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any, Iterable

from quanthus.p12_paper.quotes import Quote

SHANGHAI = timezone(timedelta(hours=8))
SESSION_CLOSE = time(15, 0)


@dataclass(frozen=True)
class DayBar:
    """One security's real 1d bar for one session (price_basis=none)."""

    security_code: str
    trade_date: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int | None = None
    amount: Decimal | None = None
    security_name: str | None = None
    # The source row's own knowledge_from (R3 item 6) - the member's
    # declared observed clock, carried verbatim per bar, never the
    # parent manifest's rollup.
    knowledge_from: str | None = None
    # The actual member (parquet path) this bar was read from.
    source_member: str | None = None


class DailyBarQuoteService:
    """Session-scoped quote source over verified 1d bars.

    ``session_date`` is the trading day the quotes describe.  ``bars`` maps
    security_code -> DayBar for that session; ``previous`` maps code -> the
    prior session's DayBar (used for the +-band check, never for a live
    price).  A code with no bar reads ``unavailable`` with the honest
    reason - never a fabricated price.
    """

    def __init__(
        self,
        *,
        session_date: date,
        bars: dict[str, DayBar],
        previous: dict[str, DayBar] | None = None,
        source: str = "replay-1d",
    ) -> None:
        self._day = session_date
        self._bars = dict(bars)
        self._previous = dict(previous or {})
        self._source = source

    @property
    def session_date(self) -> date:
        return self._day

    def _sh_now(self) -> datetime:
        # The replay's "now" for market_state is the session close: orders
        # accepted by the desk are matched inside the one compressed step,
        # and expire_day_orders treats post-close as the day end.
        return datetime.combine(self._day, SESSION_CLOSE, tzinfo=SHANGHAI)

    def is_trading_day(self, day: date) -> bool:
        return day == self._day

    def market_state(self, moment: datetime | None = None) -> str:
        if moment is None:
            return "trading"
        now = moment.astimezone(SHANGHAI)
        if now.date() != self._day:
            return "holiday"
        hm = (now.hour, now.minute, now.second)
        if hm < (9, 30, 0):
            return "pre_open"
        if hm < (15, 0, 0):
            return "trading"
        return "closed"

    def continuous_auction(self, moment: datetime | None = None) -> bool:
        return self.market_state(moment) == "trading"

    def session(self) -> dict[str, Any]:
        return {
            "market_state": "trading",
            "trading_date": self._day.isoformat(),
            "server_time": self._sh_now().isoformat(),
            "continuous_auction": True,
            "next_open": datetime.combine(
                self._day, time(9, 30), tzinfo=SHANGHAI
            ).isoformat(),
        }

    def quote(self, code: str) -> Quote:
        bar = self._bars.get(str(code).zfill(6)) or self._bars.get(str(code))
        now = self._sh_now()
        if bar is None:
            return Quote(
                security_code=str(code),
                security_name=str(code),
                exchange="",
                status="unavailable",
                last_price=None,
                previous_close=None,
                open=None,
                high=None,
                low=None,
                volume_lots=None,
                quote_time=None,
                received_at=now,
                source="none",
                market_state="trading",
                stale=False,
                reason="no 1d bar for this security in the replay slice",
            )
        prev = self._previous.get(bar.security_code)
        return Quote(
            security_code=bar.security_code,
            security_name=bar.security_name or bar.security_code,
            exchange="",
            status="live",
            last_price=bar.close,
            previous_close=prev.close if prev else None,
            open=bar.open,
            high=bar.high,
            low=bar.low,
            volume_lots=bar.volume,
            quote_time=datetime.combine(bar.trade_date, SESSION_CLOSE, tzinfo=SHANGHAI),
            received_at=now,
            source=self._source,
            market_state="trading",
            stale=False,
            reason=None,
        )


def match_limit(side: str, limit_price: Decimal, bar: DayBar) -> Decimal | None:
    """The phase-1 replay fill rule (P11 口径): fills at the session OPEN.

    A pre-open limit order is matched against the T+1 session's real open:
    buy fills at bar.open when bar.open <= limit_price; sell fills at
    bar.open when bar.open >= limit_price; otherwise the order never fills.
    No intraday high/low optimisation - the named replay quote is the
    open, not the day's best print.  Returns the open fill price or None.
    """

    # The Base stores prices at 10 decimals; A-share orders and the
    # ledger's money rule are 2 decimals, so the session open quantizes
    # before it can become a fill price.
    open_2dp = bar.open.quantize(Decimal("0.01"))
    side = str(side).lower()
    if side == "buy":
        return open_2dp if open_2dp <= limit_price else None
    if side == "sell":
        return open_2dp if open_2dp >= limit_price else None
    return None


# ---------------------------------------------------------------------------
# #724 preparation-sheet section 4 written fill rules (round
# replay-scenarios-dev1-succ6-r1).  ``match_limit`` above stays the frozen
# open-only phase-1 matcher; the engine fill path uses ``match_limit_v4``.
# ---------------------------------------------------------------------------

# Written-rule reason vocabulary: one-way board unfillable is distinct from
# the plain no-touch so the evidence never blurs the fail-closed board case
# into an ordinary miss.
ONE_WAY_BOARD_UNFILLABLE = "ONE_WAY_LIMIT_BOARD_UNFILLABLE"
PRICE_NEVER_TOUCHED = "OPEN_BEYOND_LIMIT_NO_TOUCH"


@dataclass(frozen=True)
class MatchResultV4:
    """One section-4 match decision against one session's daily bar.

    fill_price      the whole-fill price (open or the limit itself), None
                    when the order never fills this session
    basis           "open" / "limit_touch" / None - which written branch
                    produced the fill
    touch_assumption True exactly when the fill rests on the declared
                    day-touch engineering assumption (the daily bar cannot
                    prove the intraday path crossed the limit; the replay
                    records the assumption instead of hiding it)
    reason          the named no-fill cause when fill_price is None
    board_bar       True when the bar is a one-way limit board
    """

    fill_price: Decimal | None
    basis: str | None
    touch_assumption: bool
    reason: str | None
    board_bar: bool


def _q2(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"))


def is_one_way_board(
    bar: DayBar,
    previous_close: Decimal | None,
    *,
    limit_ratio: Decimal = Decimal("0.10"),
    tolerance: Decimal = Decimal("0.005"),
) -> bool | None:
    """One-way limit board: open=high=low=close AND the close sits at the
    amplitude limit against the previous close.

    Returns True/False when the board test is decidable, None when the
    previous close is missing and the amplitude cannot be established -
    the matcher treats that indeterminate case fail-closed (unfillable),
    because section 4 admits a fill only when it is evidenced.
    """
    o, h, lo, c = (
        _q2(bar.open), _q2(bar.high), _q2(bar.low), _q2(bar.close),
    )
    if not (o == h == lo == c):
        return False
    if previous_close is None or previous_close == 0:
        return None
    pct = (c - previous_close) / previous_close
    if abs(pct) >= (limit_ratio - tolerance):
        return True
    # A flat bar away from the amplitude limit is an ordinary quiet day -
    # not a board; the open cross rule below decides fillability.
    return False


def match_limit_v4(
    side: str,
    limit_price: Decimal,
    bar: DayBar,
    previous_close: Decimal | None,
    *,
    limit_ratio: Decimal = Decimal("0.10"),
) -> MatchResultV4:
    """The #724 preparation-sheet section 4 written fill rule.

    buy : open <= L          -> fills AT THE OPEN (basis "open")
          low <= L < open    -> fills AT THE LIMIT (basis "limit_touch",
                                day-touch engineering assumption flagged)
          low > L            -> no fill (PRICE_NEVER_TOUCHED)
    sell: open >= L          -> fills AT THE OPEN
          high >= L > open   -> fills AT THE LIMIT (touch assumption)
          high < L           -> no fill (PRICE_NEVER_TOUCHED)
    One-way limit board (open=high=low=close at the amplitude limit, or an
    indeterminate flat bar with no previous close) is unfillable
    fail-closed - nothing evidences a fill, so none posts.  Whole fills
    only; the fee stays the account contract's 0.00 and T+1 sellability
    stays the ledger's own invariant.
    """
    side = str(side).lower()
    o, h, lo = _q2(bar.open), _q2(bar.high), _q2(bar.low)
    board = is_one_way_board(
        bar, previous_close, limit_ratio=limit_ratio
    )
    if board is not False:
        return MatchResultV4(
            fill_price=None,
            basis=None,
            touch_assumption=False,
            reason=(
                ONE_WAY_BOARD_UNFILLABLE
                if board is True
                else ONE_WAY_BOARD_UNFILLABLE + "_INDETERMINATE_PREV_CLOSE"
            ),
            board_bar=True,
        )
    if side == "buy":
        if o <= limit_price:
            return MatchResultV4(o, "open", False, None, False)
        if lo <= limit_price < o:
            return MatchResultV4(
                _q2(limit_price), "limit_touch", True, None, False
            )
        return MatchResultV4(None, None, False, PRICE_NEVER_TOUCHED, False)
    if side == "sell":
        if o >= limit_price:
            return MatchResultV4(o, "open", False, None, False)
        if h >= limit_price > o:
            return MatchResultV4(
                _q2(limit_price), "limit_touch", True, None, False
            )
        return MatchResultV4(None, None, False, PRICE_NEVER_TOUCHED, False)
    return MatchResultV4(None, None, False, PRICE_NEVER_TOUCHED, False)
