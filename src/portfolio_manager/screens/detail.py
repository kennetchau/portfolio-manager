"""DetailScreen: quote details + book info + transaction history."""

from __future__ import annotations

import time

from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import Footer, Header, Static

from portfolio_manager import db, portfolio
from portfolio_manager.config import NARROW_WIDTH, QUOTE_TTL
from portfolio_manager.formatting import (
    change_style,
    fmt_big,
    fmt_change,
    fmt_money,
    fmt_price,
    fmt_qty,
    signed,
    style_for_change,
)
from portfolio_manager.screens.alert import AlertScreen
from portfolio_manager.screens.trade import TradeScreen
from portfolio_manager.widgets import AppHeader


class DetailScreen(Screen):
    """Quote details + book info (avg cost, value, P/L) + trade history."""

    BINDINGS = [
        Binding("escape", "back", "Back", priority=True),
        Binding("q", "back", "Back", priority=True),
        Binding("b", "buy", "Buy"),
        Binding("x", "sell", "Sell"),
        Binding("t", "alert", "Alert"),
        Binding("r", "refresh", "Refresh"),
        Binding("up,k", "scroll_up", "", show=False),
        Binding("down,j", "scroll_down", "", show=False),
    ]

    def __init__(self, symbol: str) -> None:
        super().__init__()
        self.symbol = symbol

    def compose(self) -> ComposeResult:
        yield AppHeader()
        yield Vertical(id="detail-body")
        yield Footer()

    def on_mount(self) -> None:
        self._update_header_visibility()
        self.redisplay()
        quote = self.app.quotes.get(self.symbol)
        if quote is None or quote.is_stale(QUOTE_TTL):
            self.app.refresh_quotes([self.symbol])

    def on_show(self) -> None:
        self.redisplay()

    def on_resize(self, event: events.Resize) -> None:
        self._update_header_visibility()

    def _update_header_visibility(self) -> None:
        header = self.query_one_optional(Header)
        if header is not None:
            header.display = self.app.size.width >= NARROW_WIDTH

    def redisplay(self) -> None:
        body = self.query_one_optional("#detail-body", Vertical)
        if body is None:
            return  # screen not mounted yet
        body.remove_children()
        quote = self.app.quotes.get(self.symbol)
        error = self.app.errors.get(self.symbol)
        if quote is None:
            message = (
                f"[red]{self.symbol}: fetch failed[/red] - {error}"
                if error
                else f"{self.symbol}: no data (press r to retry)"
            )
            body.mount(Static(message))
            return
        fetched = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(quote.fetched_at))
        alert = self.app.price_alerts().get(self.symbol)
        if alert:
            kind, direction, target = alert
            unit = "%" if kind == "percent" else ""
            alert_line = (
                f"[yellow]{direction} {fmt_price(target)}{unit}[/yellow] "
                "[dim](t to change)[/dim]"
            )
        else:
            alert_line = "[dim]none (press t to set)[/dim]"
        lines = [
            f"[b]{quote.name}[/b] ({quote.symbol})",
            "",
            f"Price:        [b]{fmt_price(quote.price)}[/b] {quote.currency}",
            f"Change:       [{change_style(quote)}]{fmt_change(quote)}[/]",
            f"Prev close:   {fmt_price(quote.previous_close)}",
            f"Day range:    {fmt_price(quote.day_low)} - {fmt_price(quote.day_high)}",
            f"Volume:       {quote.volume:,}" if quote.volume else "Volume:       -",
            f"Market cap:   {fmt_big(quote.market_cap)}",
            f"Alert:        {alert_line}",
            "",
            f"[dim]source: {quote.provider} | fetched: {fetched}[/dim]",
        ]
        if error:
            lines.insert(0, f"[red]⚠ last refresh failed: {error}[/red]")
        body.mount(Static("\n".join(lines)))
        self._mount_position(body)
        self._mount_history(body)

    def _mount_position(self, body: Vertical) -> None:
        """Book section: shares held, avg book price, cost basis, value, P/L."""
        positions = self.app.positions()
        held = portfolio.position_quantity(positions, self.symbol)
        lines = ["", "[b]Position[/b]"]
        if abs(held) <= portfolio.EPSILON:
            lines.append("[dim]no position[/dim]")
        else:
            row = positions.loc[self.symbol]
            quote = self.app.quotes.get(self.symbol)
            currency = (quote.currency if quote and quote.currency else row["currency"]) or ""
            value = held * quote.price if quote and quote.price is not None else None
            cost = held * float(row["avg_cost"])
            unrealized = (value - cost) if value is not None else None
            day = None
            if quote is not None and quote.price is not None and quote.previous_close is not None:
                day = (quote.price - quote.previous_close) * held
            lines.append(f"Shares:       {fmt_qty(held)}")
            lines.append(f"Avg cost:     {fmt_price(row['avg_cost'])} {currency} (weighted, incl. fees)")
            lines.append(f"Cost basis:   {fmt_money(cost, currency)}")
            lines.append(f"Value:        {fmt_money(value, currency)}")
            if unrealized is not None:
                pct = f" ({unrealized / cost * 100:+.2f}%)" if cost else ""
                lines.append(
                    f"Unrealized:   [{style_for_change(unrealized)}]{signed(unrealized)}{pct}[/]"
                )
            if day is not None:
                lines.append(f"Day change:   [{style_for_change(day)}]{signed(day)}[/]")
        body.mount(Static("\n".join(lines)))

    def _mount_history(self, body: Vertical) -> None:
        """Most recent transactions for this symbol (newest first)."""
        with db.session_scope() as session:
            txns = db.list_transactions(session, self.symbol)
        lines = ["", "[b]Transactions[/b]"]
        if not txns:
            lines.append("[dim]none recorded (press b to buy, x to sell)[/dim]")
        else:
            for t in txns[:50]:
                side = "[green]buy [/green]" if t.side == "buy" else "[red]sell[/red]"
                lines.append(
                    f"{t.executed_at:%Y-%m-%d %H:%M}  {side}  "
                    f"{fmt_qty(t.quantity)} @ {fmt_price(t.price)}  "
                    f"total {fmt_money(t.total, t.currency)}"
                    + (f"  [dim]{t.note}[/dim]" if t.note else "")
                )
            if len(txns) > 50:
                lines.append(f"[dim]... {len(txns) - 50} more[/dim]")
        body.mount(Static("\n".join(lines)))

    def action_back(self) -> None:
        self.app.pop_screen()

    def action_buy(self) -> None:
        self.app.push_screen(TradeScreen(self.symbol, "buy"))

    def action_sell(self) -> None:
        self.app.push_screen(TradeScreen(self.symbol, "sell"))

    def action_alert(self) -> None:
        self.app.push_screen(AlertScreen(self.symbol))

    def action_refresh(self) -> None:
        self.app.refresh_quotes([self.symbol])

    def action_scroll_up(self) -> None:
        body = self.query_one_optional("#detail-body", Vertical)
        if body is not None:
            body.scroll_relative(y=-3)

    def action_scroll_down(self) -> None:
        body = self.query_one_optional("#detail-body", Vertical)
        if body is not None:
            body.scroll_relative(y=3)