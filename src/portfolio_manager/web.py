"""A small, dependency-free web GUI for the portfolio manager.

The terminal app and this web app deliberately share the same database,
position math and price-provider protocol.  The web layer is intentionally
just an HTTP adapter: all portfolio rules live here or in ``db``/``portfolio``
so the two interfaces cannot drift apart.

Run with::

    python -m portfolio_manager.web --port 8000

The server binds to localhost by default.  Quote refreshes happen in a
background thread so a slow market-data provider never blocks the UI.
"""

from __future__ import annotations

import argparse
import json
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from portfolio_manager import db, portfolio
from portfolio_manager.config import (
    DEFAULT_TOP_HOLDINGS,
    INFO_TTL,
    TOP_HOLDINGS_KEY,
    TOP_HOLDINGS_MAX,
    TOP_HOLDINGS_MIN,
)
from portfolio_manager.providers import Quote, YFinanceProvider

STATIC_DIR = Path(__file__).resolve().parent / "web"
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
}


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _finite(value: Any, label: str) -> float:
    """Convert a JSON/form value to a finite float with a useful error."""
    try:
        number = float(str(value).strip().replace(",", ""))
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a number") from None
    if not math.isfinite(number):
        raise ValueError(f"{label} must be a finite number")
    return number


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _json_safe(value: Any) -> Any:
    """Convert non-finite provider numbers to JSON null values.

    Yahoo occasionally returns NaN for an unavailable field.  It should mean
    "not available" in the GUI, not make the whole portfolio response fail.
    """
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def _clean_quote(quote: Quote) -> Quote:
    """Normalize unavailable numeric fields before they enter the read model."""
    for field in (
        "price", "previous_close", "day_high", "day_low", "volume", "market_cap"
    ):
        value = getattr(quote, field)
        if value is not None:
            try:
                number = float(value)
                setattr(quote, field, number if math.isfinite(number) else None)
            except (TypeError, ValueError):
                setattr(quote, field, None)
    return quote


