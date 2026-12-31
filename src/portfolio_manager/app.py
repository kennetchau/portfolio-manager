"""Stock portfolio TUI - the App class.

Owns application state (quotes, sort/filter mode, market statuses) and
background workers (quote polling, stock-info cache top-ups, market session
status). Screens live in portfolio_manager.screens; styling in app.tcss;
persistence in portfolio_manager.db (SQLAlchemy/SQLite); position math in
portfolio_manager.portfolio (pandas).

Keys (home screen):
  up/down navigate | enter detail | b/x buy/sell | a add (search)
  d remove | r refresh | o sort | f filter | q quit
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import TYPE_CHECKING

import pandas as pd
from textual import work
from textual.app import App
from textual.binding import Binding

from portfolio_manager import db, markets, portfolio, regions
from portfolio_manager.config import INFO_TTL, POLL_INTERVAL
from portfolio_manager.formatting import fmt_price, fmt_qty, signed
from portfolio_manager.providers import Quote, YFinanceProvider

if TYPE_CHECKING:
    from portfolio_manager import screens

__all__ = ["PortfolioApp", "main"]


class PortfolioApp(App):
    TITLE = "Portfolio Manager"
    CSS_PATH = "app.tcss"

    BINDINGS = [Binding("q", "quit", "Quit", show=False)]

    def __init__(self) -> None:
        super().__init__()
        db.init_db()
        self.provider = YFinanceProvider()
        self.quotes: dict[str, Quote] = {}
        self.home_screen: screens.HomeScreen | None = None
        self.sort_mode: str = "default"
        self.market_statuses: list[markets.MarketStatus] = []
        self.errors: dict[str, str] = {}
        self.last_error: tuple[str, str] | None = None
        self.filter_text: str = ""
        self.filter_by_name: bool = False
        self.hide_zero_holdings: bool = False
        self._fetching = False
        self._pending: set[str] = set()
        self._last_poll_at = time.time()

    def on_mount(self) -> None:
        from portfolio_manager import screens

        self.backfill_regions()
        self.home_screen = screens.HomeScreen()
        self.push_screen(self.home_screen)
        self.set_interval(POLL_INTERVAL, self.auto_refresh)
        self.update_market_bar()

    def backfill_regions(self) -> None:
        """Repair cached regions offline (no network).

        - blank region -> derive from name/exchange
        - stored region that is just the exchange listing default (an old
          fallback, e.g. VGK/EPP cached as "United States") -> override
          when the name clearly implies an exposure ("FTSEEuropean" ->
          Europe, "Pacific Ex-Japan" -> Pacific)
        - a structured country value (e.g. HKD -> France) is never touched
        """
        with db.session_scope() as session:
            for stock in db.all_stocks(session):
                if not stock.region:
                    derived = regions.guess_region(stock.name, stock.exchange)
                    if derived:
                        stock.region = derived
                    continue
                named = regions.name_region(stock.name)
                if (
                    named
                    and stock.region != named
                    and stock.region == regions.exchange_region(stock.exchange)
                ):
                    stock.region = named

    # -- positions ------------------------------------------------------

    def positions(self) -> pd.DataFrame:
        with db.session_scope() as session:
            tx = portfolio.transactions_frame(session)
        return portfolio.positions_frame(tx)

    def held_symbols(self) -> list[str]:
        return portfolio.held_symbols(self.positions())

    def tracked_symbols(self) -> list[str]:
        """All symbols in the stocks cache table (first-seen order).

        The home screen lists these (even with zero quantity, like the
        reference watchlist) so a searched stock can be selected and bought.
        """
        return self.portfolio_order()

    def valuation(self) -> pd.DataFrame:
        """Per-symbol positions joined with live quotes (qty 0 rows included
        for watched-but-unheld symbols)."""
        pos = self.positions()
        missing = [s for s in self.tracked_symbols() if s not in pos.index]
        if missing:
            extra = pd.DataFrame(
                {"quantity": 0.0, "avg_cost": 0.0, "total_cost": 0.0, "currency": ""},
                index=missing,
            )
            pos = pd.concat([pos, extra]) if not pos.empty else extra
        if pos.empty:
            return pd.DataFrame()
        return portfolio.valuation_rows(pos, self.quotes)

    def currency_totals(self) -> dict[str, dict[str, float]]:
        return portfolio.currency_totals(self.valuation())

    def stock_names(self) -> dict[str, str]:
        with db.session_scope() as session:
            return {s.symbol: s.name for s in db.all_stocks(session)}

    def stock_regions(self) -> dict[str, str]:
        with db.session_scope() as session:
            return {s.symbol: s.region for s in db.all_stocks(session)}

    def portfolio_order(self) -> list[str]:
        """Symbols in stocks-table (first-seen) order."""
        with db.session_scope() as session:
            return [s.symbol for s in db.all_stocks(session)]

    # -- trades ---------------------------------------------------------

    def stock_currency(self, symbol: str) -> str:
        """Currency from the stocks info cache ("" when unknown)."""
        with db.session_scope() as session:
            stock = db.get_stock(session, symbol)
            return (stock.currency if stock is not None else "") or ""

    def add_trade(
        self,
        symbol: str,
        side: str,
        quantity: float,
        price: float,
        fee: float = 0.0,
        note: str = "",
        executed_at: datetime | None = None,
        currency: str | None = None,
    ) -> tuple[bool, str]:
        """Record a buy/sell. Returns (ok, message); sells are blocked when
        the user does not hold enough of the security. On success the message
        describes the cash impact (buys spend cash, sells add proceeds;
        existing history is never retroactively applied to cash).

        The trade currency is resolved: explicit argument -> live quote ->
        stocks info cache. It decides which cash balance the trade moves.
        """
        symbol = symbol.strip().upper()
        if quantity <= 0:
            return False, "quantity must be greater than zero"
        if side == "sell":
            held = portfolio.position_quantity(self.positions(), symbol)
            if quantity > held + portfolio.EPSILON:
                return (
                    False,
                    f"not enough securities: holding {fmt_qty(held)}, "
                    f"tried to sell {fmt_qty(quantity)}",
                )
        if currency is None:
            quote = self.quotes.get(symbol)
            currency = (quote.currency if quote is not None else "") or ""
            if not currency:
                currency = self.stock_currency(symbol)
        currency = (currency or "").strip().upper()
        if currency and (not currency.isalpha() or len(currency) > 8):
            return False, "currency must be 1-8 letters (e.g. USD)"
        cash_note = ""
        with db.session_scope() as session:
            txn = db.add_transaction(
                session,
                symbol,
                side,
                quantity,
                price,
                fee=fee,
                currency=currency,
                note=note,
                executed_at=executed_at,
            )
            # NOTE: do not stamp info_refreshed_at here - the info fields are
            # still empty; the refresh_stock_info worker below (and the quote
            # poller) must be free to fill name/region/exchange/currency.
            #
            # Cash position: a recorded buy spends cash, a sell adds the
            # proceeds. This applies to trades recorded FROM NOW ON only -
            # existing history is never retroactively applied to cash (there
            # is no backfill; the cash table only moves when a new trade or
            # an explicit cash deposit/withdrawal is recorded).
            cash_currency = (txn.currency or "").strip().upper()
            if cash_currency:
                delta = -txn.total if side == "buy" else txn.total
                balance = db.adjust_cash(session, cash_currency, delta)
                cash_note = (
                    f"cash {signed(delta)} {cash_currency} "
                    f"(balance {fmt_price(balance)})"
                )
            else:
                cash_note = "no currency on trade - cash not updated"
        self.refresh_stock_info(symbol)  # fire-and-forget cache top-up
        self.refresh_quotes([symbol])  # value the new position right away
        return True, cash_note

    # -- cash -----------------------------------------------------------

    def cash_balances(self) -> dict[str, float]:
        """Nonzero real-cash balances per currency."""
        with db.session_scope() as session:
            return {row.currency: float(row.amount) for row in db.all_cash(session)}

    def add_cash(self, currency: str, amount: float) -> tuple[bool, str]:
        """Record a cash deposit (or withdrawal with a negative amount).

        Returns (ok, message); a withdrawal that would take the balance
        below zero is refused.
        """
        currency = currency.strip().upper()
        if not currency or not currency.isalpha() or len(currency) > 8:
            return False, "currency must be 1-8 letters (e.g. USD)"
        with db.session_scope() as session:
            current = db.get_cash(session, currency)
            if current + amount < -portfolio.EPSILON:
                return (
                    False,
                    f"not enough cash: balance {fmt_price(current)} {currency}, "
                    f"tried to withdraw {fmt_price(-amount)}",
                )
            db.adjust_cash(session, currency, amount)
        return True, ""

    # -- price alerts ----------------------------------------------------

    def price_alerts(self) -> dict[str, tuple[str, str, float]]:
        """Armed alerts: {symbol: (kind, direction, target)}.

        kind is "price" (direction above/below, target = absolute price)
        or "percent" (direction up/down, target = day-change percent).
        """
        with db.session_scope() as session:
            return {
                a.symbol: (a.kind, a.direction, a.price)
                for a in db.list_price_alerts(session)
            }

    def set_price_alert(
        self,
        symbol: str,
        direction: str,
        price: float | str,
        kind: str = "price",
    ) -> tuple[bool, str]:
        """Arm a one-shot alert for a symbol (replaces any existing).

        The alert fires on the next quote refresh that reaches the target,
        then disarms itself. kind "price" compares the quote price
        (above/below); kind "percent" compares the day change % (up/down).
        """
        symbol = symbol.strip().upper()
        if not symbol:
            return False, "symbol is required"
        kind = (kind or "price").strip().lower()
        if kind not in ("price", "percent"):
            return False, "alert type must be 'price' or 'percent'"
        direction = (direction or "").strip().lower()
        legal = ("above", "below") if kind == "price" else ("up", "down")
        if direction not in legal:
            return False, f"direction must be one of {' or '.join(legal)}"
        try:
            target = float(str(price).strip().replace(",", ""))
        except ValueError:
            return False, "target must be a number"
        if target <= 0:
            return False, "target must be greater than zero"
        with db.session_scope() as session:
            db.set_price_alert(session, symbol, direction, target, kind=kind)
        return True, ""

    def clear_price_alert(self, symbol: str) -> None:
        with db.session_scope() as session:
            db.delete_price_alert(session, symbol)

    def _check_price_alerts(self, quotes: dict[str, Quote]) -> None:
        """Fire (notify + disarm) alerts whose target the freshly fetched
        quotes have reached. Called from _apply_quotes on the app thread.

        "price" alerts compare the quote price (above/below); "percent"
        alerts compare the day change % (up/down, target stored as a
        positive percent, e.g. 5 fires at +5% / -5%).
        """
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
                if alert.kind == "percent":
                    pct = quote.change_pct
                    if pct is None:
                        continue  # no previous close yet - cannot evaluate
                    hit = (
                        pct >= alert.price
                        if alert.direction == "up"
                        else pct <= -alert.price
                    )
                    if hit:
                        db.delete_price_alert(session, symbol)
                        self.notify(
                            f"{symbol} day {pct:+.2f}% reached your alert "
                            f"({alert.direction} {fmt_price(alert.price)}%)",
                            title="Price alert",
                            severity="warning",
                        )
                else:
                    price = quote.price
                    if price is None:
                        continue
                    hit = (
                        price >= alert.price
                        if alert.direction == "above"
                        else price <= alert.price
                    )
                    if hit:
                        db.delete_price_alert(session, symbol)
                        self.notify(
                            f"{symbol} at {fmt_price(price)} reached your "
                            f"alert ({alert.direction} {fmt_price(alert.price)})",
                            title="Price alert",
                            severity="warning",
                        )

    def remove_stock(self, symbol: str) -> tuple[bool, str]:
        """Delete a stock; refused when it has a position or history."""
        symbol = symbol.strip().upper()
        held = portfolio.position_quantity(self.positions(), symbol)
        if abs(held) > portfolio.EPSILON:
            return False, f"cannot remove {symbol}: position not flat"
        with db.session_scope() as session:
            if db.list_transactions(session, symbol):
                return False, f"cannot remove {symbol}: transaction history kept"
            db.delete_stock(session, symbol)
        self.quotes.pop(symbol, None)
        return True, ""

    def cache_symbol(self, symbol: str) -> None:
        """Add a searched symbol to the stocks cache table."""
        symbol = symbol.strip().upper()
        with db.session_scope() as session:
            db.ensure_stock(session, symbol)
        self.refresh_stock_info(symbol)

    @work(thread=True, group="stockinfo")
    def refresh_stock_info(self, symbol: str) -> None:
        """Fetch basic info for a symbol, but only when the cached row is
        missing or older than INFO_TTL (10 days)."""
        with db.session_scope() as session:
            stock = db.get_stock(session, symbol)
            fresh = (
                stock is not None
                and stock.info_refreshed_at is not None
                and time.time() - stock.info_refreshed_at < INFO_TTL
            )
            if fresh:
                return
        try:
            quote = self.provider.get_quote(symbol)
        except Exception:
            return  # keep the old cache; the quote poller reports errors
        with db.session_scope() as session:
            db.update_stock_info(
                session,
                symbol,
                name=quote.name,
                region=quote.region,
                exchange=quote.exchange,
                currency=quote.currency,
                refreshed=True,
            )
        if self.home_screen is not None:
            self.call_from_thread(self.home_screen.render_rows)

    # -- quotes ---------------------------------------------------------

    def refresh_quotes(self, symbols: list[str]) -> None:
        """Start a quote refresh; symbols requested while one is in flight
        are queued and fetched as soon as the current batch completes."""
        symbols = [s for s in symbols if s]
        if not symbols:
            return
        self._pending.update(symbols)
        if self._fetching:
            return
        self._fetching = True
        self._last_poll_at = time.time()  # restart the countdown
        batch = sorted(self._pending)
        self._pending.clear()
        self.fetch_quotes(batch)

    @work(thread=True, group="quotes")
    def fetch_quotes(self, symbols: list[str]) -> None:
        """Fetch quotes for symbols in a worker thread, then update UI."""
        fetched: dict[str, Quote] = {}
        errors: dict[str, str] = {}
        try:
            for symbol in symbols:
                try:
                    fetched[symbol] = self.provider.get_quote(symbol)
                except Exception as exc:
                    errors[symbol] = f"{type(exc).__name__}: {exc}"
        finally:
            self._fetching = False
        if fetched or errors:
            self.call_from_thread(self._apply_quotes, fetched, errors)

    def _apply_quotes(self, quotes: dict[str, Quote], errors: dict[str, str]) -> None:
        from portfolio_manager.screens import DashboardScreen, DetailScreen

        self.quotes.update(quotes)
        self.errors.update(errors)
        for symbol in quotes:
            self.errors.pop(symbol, None)
        self.last_error = next(iter(errors.items()), None)
        self._refresh_stale_stock_info(quotes)
        self._check_price_alerts(quotes)
        if self.home_screen is not None:
            self.home_screen.render_rows()
        for screen in self.screen_stack:
            if isinstance(screen, DetailScreen):
                screen.redisplay()
            elif isinstance(screen, DashboardScreen):
                screen.redisplay()
        if self._pending:  # trades recorded mid-fetch: catch up now
            self.refresh_quotes(sorted(self._pending))

    def _refresh_stale_stock_info(self, quotes: dict[str, Quote]) -> None:
        """Use freshly fetched quotes to top up the stocks info cache when
        the cached row is missing or older than INFO_TTL."""
        now = time.time()
        with db.session_scope() as session:
            for symbol, quote in quotes.items():
                stock = db.get_stock(session, symbol)
                if (
                    stock is None
                    or stock.info_refreshed_at is None
                    or now - stock.info_refreshed_at >= INFO_TTL
                ):
                    db.update_stock_info(
                        session,
                        symbol,
                        name=quote.name,
                        region=quote.region,
                        exchange=quote.exchange,
                        currency=quote.currency,
                        refreshed=True,
                    )

    def seconds_to_next_refresh(self) -> float | None:
        """Seconds until the next auto-refresh, or None if polling is paused."""
        if not self.tracked_symbols() or not self.markets_active():
            return None
        return max(0.0, POLL_INTERVAL - (time.time() - self._last_poll_at))

    def markets_active(self) -> bool:
        """True if any tracked exchange has a live session (or is unknown)."""
        if not self.market_statuses:
            return True  # no data yet - keep polling
        return any(s.state in ("PRE", "OPEN", "AFTER") for s in self.market_statuses)

    def auto_refresh(self) -> None:
        """Called every POLL_INTERVAL seconds."""
        self._last_poll_at = time.time()  # keep the countdown aligned to the tick
        symbols = self.tracked_symbols()
        if symbols and self.markets_active():
            self.refresh_quotes(symbols)
        self.update_market_bar()

    # -- market session status -------------------------------------------

    def update_market_bar(self) -> None:
        # While markets are closed, time the next status re-check for the
        # upcoming session open (computed from exchange timezones), so quote
        # polling resumes right at open. Fall back to CLOSED_TTL if unknown.
        if self.markets_active():
            ttl = markets.CACHE_TTL
        else:
            nxt = markets.next_session_start()
            ttl = max(5.0, nxt - time.time() + 5.0) if nxt else markets.CLOSED_TTL
        self.fetch_market_statuses(ttl)

    @work(thread=True, group="market")
    def fetch_market_statuses(self, ttl: float) -> None:
        statuses = markets.fetch_market_statuses(ttl=ttl)
        self.call_from_thread(self._apply_market_statuses, statuses)

    def _apply_market_statuses(self, statuses: list[markets.MarketStatus]) -> None:
        was_active = self.markets_active()
        self.market_statuses = statuses
        if self.home_screen is not None:
            self.home_screen.render_market_bar()
        # Markets just opened (or first data): make sure we have fresh quotes.
        if not was_active and self.markets_active():
            symbols = self.tracked_symbols()
            if symbols:
                self.refresh_quotes(symbols)

    # -- sorting / filtering ---------------------------------------------

    def set_filter(self, text: str) -> None:
        self.filter_text = text.strip()
        if self.home_screen is not None:
            self.home_screen.render_rows()

    def set_hide_zero_holdings(self, hide: bool) -> None:
        self.hide_zero_holdings = hide
        if self.home_screen is not None:
            self.home_screen.render_rows()

    def clear_filters(self) -> None:
        self.filter_text = ""
        self.hide_zero_holdings = False
        if self.home_screen is not None:
            self.home_screen.render_rows()

    def sorted_symbols(self) -> list[str]:
        symbols = self.tracked_symbols()
        if self.hide_zero_holdings:
            # Use current quantity, not transaction history, so closed
            # positions with previous buys and sells are excluded as well.
            held = set(self.held_symbols())
            symbols = [symbol for symbol in symbols if symbol in held]
        mode = self.sort_mode
        if mode == "default":
            order = self.portfolio_order()
            rank = {s: i for i, s in enumerate(order)}
            symbols.sort(key=lambda s: rank.get(s, len(rank)))
        elif mode == "symbol_asc":
            symbols.sort()
        elif mode == "symbol_desc":
            symbols.sort(reverse=True)
        elif mode in ("value_desc", "value_asc"):
            valuation = self.valuation()
            desc = mode == "value_desc"
            # Invert for "high to low" so one ascending sort gives currency
            # groups A-Z with value descending inside each group; unpriced
            # holdings (+inf key) sit at their group's end in both directions.
            sign = -1.0 if desc else 1.0

            def value_key(symbol: str) -> tuple[str, float]:
                if not valuation.empty and symbol in valuation.index:
                    row = valuation.loc[symbol]
                    currency = row["currency"] or ""
                    value = row["value"]
                    # unknown currency sorts after all real codes
                    return currency or "\uffff", (
                        sign * float(value) if pd.notna(value) else float("inf")
                    )
                return "\uffff", float("inf")

            symbols.sort(key=value_key)
        else:
            def change_of(symbol: str) -> float:
                quote = self.quotes.get(symbol)
                pct = quote.change_pct if quote else None
                return pct if pct is not None else float("-inf")

            symbols.sort(key=change_of, reverse=mode == "change_desc")

        if self.filter_text:
            q = self.filter_text.lower()
            names = self.stock_names() if self.filter_by_name else {}

            def matches(symbol: str) -> bool:
                if q in symbol.lower():
                    return True
                if self.filter_by_name:
                    quote = self.quotes.get(symbol)
                    name = (quote.name if quote else "") or names.get(symbol, "")
                    if q in name.lower():
                        return True
                return False

            symbols = [s for s in symbols if matches(s)]
        return symbols


def main() -> None:
    PortfolioApp().run()