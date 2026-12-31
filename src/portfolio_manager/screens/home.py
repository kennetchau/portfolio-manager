"""HomeScreen: positions table + market bar + per-currency summary bar."""

from __future__ import annotations

import math
from datetime import datetime

from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Header, Static

from portfolio_manager import portfolio
from portfolio_manager.config import NARROW_WIDTH, SORT_LABELS
from portfolio_manager.formatting import (
    change_style,
    fmt_price,
    fmt_qty,
    signed,
    stacked_cell,
    style_for_change,
)
from portfolio_manager.screens.cash import CashScreen
from portfolio_manager.screens.dashboard import DashboardScreen
from portfolio_manager.screens.detail import DetailScreen
from portfolio_manager.screens.modals import AddScreen, FilterScreen, SortScreen
from portfolio_manager.screens.trade import TradeScreen
from portfolio_manager.widgets import AppHeader, PositionsTable


class HomeScreen(Screen):
    """Positions table with a frozen header; summary bar shows per-currency
    portfolio value above the table."""

    BINDINGS = [
        Binding("up,k", "cursor_up", "", show=False),
        Binding("down,j", "cursor_down", "", show=False),
        Binding("enter", "detail", "Details"),
        Binding("b", "buy", "Buy"),
        Binding("x", "sell", "Sell"),
        Binding("a", "add", "Add"),
        Binding("c", "cash", "Cash"),
        Binding("d", "remove", "Remove"),
        Binding("r", "refresh", "Refresh"),
        Binding("o", "sort", "Sort"),
        Binding("f", "filter", "Filter"),
        Binding("tab", "dashboard", "Dashboard", priority=True),
        Binding("ctrl+r", "clear_filter", "Reset filters", show=False),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._narrow = False

    def compose(self) -> ComposeResult:
        yield AppHeader()
        yield Static("", id="market-bar")
        # Summary above the table: value first, details below.
        yield Static("", id="summary-bar")
        yield PositionsTable(id="quotes")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#quotes", PositionsTable)
        table.cursor_type = "row"
        # Pin the column headers so they stay visible while the rows scroll.
        table.fixed_rows = 1
        self._narrow = self.app.size.width < NARROW_WIDTH
        self._update_header_visibility()
        self.render_market_bar()
        self.render_rows()
        self.set_interval(1.0, self.render_market_bar)  # keep the clock ticking
        symbols = self.app.tracked_symbols()
        if symbols and not any(self.app.quotes.get(s) for s in symbols):
            self.app.refresh_quotes(symbols)

    def on_show(self) -> None:
        self.render_rows()

    def on_resize(self, event: events.Resize) -> None:
        narrow = event.size.width < NARROW_WIDTH
        if narrow != self._narrow:
            self._narrow = narrow
            self._update_header_visibility()
            self.render_rows()
            self.render_market_bar()

    def _update_header_visibility(self) -> None:
        header = self.query_one_optional(Header)
        if header is not None:
            header.display = not self._narrow

    # -- rendering -------------------------------------------------------

    def render_market_bar(self) -> None:
        bar = self.query_one_optional("#market-bar", Static)
        if bar is None:
            return  # screen not mounted yet
        now = datetime.now()
        date_time = now.strftime("%a %Y-%m-%d %H:%M:%S")

        colors = {"OPEN": "green", "PRE": "yellow", "AFTER": "yellow"}
        market_parts = []
        for status in self.app.market_statuses:
            color = colors.get(status.state, "red" if status.state == "CLOSED" else "dim")
            market_parts.append(f"{status.exchange}: [{color}]{status.state.lower()}[/]")
        if not self.app.market_statuses:
            market_parts.append("[dim]markets: unknown[/dim]")

        alert_count = len(self.app.price_alerts())
        if alert_count:
            market_parts.append(
                f"[yellow]{alert_count} price alert{'s' if alert_count > 1 else ''} armed[/yellow]"
            )

        sort_part = f"[dim]sort: {SORT_LABELS[self.app.sort_mode]} (o)[/dim]"
        filter_part = None
        filter_parts = []
        if self.app.filter_text:
            names = " +names" if self.app.filter_by_name else ""
            filter_parts.append(f"{self.app.filter_text}{names}")
        if self.app.hide_zero_holdings:
            filter_parts.append("open only")
        if filter_parts:
            filter_part = f"[cyan]filter: {' + '.join(filter_parts)} (ctrl+r clears)[/cyan]"
        error_part = None
        if self.app.last_error is not None:
            symbol, message = self.app.last_error
            message = message.replace("[", "(").replace("]", ")")
            if len(message) > 60:
                message = message[:57] + "..."
            error_part = f"[red]⚠ {symbol}: {message}[/]"

        countdown = self.app.seconds_to_next_refresh()
        if countdown is not None:
            refresh_part = f"[dim]next refresh: {countdown:.0f}s[/dim]"
        elif self.app.tracked_symbols():
            refresh_part = "[dim]poll paused[/dim]"
        else:
            refresh_part = None

        if self._narrow:
            # Compact: stack market statuses vertically, one per line.
            bar.styles.height = "auto"
            lines = [f"[b]{date_time}[/b] {sort_part}"]
            lines.extend(market_parts)
            if filter_part:
                lines.append(filter_part)
            if refresh_part:
                lines.append(refresh_part)
            if error_part:
                lines.append(error_part)
            bar.update("\n".join(lines))
        else:
            bar.styles.height = 1
            parts = [f"[b]{date_time}[/b]"]
            parts.extend(market_parts)
            if filter_part:
                parts.append(filter_part)
            if refresh_part:
                parts.append(refresh_part)
            if error_part:
                parts.append(error_part)
            parts.append(sort_part)
            bar.update("  |  ".join(parts))

    def render_summary(self) -> None:
        """Per-currency portfolio value + day change (grouped, not converted)."""
        bar = self.query_one_optional("#summary-bar", Static)
        if bar is None:
            return
        totals = self.app.currency_totals()
        if not totals:
            bar.update(
                "[dim]no positions yet - press a to add a stock, then b to buy[/dim]"
            )
            return
        parts = []
        for currency, t in sorted(totals.items()):
            day, base = t["day"], t["base"]
            pct = f" ({day / base * 100:+.2f}%)" if base else ""
            color = style_for_change(day)
            cash = t.get("cash", 0.0)
            cash_part = f" [dim](cash {fmt_price(cash)})[/dim]" if abs(cash) > 1e-9 else ""
            parts.append(
                f"[b]{currency}[/b] {fmt_price(t['value'])}{cash_part}  "
                f"[{color}]day {signed(day)}{pct}[/]"
            )
        if self._narrow:
            # One currency per line so nothing is cut off on small screens.
            bar.update("\n".join(parts))
        else:
            bar.update("Portfolio:   " + "   |   ".join(parts))

    def render_rows(self) -> None:
        table = self.query_one_optional("#quotes", PositionsTable)
        if table is None:
            return  # screen not mounted yet
        selected = self.selected_symbol()
        valuation = self.app.valuation()
        names = self.app.stock_names()
        table.clear(columns=True)
        if self._narrow:
            table.add_columns("Symbol", "Price / Chg")
        else:
            table.add_columns(
                "Symbol", "Name", "Qty", "Price", "Value",
                "Day Chg", "Day Chg %", "Unrealized",
            )

        for symbol in self.app.sorted_symbols():
            row = valuation.loc[symbol] if symbol in valuation.index else None
            quote = self.app.quotes.get(symbol)
            has_error = symbol in self.app.errors
            qty = float(row["quantity"]) if row is not None else 0.0
            value = row["value"] if row is not None else float("nan")
            day = row["day_change"] if row is not None else float("nan")
            unrealized = row["unrealized"] if row is not None else float("nan")
            currency = (row["currency"] if row is not None else "") or ""

            if self._narrow:
                if quote is None and has_error:
                    table.add_row(symbol, "[red](error)[/red]", key=symbol)
                else:
                    # Compact: price + change(%) only - qty/value would
                    # clutter the row. height=None lets the stacked
                    # multi-line cell auto-size instead of being clipped.
                    cell = (
                        stacked_cell(quote)
                        if quote is not None
                        else Text("(loading...)", style="dim")
                    )
                    table.add_row(symbol, cell, key=symbol, height=None)
                continue

            name = (quote.name if quote else "") or names.get(symbol, "")
            held = abs(qty) > portfolio.EPSILON
            value_text = fmt_price(value) if held else "-"
            day_text = signed(day) if held and not math.isnan(day) else "-"
            if quote is None:
                label = "[red](error)[/red]" if has_error else "(loading...)"
                table.add_row(symbol, name, fmt_qty(qty), label, "-", "-", "-", "-", key=symbol)
                continue
            pct = quote.change_pct
            day_color = style_for_change(day if not math.isnan(day) else None)
            # Unrealized P/L = market value - book cost basis; only shown
            # for held positions with a live price.
            if held and not math.isnan(unrealized):
                unrealized_cell = (
                    f"[{style_for_change(unrealized)}]{signed(unrealized)}[/]"
                )
            else:
                unrealized_cell = "-"
            table.add_row(
                symbol,
                name,
                fmt_qty(qty),
                fmt_price(quote.price),
                f"{value_text} {currency}".strip() if held else "-",
                f"[{day_color}]{day_text}[/]" if held and not math.isnan(day) else "-",
                f"[{change_style(quote)}]{pct:+.2f}%[/]" if pct is not None else "-",
                unrealized_cell,
                key=symbol,
            )
        if selected is not None:
            try:
                table.move_cursor(row=list(table.rows.keys()).index(selected))
            except (ValueError, IndexError):
                pass
        if self.app.tracked_symbols():
            table.focus()
        self.render_summary()
        self.render_market_bar()

    def selected_symbol(self) -> str | None:
        table = self.query_one_optional("#quotes", PositionsTable)
        if table is None or table.row_count == 0:
            return None
        try:
            return str(table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value)
        except Exception:
            return None

    # -- actions ---------------------------------------------------------

    def _trade(self, side: str) -> None:
        symbol = self.selected_symbol()
        if symbol:
            self.app.push_screen(TradeScreen(symbol, side))
        else:
            self.app.notify("select a stock first (press a to add one)", severity="warning")

    def action_detail(self) -> None:
        symbol = self.selected_symbol()
        if symbol:
            self.app.push_screen(DetailScreen(symbol))

    def action_buy(self) -> None:
        self._trade("buy")

    def action_sell(self) -> None:
        self._trade("sell")

    def action_add(self) -> None:
        self.app.push_screen(AddScreen())

    def action_cash(self) -> None:
        self.app.push_screen(CashScreen())

    def action_remove(self) -> None:
        symbol = self.selected_symbol()
        if not symbol:
            return
        ok, message = self.app.remove_stock(symbol)
        if not ok:
            self.app.notify(message, severity="error")
        self.render_rows()

    def action_refresh(self) -> None:
        self.app.refresh_quotes(self.app.tracked_symbols())

    def action_sort(self) -> None:
        self.app.push_screen(SortScreen())

    def action_filter(self) -> None:
        self.app.push_screen(FilterScreen())

    def action_dashboard(self) -> None:
        self.app.push_screen(DashboardScreen())

    def action_clear_filter(self) -> None:
        if self.app.filter_text or self.app.hide_zero_holdings:
            self.app.clear_filters()

    def action_cursor_up(self) -> None:
        self.query_one("#quotes", PositionsTable).action_cursor_up()

    def action_cursor_down(self) -> None:
        self.query_one("#quotes", PositionsTable).action_cursor_down()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        symbol = str(event.row_key.value)
        self.app.push_screen(DetailScreen(symbol))