class PortfolioService:
    """Database-backed application service used by the HTTP handlers."""

    def __init__(self, provider: Any = None, *, auto_refresh: bool = False) -> None:
        db.init_db()
        self.provider = provider or YFinanceProvider()
        self.auto_refresh = auto_refresh
        self.quotes: dict[str, Quote] = {}
        self.quote_errors: dict[str, str] = {}
        self._notifications: list[dict[str, str]] = []
        self._lock = threading.RLock()
        self._refreshing = False
        self._last_refresh: float | None = None
        self._stop = threading.Event()
        self._refresh_thread: threading.Thread | None = None
        self._poll_thread: threading.Thread | None = None
        self._pending: set[str] = set()

    # -- read model -----------------------------------------------------

    def _top_n(self, session: Any) -> int:
        try:
            value = int(db.get_setting(session, TOP_HOLDINGS_KEY, str(DEFAULT_TOP_HOLDINGS)))
        except (TypeError, ValueError):
            value = DEFAULT_TOP_HOLDINGS
        return max(TOP_HOLDINGS_MIN, min(TOP_HOLDINGS_MAX, value))

    def snapshot(self) -> dict[str, Any]:
        """Return a JSON-safe, complete view of the portfolio.

        Zero-quantity stocks remain in the response: they are the watchlist
        entries that can be bought from the web UI, just as in the TUI.
        """
        with self._lock:
            quotes = dict(self.quotes)
            errors = dict(self.quote_errors)
            last_refresh = self._last_refresh

        with db.session_scope() as session:
            stocks = db.all_stocks(session)
            transactions = db.list_transactions(session)
            cash_rows = db.all_cash(session)
            alert_rows = db.list_price_alerts(session)
            tx_frame = portfolio.transactions_frame(session)
            positions = portfolio.positions_frame(tx_frame)
            top_n = self._top_n(session)

        holdings: list[dict[str, Any]] = []
        totals: dict[str, dict[str, float | int | str]] = {}
        for stock in stocks:
            symbol = stock.symbol
            if symbol in positions.index:
                row = positions.loc[symbol]
                quantity = float(row["quantity"])
                avg_cost = float(row["avg_cost"])
            else:
                quantity = 0.0
                avg_cost = 0.0
            quote = quotes.get(symbol)
            price = quote.price if quote is not None else None
            previous_close = quote.previous_close if quote is not None else None
            currency = (
                (quote.currency if quote is not None and quote.currency else "")
                or stock.currency
                or (str(row["currency"]) if symbol in positions.index and row["currency"] else "")
            )
            value = quantity * price if price is not None else None
            day_change = (
                (price - previous_close) * quantity
                if price is not None and previous_close is not None
                else None
            )
            cost_basis = avg_cost * quantity
            unrealized = value - cost_basis if value is not None else None
            change_pct = None
            if price is not None and previous_close:
                change_pct = (price - previous_close) / previous_close * 100
            alert = next((a for a in alert_rows if a.symbol == symbol), None)
            holdings.append(
                {
                    "symbol": symbol,
                    "name": (quote.name if quote is not None and quote.name else stock.name) or symbol,
                    "region": (quote.region if quote is not None and quote.region else stock.region),
                    "exchange": (quote.exchange if quote is not None and quote.exchange else stock.exchange),
                    "currency": currency,
                    "quantity": quantity,
                    "avg_cost": avg_cost,
                    "cost_basis": cost_basis,
                    "price": price,
                    "previous_close": previous_close,
                    "change": (price - previous_close) if price is not None and previous_close is not None else None,
                    "change_pct": change_pct,
                    "value": value,
                    "day_change": day_change,
                    "unrealized": unrealized,
                    "day_high": quote.day_high if quote is not None else None,
                    "day_low": quote.day_low if quote is not None else None,
                    "volume": quote.volume if quote is not None else None,
                    "market_cap": quote.market_cap if quote is not None else None,
                    "fetched_at": quote.fetched_at if quote is not None else None,
                    "quote_error": errors.get(symbol),
                    "has_position": abs(quantity) > portfolio.EPSILON,
                    "alert": {
                        "kind": alert.kind,
                        "direction": alert.direction,
                        "price": alert.price,
                    } if alert is not None else None,
                }
            )
            if abs(quantity) > portfolio.EPSILON and value is not None:
                currency_key = currency or "?"
                total = totals.setdefault(
                    currency_key,
                    {"value": 0.0, "holdings_value": 0.0, "day": 0.0, "cash": 0.0},
                )
                total["value"] = float(total["value"]) + value
                total["holdings_value"] = float(total["holdings_value"]) + value
                total["day"] = float(total["day"]) + (day_change or 0.0)

        # Cash is deliberately not included in day change, matching the TUI.
        for cash in cash_rows:
            total = totals.setdefault(
                cash.currency,
                {"value": 0.0, "holdings_value": 0.0, "day": 0.0, "cash": 0.0},
            )
            total["value"] = float(total["value"]) + float(cash.amount)
            total["cash"] = float(total["cash"]) + float(cash.amount)
        for total in totals.values():
            total["base"] = float(total["value"]) - float(total["day"])
            base = float(total["base"])
            total["day_pct"] = float(total["day"]) / base * 100 if base else None

        transaction_dicts = [
            {
                "id": t.id,
                "symbol": t.stock_id,
                "name": next((s.name for s in stocks if s.symbol == t.stock_id), t.stock_id),
                "side": t.side,
                "quantity": t.quantity,
                "price": t.price,
                "fee": t.fee,
                "total": t.total,
                "currency": t.currency,
                "note": t.note,
                "executed_at": _iso(t.executed_at),
            }
            for t in transactions
        ]
        alert_dicts = [
            {
                "symbol": a.symbol,
                "name": next((s.name for s in stocks if s.symbol == a.symbol), a.symbol),
                "kind": a.kind,
                "direction": a.direction,
                "price": a.price,
                "created_at": a.created_at,
            }
            for a in alert_rows
        ]
        return {
            "holdings": holdings,
            "transactions": transaction_dicts,
            "cash": {row.currency: float(row.amount) for row in cash_rows},
            "totals": totals,
            "alerts": alert_dicts,
            "settings": {"top_holdings": top_n},
            "provider": getattr(self.provider, "name", "market data"),
            "last_refresh": last_refresh,
            "generated_at": time.time(),
            "quote_count": len(quotes),
            "tracked_count": len(stocks),
        }

    def detail(self, symbol: str) -> dict[str, Any]:
        symbol = _text(symbol).strip().upper()
        data = self.snapshot()
        holding = next((h for h in data["holdings"] if h["symbol"] == symbol), None)
        if holding is None:
            raise LookupError(f"unknown symbol: {symbol}")
        data["holding"] = holding
        data["transactions"] = [t for t in data["transactions"] if t["symbol"] == symbol]
        data["alert"] = next((a for a in data["alerts"] if a["symbol"] == symbol), None)
        return data

    def drain_notifications(self) -> list[dict[str, str]]:
        with self._lock:
            result = self._notifications
            self._notifications = []
            return result

    # -- quotes ---------------------------------------------------------

    def tracked_symbols(self) -> list[str]:
        with db.session_scope() as session:
            return [stock.symbol for stock in db.all_stocks(session)]

    def refresh_quotes(self, symbols: list[str] | None = None, *, background: bool = True) -> None:
        if symbols is None:
            symbols = self.tracked_symbols()
        elif isinstance(symbols, str):
            symbols = [symbols]
        else:
            try:
                symbols = list(symbols)
            except TypeError:
                raise ValueError("symbols must be a list of ticker symbols") from None
        symbols = sorted({_text(s).strip().upper() for s in symbols if _text(s).strip()})
        if not symbols:
            return
        with self._lock:
            self._pending.update(symbols)
            if self._refreshing:
                return
            self._refreshing = True
            batch = sorted(self._pending)
            self._pending.clear()
        if background:
            thread = threading.Thread(
                target=self._refresh_quotes_sync,
                args=(batch,),
                name="portfolio-quote-refresh",
                daemon=True,
            )
            self._refresh_thread = thread
            thread.start()
        else:
            self._refresh_quotes_sync(batch)

    def _refresh_quotes_sync(self, symbols: list[str]) -> None:
        fetched: dict[str, Quote] = {}
        errors: dict[str, str] = {}
        try:
            # Yahoo's provider is stateless per Ticker instance.  A small
            # worker pool keeps the first web paint useful when a portfolio
            # contains many symbols, without making HTTP requests block.
            workers = min(4, len(symbols))
            with ThreadPoolExecutor(max_workers=workers) as executor:
                futures = {executor.submit(self.provider.get_quote, symbol): symbol for symbol in symbols}
                for future in as_completed(futures):
                    symbol = futures[future]
                    try:
                        fetched[symbol] = _clean_quote(future.result())
                    except Exception as exc:  # a provider failure must not kill polling
                        errors[symbol] = f"{type(exc).__name__}: {exc}"
            now = time.time()
            with self._lock:
                self.quotes.update(fetched)
                self.quote_errors.update(errors)
                for symbol in fetched:
                    self.quote_errors.pop(symbol, None)
                self._last_refresh = now
            self._cache_quote_info(fetched)
            self._check_alerts(fetched)
        finally:
            with self._lock:
                self._refreshing = False
                pending = sorted(self._pending)
                self._pending.clear()
            # Match the terminal app's queueing behavior: a symbol requested
            # during an in-flight batch is fetched next, never dropped.
            if pending:
                self.refresh_quotes(pending, background=True)

    def _cache_quote_info(self, quotes: dict[str, Quote]) -> None:
        if not quotes:
            return
        now = time.time()
        with db.session_scope() as session:
            for symbol, quote in quotes.items():
                stock = db.get_stock(session, symbol)
                fresh = (
                    stock is not None
                    and stock.info_refreshed_at is not None
                    and now - stock.info_refreshed_at < INFO_TTL
                )
                if not fresh:
                    db.update_stock_info(
                        session,
                        symbol,
                        name=quote.name,
                        region=quote.region,
                        exchange=quote.exchange,
                        currency=quote.currency,
                        refreshed=True,
                    )

    def _check_alerts(self, quotes: dict[str, Quote]) -> None:
        if not quotes:
            return
        with db.session_scope() as session:
            alerts = {
                a.symbol: a
                for a in db.list_price_alerts(session)
                if a.symbol in quotes
            }
            for symbol, alert in alerts.items():
                quote = quotes[symbol]
                hit = False
                message = ""
                if alert.kind == "percent":
                    pct = quote.change_pct
                    if pct is not None:
                        hit = pct >= alert.price if alert.direction == "up" else pct <= -alert.price
                        message = (
                            f"{symbol} day {pct:+.2f}% reached your alert "
                            f"({alert.direction} {alert.price:g}%)"
                        )
                elif quote.price is not None:
                    hit = (
                        quote.price >= alert.price
                        if alert.direction == "above"
                        else quote.price <= alert.price
                    )
                    message = (
                        f"{symbol} at {quote.price:,.2f} reached your alert "
                        f"({alert.direction} {alert.price:,.2f})"
                    )
                if hit:
                    db.delete_price_alert(session, symbol)
                    with self._lock:
                        self._notifications.append({"title": "Price alert", "message": message})

    def start(self) -> None:
        """Start initial quote loading and optional periodic refreshes."""
        if self.auto_refresh:
            self.refresh_quotes(background=True)
            self._poll_thread = threading.Thread(
                target=self._poll_loop, name="portfolio-quote-poller", daemon=True
            )
            self._poll_thread.start()

    def _poll_loop(self) -> None:
        while not self._stop.wait(30):
            self.refresh_quotes(background=True)

    def close(self) -> None:
        self._stop.set()

    # -- mutations ------------------------------------------------------

    def search(self, query: str) -> list[dict[str, str]]:
        if not _text(query).strip():
            return []
        results = self.provider.search(_text(query).strip())
        return [
            {"symbol": r.symbol, "name": r.name, "exchange": r.exchange}
            for r in results
        ]

    def add_stock(self, symbol: str) -> str:
        symbol = _text(symbol).strip().upper()
        if not symbol or len(symbol) > 16 or any(c.isspace() for c in symbol):
            raise ValueError("enter a valid ticker symbol")
        with db.session_scope() as session:
            db.ensure_stock(session, symbol)
        self.refresh_quotes([symbol], background=True)
        return symbol

    def add_trade(
        self,
        symbol: str,
        side: str,
        quantity: Any,
        price: Any,
        *,
        fee: Any = 0,
        currency: str | None = None,
        note: str = "",
        executed_at: str | datetime | None = None,
    ) -> str:
        symbol = _text(symbol).strip().upper()
        side = _text(side).strip().lower()
        if side not in ("buy", "sell"):
            raise ValueError("trade side must be buy or sell")
        if not symbol or len(symbol) > 16 or any(c.isspace() for c in symbol):
            raise ValueError("enter a valid ticker symbol")
        quantity = _finite(quantity, "quantity")
        price = _finite(price, "price")
        fee = _finite(fee or 0, "fee")
        if quantity <= 0:
            raise ValueError("quantity must be greater than zero")
        if price < 0:
            raise ValueError("price cannot be negative")
        if fee < 0:
            raise ValueError("fee cannot be negative")
        if side == "sell":
            with db.session_scope() as session:
                tx = portfolio.transactions_frame(session)
                positions = portfolio.positions_frame(tx)
                held = portfolio.position_quantity(positions, symbol)
            if quantity > held + portfolio.EPSILON:
                raise ValueError(
                    f"not enough securities: holding {held:g}, tried to sell {quantity:g}"
                )
        if executed_at is None:
            when = datetime.now()
        elif isinstance(executed_at, datetime):
            when = executed_at
        else:
            try:
                when = datetime.fromisoformat(str(executed_at).strip().replace("Z", "+00:00"))
                if when.tzinfo is not None:
                    when = when.replace(tzinfo=None)
            except ValueError:
                raise ValueError("date/time must be YYYY-MM-DD HH:MM") from None
        if currency is None:
            quote = self.quotes.get(symbol)
            currency = (quote.currency if quote is not None else "") or ""
            if not currency:
                with db.session_scope() as session:
                    stock = db.get_stock(session, symbol)
                    currency = stock.currency if stock is not None else ""
        currency = _text(currency or "").strip().upper()
        if currency and (not currency.isalpha() or len(currency) > 8):
            raise ValueError("currency must be 1-8 letters (e.g. USD)")
        with db.session_scope() as session:
            txn = db.add_transaction(
                session,
                symbol,
                side,
                quantity,
                price,
                fee=fee,
                currency=currency,
                note=_text(note),
                executed_at=when,
            )
            if txn.currency:
                db.adjust_cash(
                    session,
                    txn.currency,
                    -txn.total if side == "buy" else txn.total,
                )
        self.refresh_quotes([symbol], background=True)
        return f"{side.title()} {quantity:g} {symbol} recorded"

    def add_cash(self, currency: str, amount: Any) -> str:
        currency = _text(currency).strip().upper()
        if not currency or not currency.isalpha() or len(currency) > 8:
            raise ValueError("currency must be 1-8 letters (e.g. USD)")
        amount = _finite(amount, "amount")
        if amount == 0:
            raise ValueError("amount cannot be zero")
        with db.session_scope() as session:
            current = db.get_cash(session, currency)
            if current + amount < -portfolio.EPSILON:
                raise ValueError(
                    f"not enough cash: balance {current:,.2f} {currency}, "
                    f"tried to withdraw {abs(amount):,.2f}"
                )
            db.adjust_cash(session, currency, amount)
        return f"Cash {currency} updated"

    def set_alert(
        self, symbol: str, kind: str, direction: str, target: Any
    ) -> str:
        symbol = _text(symbol).strip().upper()
        if not symbol or len(symbol) > 16 or any(c.isspace() for c in symbol):
            raise ValueError("enter a valid ticker symbol")
        kind = _text(kind or "price").strip().lower()
        direction = _text(direction or "").strip().lower()
        if kind not in ("price", "percent"):
            raise ValueError("alert type must be price or percent")
        legal = ("above", "below") if kind == "price" else ("up", "down")
        if direction not in legal:
            raise ValueError(f"direction must be one of {' or '.join(legal)}")
        target = _finite(target, "target")
        if target <= 0:
            raise ValueError("target must be greater than zero")
        with db.session_scope() as session:
            db.set_price_alert(session, symbol, direction, target, kind=kind)
        return f"Alert armed for {symbol}"

    def clear_alert(self, symbol: str) -> None:
        with db.session_scope() as session:
            db.delete_price_alert(session, _text(symbol).strip().upper())

    def remove_stock(self, symbol: str) -> str:
        symbol = _text(symbol).strip().upper()
        with db.session_scope() as session:
            tx = portfolio.transactions_frame(session)
            positions = portfolio.positions_frame(tx)
            held = portfolio.position_quantity(positions, symbol)
            if abs(held) > portfolio.EPSILON:
                raise ValueError(f"cannot remove {symbol}: position is not flat")
            if db.list_transactions(session, symbol):
                raise ValueError(f"cannot remove {symbol}: transaction history is kept")
            db.delete_stock(session, symbol)
        with self._lock:
            self.quotes.pop(symbol, None)
        return f"{symbol} removed"

    def set_top_n(self, value: Any) -> int:
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise ValueError("top holdings must be a whole number") from None
        number = max(TOP_HOLDINGS_MIN, min(TOP_HOLDINGS_MAX, number))
        with db.session_scope() as session:
            db.set_setting(session, TOP_HOLDINGS_KEY, str(number))
        return number


