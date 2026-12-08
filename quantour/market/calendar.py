"""Exchange trading calendars, holiday tables, and session-state evaluation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from quantour.market.models import SessionState

# Representative Indian NSE/BSE public holiday dates for 2025-2027 (weekdays only).
_INDIA_EXCHANGE_HOLIDAYS: frozenset[date] = frozenset({
    # 2025
    date(2025, 2, 26), date(2025, 3, 14), date(2025, 3, 31), date(2025, 4, 10),
    date(2025, 4, 14), date(2025, 4, 18), date(2025, 5, 1), date(2025, 8, 15),
    date(2025, 8, 27), date(2025, 10, 2), date(2025, 10, 21), date(2025, 10, 22),
    date(2025, 11, 5), date(2025, 12, 25),
    # 2026
    date(2026, 1, 15), date(2026, 1, 26), date(2026, 3, 3), date(2026, 3, 26),
    date(2026, 3, 31), date(2026, 4, 3), date(2026, 4, 14), date(2026, 5, 1),
    date(2026, 5, 28), date(2026, 6, 26), date(2026, 9, 14), date(2026, 10, 2),
    date(2026, 10, 20), date(2026, 11, 10), date(2026, 11, 24), date(2026, 12, 25),
    # 2027
    date(2027, 1, 26), date(2027, 3, 22), date(2027, 3, 26), date(2027, 4, 14),
    date(2027, 8, 15), date(2027, 10, 2), date(2027, 12, 25),
})

_US_EXCHANGE_HOLIDAYS: frozenset[date] = frozenset({
    date(2025, 1, 1), date(2025, 1, 20), date(2025, 2, 17), date(2025, 4, 18),
    date(2025, 5, 26), date(2025, 6, 19), date(2025, 7, 4), date(2025, 9, 1),
    date(2025, 11, 27), date(2025, 12, 25),
    date(2026, 1, 1), date(2026, 1, 19), date(2026, 2, 16), date(2026, 4, 3),
    date(2026, 5, 25), date(2026, 6, 19), date(2026, 7, 3), date(2026, 9, 7),
    date(2026, 11, 26), date(2026, 12, 25),
    date(2027, 1, 1), date(2027, 1, 18), date(2027, 2, 15), date(2027, 3, 26),
    date(2027, 5, 31), date(2027, 6, 18), date(2027, 7, 5), date(2027, 9, 6),
    date(2027, 11, 25), date(2027, 12, 24),
})

# London Stock Exchange (LSE) official non-business days for 2025-2027
_UK_EXCHANGE_HOLIDAYS: frozenset[date] = frozenset({
    # 2025
    date(2025, 1, 1), date(2025, 4, 18), date(2025, 4, 21), date(2025, 5, 5),
    date(2025, 5, 26), date(2025, 8, 25), date(2025, 12, 25), date(2025, 12, 26),
    # 2026
    date(2026, 1, 1), date(2026, 4, 3), date(2026, 4, 6), date(2026, 5, 4),
    date(2026, 5, 25), date(2026, 8, 31), date(2026, 12, 25), date(2026, 12, 28),
    # 2027
    date(2027, 1, 1), date(2027, 3, 26), date(2027, 3, 29), date(2027, 5, 3),
    date(2027, 5, 31), date(2027, 8, 30), date(2027, 12, 25), date(2027, 12, 27),
    date(2027, 12, 28),
})

# Tokyo Stock Exchange (TSE) holidays for 2025-2027
_JAPAN_EXCHANGE_HOLIDAYS: frozenset[date] = frozenset({
    # 2025
    date(2025, 1, 1), date(2025, 1, 2), date(2025, 1, 3), date(2025, 1, 13),
    date(2025, 2, 11), date(2025, 2, 24), date(2025, 3, 20), date(2025, 4, 29),
    date(2025, 5, 5), date(2025, 5, 6), date(2025, 7, 21), date(2025, 8, 11),
    date(2025, 9, 15), date(2025, 9, 23), date(2025, 10, 13), date(2025, 11, 3),
    date(2025, 11, 24), date(2025, 12, 31),
    # 2026
    date(2026, 1, 1), date(2026, 1, 2), date(2026, 1, 3), date(2026, 1, 12),
    date(2026, 2, 11), date(2026, 2, 23), date(2026, 3, 20), date(2026, 4, 29),
    date(2026, 5, 4), date(2026, 5, 5), date(2026, 5, 6), date(2026, 7, 20),
    date(2026, 8, 11), date(2026, 9, 21), date(2026, 9, 22), date(2026, 9, 23),
    date(2026, 10, 12), date(2026, 11, 3), date(2026, 11, 23), date(2026, 12, 31),
    # 2027
    date(2027, 1, 1), date(2027, 1, 2), date(2027, 1, 3), date(2027, 1, 11),
    date(2027, 2, 11), date(2027, 2, 23), date(2027, 3, 22), date(2027, 4, 29),
    date(2027, 5, 3), date(2027, 5, 4), date(2027, 5, 5), date(2027, 7, 19),
    date(2027, 8, 11), date(2027, 9, 20), date(2027, 9, 23), date(2027, 10, 11),
    date(2027, 11, 3), date(2027, 11, 23), date(2027, 12, 31),
})

# Hong Kong Exchange (HKEX) major public holidays for 2025-2027
_HK_EXCHANGE_HOLIDAYS: frozenset[date] = frozenset({
    # 2025
    date(2025, 1, 1), date(2025, 1, 29), date(2025, 1, 30), date(2025, 1, 31),
    date(2025, 4, 4), date(2025, 4, 18), date(2025, 4, 21), date(2025, 5, 1),
    date(2025, 5, 5), date(2025, 7, 1), date(2025, 10, 1), date(2025, 10, 7),
    date(2025, 10, 29), date(2025, 12, 25), date(2025, 12, 26),
    # 2026
    date(2026, 1, 1), date(2026, 2, 17), date(2026, 2, 18), date(2026, 2, 19),
    date(2026, 4, 3), date(2026, 4, 6), date(2026, 4, 7), date(2026, 5, 1),
    date(2026, 5, 25), date(2026, 6, 19), date(2026, 7, 1), date(2026, 9, 26),
    date(2026, 10, 1), date(2026, 10, 19), date(2026, 12, 25),
    # 2027
    date(2027, 1, 1), date(2027, 2, 8), date(2027, 2, 9), date(2027, 3, 26),
    date(2027, 3, 29), date(2027, 4, 5), date(2027, 5, 1), date(2027, 5, 13),
    date(2027, 7, 1), date(2027, 10, 1), date(2027, 12, 25), date(2027, 12, 27),
})

_UK_EARLY_CLOSES: tuple[tuple[date, time], ...] = (
    (date(2025, 12, 24), time(12, 30)),
    (date(2025, 12, 31), time(12, 30)),
    (date(2026, 12, 24), time(12, 30)),
    (date(2026, 12, 31), time(12, 30)),
    (date(2027, 12, 24), time(12, 30)),
    (date(2027, 12, 31), time(12, 30)),
)

_US_EARLY_CLOSES: tuple[tuple[date, time], ...] = (
    (date(2025, 7, 3), time(13, 0)),
    (date(2025, 11, 28), time(13, 0)),
    (date(2025, 12, 24), time(13, 0)),
    (date(2026, 11, 27), time(13, 0)),
    (date(2026, 12, 24), time(13, 0)),
    (date(2027, 11, 26), time(13, 0)),
    (date(2027, 12, 24), time(13, 0)),
)

_GLOBAL_CLOSURE_HOLIDAYS: frozenset[date] = frozenset({
    date(2025, 1, 1), date(2025, 12, 25),
    date(2026, 1, 1), date(2026, 12, 25),
    date(2027, 1, 1), date(2027, 12, 25),
})


@dataclass(frozen=True)
class TradingCalendar:
    calendar_id: str
    timezone_name: str
    regular_open: time | None
    regular_close: time | None
    pre_open: time | None = None
    post_close: time | None = None
    holidays: frozenset[date] = frozenset()
    early_closes: tuple[tuple[date, time], ...] = ()
    is_24x5: bool = False
    daily_maintenance_start: time | None = None
    daily_maintenance_end: time | None = None
    weekdays: tuple[int, ...] = (0, 1, 2, 3, 4)

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone_name)

    def regular_close_for(self, local_date: date) -> time | None:
        for d, close_t in self.early_closes:
            if d == local_date:
                return close_t
        return self.regular_close

    def is_early_close_day(self, local_date: date) -> bool:
        return any(d == local_date for d, _ in self.early_closes)


_CALENDARS: dict[str, TradingCalendar] = {
    "nse": TradingCalendar(
        calendar_id="nse",
        timezone_name="Asia/Kolkata",
        regular_open=time(9, 15),
        regular_close=time(15, 30),
        pre_open=time(9, 0),
        post_close=time(16, 0),
        holidays=_INDIA_EXCHANGE_HOLIDAYS,
    ),
    "bse": TradingCalendar(
        calendar_id="bse",
        timezone_name="Asia/Kolkata",
        regular_open=time(9, 15),
        regular_close=time(15, 30),
        pre_open=time(9, 0),
        post_close=time(16, 0),
        holidays=_INDIA_EXCHANGE_HOLIDAYS,
    ),
    "us_equity": TradingCalendar(
        calendar_id="us_equity",
        timezone_name="America/New_York",
        regular_open=time(9, 30),
        regular_close=time(16, 0),
        pre_open=time(4, 0),
        post_close=time(20, 0),
        holidays=_US_EXCHANGE_HOLIDAYS,
        early_closes=_US_EARLY_CLOSES,
    ),
    "lse": TradingCalendar(
        calendar_id="lse",
        timezone_name="Europe/London",
        regular_open=time(8, 0),
        regular_close=time(16, 30),
        pre_open=time(7, 50),
        post_close=time(16, 35),
        holidays=_UK_EXCHANGE_HOLIDAYS,
        early_closes=_UK_EARLY_CLOSES,
    ),
    "tse": TradingCalendar(
        calendar_id="tse",
        timezone_name="Asia/Tokyo",
        regular_open=time(9, 0),
        regular_close=time(15, 30),
        holidays=_JAPAN_EXCHANGE_HOLIDAYS,
    ),
    "hkex": TradingCalendar(
        calendar_id="hkex",
        timezone_name="Asia/Hong_Kong",
        regular_open=time(9, 30),
        regular_close=time(16, 0),
        pre_open=time(9, 0),
        holidays=_HK_EXCHANGE_HOLIDAYS,
    ),
    "fx_24x5": TradingCalendar(
        calendar_id="fx_24x5",
        timezone_name="Europe/London",
        regular_open=None,
        regular_close=None,
        holidays=_GLOBAL_CLOSURE_HOLIDAYS,
        is_24x5=True,
    ),
    "cme_futures": TradingCalendar(
        calendar_id="cme_futures",
        timezone_name="America/New_York",
        regular_open=None,
        regular_close=None,
        holidays=_GLOBAL_CLOSURE_HOLIDAYS,
        is_24x5=True,
        daily_maintenance_start=time(17, 0),
        daily_maintenance_end=time(18, 0),
    ),
}


@dataclass(frozen=True)
class MarketSessionStatus:
    calendar_id: str
    timezone_name: str
    state: SessionState
    is_open: bool
    provider_market_state: str | None
    as_of_exchange_time: str
    reason: str
    expected_bar_step_minutes: int | None = None


def get_trading_calendar(calendar_id: str) -> TradingCalendar:
    key = calendar_id.lower()
    if key not in _CALENDARS:
        return _CALENDARS["nse"]
    return _CALENDARS[key]


def evaluate_market_session(
    calendar_id: str,
    *,
    now_utc: datetime | None = None,
    provider_market_state: str | None = None,
) -> MarketSessionStatus:
    """Determine structured session status using exchange timezone, weekends, and holidays."""
    cal = get_trading_calendar(calendar_id)
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    local_dt = now.astimezone(cal.tz)
    local_date = local_dt.date()
    local_time = local_dt.time().replace(tzinfo=None)
    as_of_str = local_dt.isoformat()

    if cal.is_24x5:
        if local_date in cal.holidays:
            return MarketSessionStatus(
                calendar_id=cal.calendar_id,
                timezone_name=cal.timezone_name,
                state="closed_holiday",
                is_open=False,
                provider_market_state=provider_market_state,
                as_of_exchange_time=as_of_str,
                reason="Exchange closed for scheduled holiday.",
            )
        wd = now.weekday()  # Mon=0 .. Sun=6
        # Closed roughly Friday 22:00 UTC .. Sunday 22:00 UTC
        closed_weekend = (wd == 4 and now.time() >= time(22, 0)) or wd == 5 or (wd == 6 and now.time() < time(22, 0))
        if closed_weekend:
            return MarketSessionStatus(
                calendar_id=cal.calendar_id,
                timezone_name=cal.timezone_name,
                state="closed_weekend",
                is_open=False,
                provider_market_state=provider_market_state,
                as_of_exchange_time=as_of_str,
                reason="Weekend global FX/futures closure.",
            )
        if cal.daily_maintenance_start and cal.daily_maintenance_end:
            if cal.daily_maintenance_start <= local_time < cal.daily_maintenance_end:
                return MarketSessionStatus(
                    calendar_id=cal.calendar_id,
                    timezone_name=cal.timezone_name,
                    state="closed_after_hours",
                    is_open=False,
                    provider_market_state=provider_market_state,
                    as_of_exchange_time=as_of_str,
                    reason="Daily exchange maintenance break (17:00-18:00 ET).",
                )
        return MarketSessionStatus(
            calendar_id=cal.calendar_id,
            timezone_name=cal.timezone_name,
            state="regular",
            is_open=True,
            provider_market_state=provider_market_state,
            as_of_exchange_time=as_of_str,
            reason="24x5 session open.",
        )

    if local_date.weekday() not in cal.weekdays:
        return MarketSessionStatus(
            calendar_id=cal.calendar_id,
            timezone_name=cal.timezone_name,
            state="closed_weekend",
            is_open=False,
            provider_market_state=provider_market_state,
            as_of_exchange_time=as_of_str,
            reason="Exchange closed for weekend.",
        )

    if local_date in cal.holidays:
        return MarketSessionStatus(
            calendar_id=cal.calendar_id,
            timezone_name=cal.timezone_name,
            state="closed_holiday",
            is_open=False,
            provider_market_state=provider_market_state,
            as_of_exchange_time=as_of_str,
            reason="Exchange closed for scheduled holiday.",
        )

    assert cal.regular_open is not None and cal.regular_close is not None
    eff_close = cal.regular_close_for(local_date) or cal.regular_close
    early = cal.is_early_close_day(local_date)
    if cal.regular_open <= local_time <= eff_close:
        return MarketSessionStatus(
            calendar_id=cal.calendar_id,
            timezone_name=cal.timezone_name,
            state="regular",
            is_open=True,
            provider_market_state=provider_market_state,
            as_of_exchange_time=as_of_str,
            reason=(
                f"Early-close trading session open (closes {eff_close.strftime('%H:%M')})."
                if early
                else "Regular trading session open."
            ),
        )

    if cal.pre_open and cal.pre_open <= local_time < cal.regular_open:
        return MarketSessionStatus(
            calendar_id=cal.calendar_id,
            timezone_name=cal.timezone_name,
            state="pre_market",
            is_open=False,
            provider_market_state=provider_market_state,
            as_of_exchange_time=as_of_str,
            reason="Pre-market session.",
        )

    eff_post_close = cal.post_close
    if early and cal.post_close is not None:
        post_gap = datetime.combine(local_date, cal.post_close) - datetime.combine(local_date, cal.regular_close)
        eff_post_close = (datetime.combine(local_date, eff_close) + max(timedelta(0), post_gap)).time()

    if eff_post_close and eff_close < local_time <= eff_post_close:
        return MarketSessionStatus(
            calendar_id=cal.calendar_id,
            timezone_name=cal.timezone_name,
            state="after_market",
            is_open=False,
            provider_market_state=provider_market_state,
            as_of_exchange_time=as_of_str,
            reason="Post-close session (early-close day)." if early else "Post-close session.",
        )

    return MarketSessionStatus(
        calendar_id=cal.calendar_id,
        timezone_name=cal.timezone_name,
        state="closed_after_hours",
        is_open=False,
        provider_market_state=provider_market_state,
        as_of_exchange_time=as_of_str,
        reason=(
            f"Exchange closed early ({eff_close.strftime('%H:%M')} half-day close)."
            if early
            else "Outside regular trading hours."
        ),
    )


def is_expected_trading_timestamp(calendar_id: str, ts_utc: datetime) -> bool:
    """Return True when ts_utc falls within regular session (or valid day on daily bars)."""
    status = evaluate_market_session(calendar_id, now_utc=ts_utc)
    if status.state == "regular":
        return True
    # Allow closing auction / boundary timestamps within 2 minutes of close
    cal = get_trading_calendar(calendar_id)
    if cal.is_24x5 or cal.regular_close is None:
        return status.is_open
    local_dt = ts_utc.astimezone(cal.tz)
    if local_dt.date().weekday() not in cal.weekdays or local_dt.date() in cal.holidays:
        return False
    eff_close = cal.regular_close_for(local_dt.date()) or cal.regular_close
    close_dt = datetime.combine(local_dt.date(), eff_close, tzinfo=cal.tz)
    return abs(local_dt - close_dt) <= timedelta(minutes=2)


_INTRADAY_SECONDS: dict[str, int] = {
    "1m": 60,
    "2m": 120,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
}


def is_trading_day(calendar_or_id: TradingCalendar | str, local_date: date) -> bool:
    """Return True when `local_date` is a scheduled regular trading session for the exchange."""
    cal = get_trading_calendar(calendar_or_id) if isinstance(calendar_or_id, str) else calendar_or_id
    if local_date.weekday() not in cal.weekdays or local_date in cal.holidays:
        return False
    if cal.calendar_id == "tse" and (
        (local_date.month == 12 and local_date.day == 31)
        or (local_date.month == 1 and local_date.day in (1, 2, 3))
    ):
        return False
    return True


def last_trading_date_of_year(calendar_id: str, year: int) -> date:
    """Return the final scheduled trading date in calendar `year` for `calendar_id`."""
    cal = get_trading_calendar(calendar_id)
    cur = date(year, 12, 31)
    while cur.year == year:
        if is_trading_day(cal, cur):
            return cur
        cur -= timedelta(days=1)
    return date(year, 12, 31)


def week_last_trading_date(calendar_id: str, week_date: date) -> date:
    """Return the last scheduled trading date in the Mon-Sun calendar week containing `week_date`."""
    cal = get_trading_calendar(calendar_id)
    week_start = week_date - timedelta(days=week_date.weekday())
    week_end = week_start + timedelta(days=6)
    cur = week_end
    while cur >= week_start:
        if is_trading_day(cal, cur):
            return cur
        cur -= timedelta(days=1)
    return week_start + timedelta(days=4)


def expected_trading_dates(calendar_id: str, start_date: date, end_date: date) -> list[date]:
    """Return scheduled trading dates within `[start_date, end_date]` inclusive."""
    if start_date > end_date:
        return []
    cal = get_trading_calendar(calendar_id)
    out: list[date] = []
    cur = start_date
    while cur <= end_date:
        if is_trading_day(cal, cur):
            out.append(cur)
        cur += timedelta(days=1)
    return out


def _subtract_utc_interval(
    intervals: list[tuple[datetime, datetime]],
    cut_start: datetime,
    cut_end: datetime,
) -> list[tuple[datetime, datetime]]:
    if cut_end <= cut_start:
        return intervals
    out: list[tuple[datetime, datetime]] = []
    for a, b in intervals:
        if b <= cut_start or a >= cut_end:
            out.append((a, b))
        else:
            if a < cut_start:
                out.append((a, cut_start))
            if cut_end < b:
                out.append((cut_end, b))
    return out


def trading_session_windows(
    calendar_id: str,
    start_utc: datetime,
    end_utc: datetime,
) -> list[tuple[datetime, datetime, float]]:
    """Return ordered `(start_utc, end_utc, active_minutes)` trading windows overlapping `[start_utc, end_utc]`."""
    start_u = start_utc.astimezone(timezone.utc) if start_utc.tzinfo else start_utc.replace(tzinfo=timezone.utc)
    end_u = end_utc.astimezone(timezone.utc) if end_utc.tzinfo else end_utc.replace(tzinfo=timezone.utc)
    if end_u <= start_u:
        return []

    cal = get_trading_calendar(calendar_id)
    windows: list[tuple[datetime, datetime, float]] = []

    if cal.is_24x5:
        utc_start_d = start_u.date() - timedelta(days=1)
        utc_end_d = end_u.date() + timedelta(days=1)
        cur_utc_d = utc_start_d
        base_segs: list[tuple[datetime, datetime]] = [(start_u, end_u)]
        while cur_utc_d <= utc_end_d:
            if cur_utc_d.weekday() == 4:
                # CME opens Sun 18:00 ET (~23:00 UTC); spot FX data only starts Monday 00:00 UTC.
                fri_close = datetime.combine(cur_utc_d, time(22, 30), tzinfo=timezone.utc)
                reopen_utc = (
                    datetime.combine(cur_utc_d + timedelta(days=3), time(0, 0), tzinfo=timezone.utc)
                    if cal.calendar_id == "fx_24x5"
                    else datetime.combine(cur_utc_d + timedelta(days=2), time(22, 0), tzinfo=timezone.utc)
                )
                base_segs = _subtract_utc_interval(base_segs, fri_close, reopen_utc)
            cur_utc_d += timedelta(days=1)

        local_d = start_u.astimezone(cal.tz).date() - timedelta(days=1)
        local_end_d = end_u.astimezone(cal.tz).date() + timedelta(days=1)
        while local_d <= local_end_d:
            if local_d in cal.holidays:
                h_start = datetime.combine(local_d, time(0, 0), tzinfo=cal.tz).astimezone(timezone.utc)
                h_end = datetime.combine(local_d + timedelta(days=1), time(0, 0), tzinfo=cal.tz).astimezone(timezone.utc)
                base_segs = _subtract_utc_interval(base_segs, h_start, h_end)
            if cal.daily_maintenance_start and cal.daily_maintenance_end:
                m_start = datetime.combine(local_d, cal.daily_maintenance_start, tzinfo=cal.tz).astimezone(timezone.utc)
                m_end = datetime.combine(local_d, cal.daily_maintenance_end, tzinfo=cal.tz).astimezone(timezone.utc)
                base_segs = _subtract_utc_interval(base_segs, m_start, m_end)
            local_d += timedelta(days=1)

        # Split continuous 24x5 intervals cleanly per local exchange date for per-day density checks
        local_d = start_u.astimezone(cal.tz).date()
        local_end_d = end_u.astimezone(cal.tz).date()
        while local_d <= local_end_d:
            day_s = datetime.combine(local_d, time(0, 0), tzinfo=cal.tz).astimezone(timezone.utc)
            day_e = datetime.combine(local_d + timedelta(days=1), time(0, 0), tzinfo=cal.tz).astimezone(timezone.utc)
            for seg_s, seg_e in base_segs:
                w0 = max(seg_s, day_s)
                w1 = min(seg_e, day_e)
                if w1 > w0:
                    windows.append((w0, w1, (w1 - w0).total_seconds() / 60.0))
            local_d += timedelta(days=1)
        return windows

    assert cal.regular_open is not None and cal.regular_close is not None
    cur_d = start_u.astimezone(cal.tz).date()
    end_d = end_u.astimezone(cal.tz).date()
    while cur_d <= end_d:
        if is_trading_day(cal, cur_d):
            eff_close = cal.regular_close_for(cur_d) or cal.regular_close
            sess_open = datetime.combine(cur_d, cal.regular_open, tzinfo=cal.tz).astimezone(timezone.utc)
            sess_close = datetime.combine(cur_d, eff_close, tzinfo=cal.tz).astimezone(timezone.utc)
            w0 = max(sess_open, start_u)
            w1 = min(sess_close, end_u)
            if w1 > w0:
                mins = (w1 - w0).total_seconds() / 60.0
                if cal.calendar_id == "tse":
                    lunch_s = datetime.combine(cur_d, time(11, 30), tzinfo=cal.tz).astimezone(timezone.utc)
                    lunch_e = datetime.combine(cur_d, time(12, 30), tzinfo=cal.tz).astimezone(timezone.utc)
                    ov0 = max(w0, lunch_s)
                    ov1 = min(w1, lunch_e)
                    if ov1 > ov0:
                        mins = max(0.0, mins - (ov1 - ov0).total_seconds() / 60.0)
                if mins > 0:
                    windows.append((w0, w1, mins))
        cur_d += timedelta(days=1)
    return windows


def is_candle_period_closed(
    calendar_id: str,
    bar_start_utc: datetime,
    interval: str,
    *,
    now_utc: datetime | None = None,
) -> bool:
    """Return True only when the bar's trading period has finished relative to `now_utc`.

    Unclosed intraday bars (still inside `[bar_start, bar_end)`), today's unclosed daily bars
    while the regular session has not completed, and current partial weekly/monthly bars return
    False so they remain explicitly tagged `is_provisional=True, is_finalized=False`.
    """
    cal = get_trading_calendar(calendar_id)
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    start_u = bar_start_utc.astimezone(timezone.utc) if bar_start_utc.tzinfo else bar_start_utc.replace(tzinfo=timezone.utc)
    bar_local = start_u.astimezone(cal.tz)
    now_local = now.astimezone(cal.tz)

    if interval in _INTRADAY_SECONDS:
        step = timedelta(seconds=_INTRADAY_SECONDS[interval])
        bar_end_utc = start_u + step
        eff_close = cal.regular_close_for(bar_local.date())
        if eff_close is not None:
            session_close_local = datetime.combine(bar_local.date(), eff_close, tzinfo=cal.tz)
            session_close_utc = session_close_local.astimezone(timezone.utc)
            if start_u < session_close_utc < bar_end_utc:
                bar_end_utc = session_close_utc
        return now >= bar_end_utc

    bar_date = bar_local.date()
    now_date = now_local.date()
    default_close = cal.regular_close or (time(17, 0) if cal.calendar_id == "cme_futures" else time(23, 59, 59))

    if interval == "1d":
        if bar_date < now_date:
            return True
        if bar_date > now_date:
            return False
        close_time = cal.regular_close_for(bar_date) or default_close
        if cal.is_24x5:
            return now_local >= datetime.combine(bar_date, close_time, tzinfo=cal.tz)
        return now_local > datetime.combine(bar_date, close_time, tzinfo=cal.tz)

    if interval == "1wk":
        monday = bar_date - timedelta(days=bar_date.weekday())
        last_day = monday + timedelta(days=4)
        for offset in range(4, -1, -1):
            cand = monday + timedelta(days=offset)
            if cand.weekday() in cal.weekdays and cand not in cal.holidays:
                last_day = cand
                break
        if now_date > last_day:
            return True
        if now_date < last_day:
            return False
        close_time = cal.regular_close_for(last_day) or default_close
        return now_local > datetime.combine(last_day, close_time, tzinfo=cal.tz)

    if interval == "1mo":
        next_month = date(bar_date.year + 1, 1, 1) if bar_date.month == 12 else date(bar_date.year, bar_date.month + 1, 1)
        month_end = next_month - timedelta(days=1)
        last_day = month_end
        while last_day >= bar_date:
            if last_day.weekday() in cal.weekdays and last_day not in cal.holidays:
                break
            last_day -= timedelta(days=1)
        if now_date > last_day:
            return True
        if now_date < last_day:
            return False
        close_time = cal.regular_close_for(last_day) or default_close
        return now_local > datetime.combine(last_day, close_time, tzinfo=cal.tz)

    return start_u <= now
