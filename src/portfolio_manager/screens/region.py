"""RegionScreen: the exact holdings behind a dashboard region bar.

Opened from the dashboard by selecting a region and pressing enter. Lists
every holding in that region (for the selected currency) with qty, price,
value and day change; enter on a row opens that holding's detail screen.
"""

from __future__ import annotations

import math

from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Header, Static

from portfolio_manager import portfolio
from portfolio_manager.config import NARROW_WIDTH
from portfolio_manager.formatting import (
    fmt_price,
    fmt_qty,
    signed,
    style_for_change,
)
from portfolio_manager.screens.detail import DetailScreen
from portfolio_manager.widgets import AppHeader, PositionsTable


class RegionScreen(Screen):
    BINDINGS = [
        Binding("escape", "back", "Back", priority=True),
        Binding("q", "back", "Back", priority=True),
        Binding("up,k", "cursor_up", "", show=False),
        Binding("down,j", "cursor_down", "", show=False),
    ]

    def __init__(self, region: str, currency: str) -> None:
        super().__init__()
        self.region_name = region
        self.currency = currency

    def compose(self) -> ComposeResult:
        yield AppHeader()
        yield Static("", id="region-title")
        yield PositionsTable(id="region-quotes")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#region-quotes", PositionsTable)
        table.cursor_type = "row"
        table.fixed_rows = 1
        self.redisplay()

    def on_show(self) -> None:
        self.redisplay()

    def on_resize(self, event: events.Resize) -> None:
        header = self.query_one_optional(Header)
        if header is not None:
            header.display = self.app.size.width >= NARROW_WIDTH

    def _holdings(self):
        """Held, priced positions in this region and currency, value desc."""
        valuation = self.app.valuation()
        if valuation.empty:
            return valuation
        regions = self.app.stock_regions()
        rows = valuation[
            valuation["value"].notna()
            & (valuation["quantity"].abs() > portfolio.EPSILON)
            & (valuation["currency"] == self.currency)
        ]
        mask = [
            (regions.get(symbol) or "Unknown") == self.region_name
            for symbol in rows.index
        ]
        rows = rows[mask]
        return rows.sort_values("value", ascending=False)

    def redisplay(self) -> None:
        title = self.query_one_optional("#region-title", Static)
        table = self.query_one_optional("#region-quotes", PositionsTable)
        if title is None or table is None:
            return  # screen not mounted yet
        rows = self._holdings()
        total = float(rows["value"].sum()) if not rows.empty else 0.0
        title.update(
            f"[b]Region: {self.region_name} ({self.currency})[/b]   "
            f"total {fmt_price(total)}   "
            "[dim]enter: details | esc: back[/dim]"
        )
        selected = None
        if table.row_count:
            try:
                selected = str(
                    table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
                )
            except Exception:
                pass
        names = self.app.stock_names()
        table.clear(columns=True)
        table.add_columns("Symbol", "Name", "Qty", "Price", "Value", "Day Chg")
        for symbol, row in rows.iterrows():
            quote = self.app.quotes.get(symbol)
            qty = float(row["quantity"])
            day = row["day_change"]
            day_color = style_for_change(day if not math.isnan(day) else None)
            table.add_row(
                symbol,
                (quote.name if quote else "") or names.get(symbol, ""),
                fmt_qty(qty),
                fmt_price(row["price"]),
                f"{fmt_price(row['value'])} {self.currency}",
                f"[{day_color}]{signed(day)}[/]" if not math.isnan(day) else "-",
                key=symbol,
            )
        if selected is not None:
            try:
                table.move_cursor(row=list(table.rows.keys()).index(selected))
            except (ValueError, IndexError):
                pass
        if table.row_count:
            table.focus()

    # -- actions ----------------------------------------------------------

    def action_back(self) -> None:
        self.app.pop_screen()

    def action_cursor_up(self) -> None:
        self.query_one("#region-quotes", PositionsTable).action_cursor_up()

    def action_cursor_down(self) -> None:
        self.query_one("#region-quotes", PositionsTable).action_cursor_down()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        symbol = str(event.row_key.value)
        self.app.push_screen(DetailScreen(symbol))