# -- HTTP adapter ------------------------------------------------------


class PortfolioHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], service: PortfolioService) -> None:
        self.service = service
        super().__init__(address, PortfolioRequestHandler)


class PortfolioRequestHandler(BaseHTTPRequestHandler):
    server_version = "NorthstarPortfolio/1.0"

    @property
    def service(self) -> PortfolioService:
        return self.server.service  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args: Any) -> None:
        # Keep the terminal quiet; the web UI is the primary interface now.
        return

    def do_GET(self) -> None:  # noqa: N802 - stdlib handler API
        parsed = urlsplit(self.path)
        path = parsed.path
        if not path.startswith("/api/"):
            self._serve_static(path)
            return
        try:
            if path == "/api/health":
                self._json({"ok": True, "service": "portfolio-manager"})
            elif path == "/api/portfolio":
                self._json(self.service.snapshot())
            elif path == "/api/notifications":
                self._json({"notifications": self.service.drain_notifications()})
            elif path == "/api/search":
                query = parse_qs(parsed.query).get("q", [""])[0]
                self._json({"results": self.service.search(query)})
            elif path.startswith("/api/stocks/"):
                symbol = unquote(path.removeprefix("/api/stocks/"))
                self._json(self.service.detail(symbol))
            else:
                self._json({"error": "not found"}, 404)
        except LookupError as exc:
            self._json({"error": str(exc)}, 404)
        except Exception as exc:
            self._json({"error": str(exc)}, 500)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlsplit(self.path)
        path = parsed.path
        try:
            body = self._body()
            if path == "/api/trades":
                message = self.service.add_trade(
                    body.get("symbol", ""),
                    body.get("side", ""),
                    body.get("quantity"),
                    body.get("price"),
                    fee=body.get("fee", 0),
                    currency=body.get("currency"),
                    note=body.get("note", ""),
                    executed_at=body.get("executed_at"),
                )
                self._json({"ok": True, "message": message})
            elif path == "/api/cash":
                message = self.service.add_cash(
                    body.get("currency", ""), body.get("amount")
                )
                self._json({"ok": True, "message": message})
            elif path == "/api/alerts":
                message = self.service.set_alert(
                    body.get("symbol", ""),
                    body.get("kind", "price"),
                    body.get("direction", ""),
                    body.get("target"),
                )
                self._json({"ok": True, "message": message})
            elif path == "/api/stocks":
                symbol = self.service.add_stock(body.get("symbol", ""))
                self._json({"ok": True, "symbol": symbol})
            elif path == "/api/refresh":
                symbols = body.get("symbols")
                self.service.refresh_quotes(symbols, background=True)
                self._json({"ok": True, "refreshing": True})
            elif path == "/api/settings":
                number = self.service.set_top_n(body.get("top_holdings"))
                self._json({"ok": True, "top_holdings": number})
            else:
                self._json({"error": "not found"}, 404)
        except ValueError as exc:
            self._json({"error": str(exc)}, 400)
        except Exception as exc:
            self._json({"error": str(exc)}, 500)

    def do_PATCH(self) -> None:  # noqa: N802
        if urlsplit(self.path).path != "/api/settings":
            self._json({"error": "not found"}, 404)
            return
        try:
            body = self._body()
            number = self.service.set_top_n(body.get("top_holdings"))
            self._json({"ok": True, "top_holdings": number})
        except ValueError as exc:
            self._json({"error": str(exc)}, 400)
        except Exception as exc:
            self._json({"error": str(exc)}, 500)

    def do_DELETE(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        try:
            if path.startswith("/api/alerts/"):
                symbol = unquote(path.removeprefix("/api/alerts/"))
                self.service.clear_alert(symbol)
                self._json({"ok": True})
            elif path.startswith("/api/stocks/"):
                symbol = unquote(path.removeprefix("/api/stocks/"))
                message = self.service.remove_stock(symbol)
                self._json({"ok": True, "message": message})
            else:
                self._json({"error": "not found"}, 404)
        except ValueError as exc:
            self._json({"error": str(exc)}, 400)
        except Exception as exc:
            self._json({"error": str(exc)}, 500)

    def _body(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length > 1024 * 1024:
            raise ValueError("request body is too large")
        if length == 0:
            return {}
        try:
            value = json.loads(self.rfile.read(length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise ValueError("invalid JSON body") from None
        if not isinstance(value, dict):
            raise ValueError("JSON body must be an object")
        return value

    def _json(self, value: Any, status: int = 200) -> None:
        payload = json.dumps(_json_safe(value), allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def _serve_static(self, path: str) -> None:
        item = STATIC_FILES.get(path)
        if item is None:
            self._json({"error": "not found"}, 404)
            return
        filename, content_type = item
        try:
            payload = (STATIC_DIR / filename).read_bytes()
        except OSError:
            self._json({"error": "static asset missing"}, 500)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(payload)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Portfolio Manager web GUI")
    parser.add_argument("--host", default="127.0.0.1", help="interface to bind (default: localhost)")
    parser.add_argument("--port", type=int, default=8000, help="port to bind (default: 8000)")
    parser.add_argument(
        "--no-refresh", action="store_true", help="do not fetch quotes automatically"
    )
    args = parser.parse_args(argv)
    service = PortfolioService(auto_refresh=not args.no_refresh)
    service.start()
    server = PortfolioHTTPServer((args.host, args.port), service)
    print(f"Portfolio Manager is running at http://{args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        service.close()


if __name__ == "__main__":
    main()
