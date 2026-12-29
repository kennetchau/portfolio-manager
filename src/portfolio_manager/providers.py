"""Price providers.

yfinance is the default (no API key, no daily cap).
Alpha Vantage may be added later as an optional provider.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Protocol

import yfinance as yf

from portfolio_manager.regions import guess_region


@dataclass(slots=True)
class Quote:
    symbol: str
    name: str = ""
    price: float | None = None
    previous_close: float | None = None
    currency: str = ""
    region: str = ""
    exchange: str = ""
    day_high: float | None = None
    day_low: float | None = None
    volume: int | None = None
    market_cap: int | None = None
    provider: str = ""
    fetched_at: float = field(default_factory=time.time)

    @property
    def change(self) -> float | None:
        if self.price is None or self.previous_close is None:
            return None
        return self.price - self.previous_close

    @property
    def change_pct(self) -> float | None:
        change = self.change
        if change is None or not self.previous_close:
            return None
        return change / self.previous_close * 100

    def is_stale(self, ttl: float) -> bool:
        return (time.time() - self.fetched_at) > ttl


class SearchResult:
    """Lightweight symbol-search hit (symbol + display name)."""

    def __init__(self, symbol: str, name: str = "", exchange: str = ""):
        self.symbol = symbol
        self.name = name
        self.exchange = exchange

    def __str__(self) -> str:
        if self.name:
            return f"{self.symbol} - {self.name} ({self.exchange})"
        return f"{self.symbol} ({self.exchange})"


class PriceProvider(Protocol):
    name: str

    def get_quote(self, symbol: str) -> Quote: ...

    def search(self, query: str) -> list[SearchResult]: ...


class YFinanceProvider:
    """Default provider backed by Yahoo Finance via yfinance."""

    name = "yfinance"

    def get_quote(self, symbol: str) -> Quote:
        info = yf.Ticker(symbol).info
        price = info.get("regularMarketPrice")
        if price is None and info.get("regularMarketPreviousClose"):
            # Market data endpoint can lag; fall back to previous close.
            price = info["regularMarketPreviousClose"]
        name = info.get("shortName") or info.get("longName") or symbol.upper()
        exchange = info.get("exchange") or info.get("fullExchangeName") or ""
        return Quote(
            symbol=symbol.upper(),
            name=name,
            price=price,
            previous_close=info.get("previousClose") or info.get(
                "regularMarketPreviousClose"
            ),
            currency=info.get("currency") or "",
            # structured country first, then name keywords (exposure funds),
            # then the exchange's listing country as a default.
            region=guess_region(name=name, exchange=exchange,
                                country=info.get("country") or ""),
            exchange=exchange,
            day_high=info.get("dayHigh"),
            day_low=info.get("dayLow"),
            volume=info.get("volume") or info.get("regularMarketVolume"),
            market_cap=info.get("marketCap"),
            provider=self.name,
        )

    def search(self, query: str) -> list[SearchResult]:
        try:
            results = yf.Search(query, max_results=10).quotes
        except Exception:
            return []
        hits = []
        for r in results:
            symbol = r.get("symbol")
            if not symbol:
                continue
            hits.append(
                SearchResult(
                    symbol=symbol,
                    name=r.get("shortname") or r.get("longname") or "",
                    exchange=r.get("exchDisp") or r.get("exchange") or "",
                )
            )
        return hits