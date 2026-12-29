"""Exchange trading-session status from Yahoo Finance chart metadata.

yfinance exposes `currentTradingPeriod` (pre/regular/post session windows,
as epoch timestamps) via `Ticker.get_history_metadata()`. We use index
reference symbols to read each exchange's session clock - no API key, no
extra endpoints. Note: this reflects scheduled sessions; exchange holidays
are handled implicitly (outside all windows -> CLOSED).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import yfinance as yf

# Reference instruments whose trading windows define each exchange's clock.
MARKET_REFS: tuple[tuple[str, str], ...] = (
    ("NYSE", "^GSPC"),
    ("TSX", "^GSPTSE"),
)

CACHE_TTL = 60.0  # seconds between session-status checks when markets are active
CLOSED_TTL = 300.0  # slower re-checks while all markets are closed

_cache: tuple[float, list["MarketStatus"]] | None = None
# exchange -> (timezone name, session-open hour, session-open minute), learned
# from the most recent session windows Yahoo reports for each exchange.
_session_info: dict[str, tuple[str, int, int]] = {}


@dataclass(frozen=True)
class MarketStatus:
    exchange: str
    state: str  # PRE / OPEN / AFTER / CLOSED / UNKNOWN


def _to_epoch(value: object) -> float | None:
    if value is None:
        return None
    ts = getattr(value, "timestamp", None)
    if callable(ts):
        try:
            return float(ts())
        except Exception:
            return None
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _status_for(exchange: str, ref_symbol: str) -> MarketStatus:
    meta = yf.Ticker(ref_symbol).get_history_metadata()
    periods = meta.get("currentTradingPeriod") or {}
    if not periods:
        return MarketStatus(exchange, "UNKNOWN")

    # Learn the exchange's timezone and session-open wall-clock time so we
    # can schedule an accurate "next open" check even while markets are
    # closed (Yahoo only reports the *previous/current* session windows).
    tz_name = meta.get("exchangeTimezoneName")
    if tz_name:
        anchor = periods.get("pre") or periods.get("regular") or {}
        start = _to_epoch(anchor.get("start"))
        if start is not None:
            try:
                local = datetime.fromtimestamp(start, ZoneInfo(tz_name))
                _session_info[exchange] = (tz_name, local.hour, local.minute)
            except Exception:
                pass

    now = time.time()

    def inside(phase: str) -> bool:
        window = periods.get(phase) or {}
        start = _to_epoch(window.get("start"))
        end = _to_epoch(window.get("end"))
        return (
            start is not None
            and end is not None
            and start <= now < end
        )

    if inside("regular"):
        state = "OPEN"
    elif inside("pre"):
        state = "PRE"
    elif inside("post"):
        state = "AFTER"
    else:
        state = "CLOSED"
    return MarketStatus(exchange, state)


def fetch_market_statuses(force: bool = False, ttl: float = CACHE_TTL) -> list[MarketStatus]:
    """Return session status for each tracked exchange (cached for `ttl` seconds)."""
    global _cache
    now = time.time()
    if not force and _cache is not None and now - _cache[0] < ttl:
        return _cache[1]

    statuses: list[MarketStatus] = []
    for exchange, ref in MARKET_REFS:
        try:
            statuses.append(_status_for(exchange, ref))
        except Exception:
            statuses.append(MarketStatus(exchange, "UNKNOWN"))

    _cache = (now, statuses)
    return statuses


def _next_weekday_open(tz_name: str, hour: int, minute: int) -> float | None:
    """Next weekday occurrence of a wall-clock time in the given timezone."""
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        return None
    now = datetime.now(tz)
    candidate = now.replace(hour=hour, minute=minute, second=5, microsecond=0)
    if candidate <= now:
        candidate += timedelta(days=1)
    while candidate.weekday() >= 5:  # skip Sat/Sun
        candidate += timedelta(days=1)
    return candidate.timestamp()


def next_session_start() -> float | None:
    """Earliest upcoming session open across tracked exchanges (epoch seconds).

    Computed from each exchange's timezone + session-open wall-clock time
    learned from Yahoo's session metadata. Holidays are not known ahead of
    time; a check scheduled on a holiday simply finds markets still closed
    and reschedules for the next weekday.
    """
    starts = []
    for tz_name, hour, minute in _session_info.values():
        ts = _next_weekday_open(tz_name, hour, minute)
        if ts is not None:
            starts.append(ts)
    return min(starts) if starts else None