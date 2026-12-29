"""DashboardScreen: portfolio analytics page (swap to it from home with tab).

Shows:
  - total portfolio value per currency (grouped, never combined)
  - top-N holdings bar chart for the selected currency (N user-configurable,
    persisted in the settings table; adjust with + / -)
  - value-by-region bar chart for the selected currency

Charts are scoped to one currency at a time (cycle with `c`) because mixing
currencies in a single bar would be misleading.

Navigation: left/right (or vim h/l) switches the active section
(holdings / regions), up/down (or k/j) moves the selection (marked with a
"> " cursor), enter opens it - a holding opens its detail screen, a region
opens the RegionScreen listing the exact holdings behind that bar.
"""

from __future__ import annotations

import pandas as pd
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import Footer, Static

from portfolio_manager import db, portfolio
from portfolio_manager.charts import render_bar_chart
from portfolio_manager.config import (
    DEFAULT_TOP_HOLDINGS,
    TOP_HOLDINGS_KEY,
    TOP_HOLDINGS_MAX,
    TOP_HOLDINGS_MIN,
)
from portfolio_manager.formatting import fmt_price, signed, style_for_change
from portfolio_manager.screens.detail import DetailScreen
from portfolio_manager.screens.region import RegionScreen
from portfolio_manager.widgets import AppHeader

REGION_CAP = 12  # keep the region chart readable on short screens

SECTIONS = ("holdings", "regions")


class DashboardScreen(Screen):
    BINDINGS = [
        Binding("escape", "back", "Back", priority=True),
        Binding("tab", "back", "Back", priority=True),
        Binding("h,left", "section_prev", "< section", show=False),
        Binding("l,right", "section_next", "section >", show=False),
        Binding("up,k", "select_up", "", show=False),
        Binding("down,j", "select_down", "", show=False),
        Binding("enter", "open", "Open"),
        Binding("c", "cycle_currency", "Currency"),
        Binding("plus", "top_n_inc", "+Top N", show=False),
        Binding("minus", "top_n_dec", "-Top N", show=False),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._currency: str | None = None  # selected chart currency
        self._section: str = "holdings"  # active section for up/down/enter
        self._sel_h = 0  # selected holding row
        self._sel_r = 0  # selected region row

    def compose(self) -> ComposeResult:
        yield AppHeader()
        yield Vertical(id="dashboard-body")
        yield Footer()

    def on_mount(self) -> None:
        self.redisplay()

    def on_show(self) -> None:
        self.redisplay()

    def on_resize(self, event: events.Resize) -> None:
        self.redisplay()  # charts scale with terminal width

    # -- state helpers ---------------------------------------------------

    def _top_n(self) -> int:
        with db.session_scope() as session:
            raw = db.get_setting(session, TOP_HOLDINGS_KEY, str(DEFAULT_TOP_HOLDINGS))
        try:
            n = int(raw)
        except ValueError:
            return DEFAULT_TOP_HOLDINGS
        return max(TOP_HOLDINGS_MIN, min(TOP_HOLDINGS_MAX, n))

    def _set_top_n(self, n: int) -> None:
        n = max(TOP_HOLDINGS_MIN, min(TOP_HOLDINGS_MAX, n))
        with db.session_scope() as session:
            db.set_setting(session, TOP_HOLDINGS_KEY, str(n))
        self.redisplay()

    def _chart_rows(self) -> pd.DataFrame:
        """Held, priced positions in the selected currency."""
        valuation = self.app.valuation()
        if valuation.empty or self._currency is None:
            return valuation
        return valuation[
            valuation["value"].notna()
            & (valuation["quantity"].abs() > portfolio.EPSILON)
            & (valuation["currency"] == self._currency)
        ]

    def _holdings_rows(self) -> list[tuple[str, float]]:
        rows = self._chart_rows().sort_values("value", ascending=False).head(self._top_n())
        return [(symbol, float(r["value"])) for symbol, r in rows.iterrows()]

    def _region_rows(self) -> list[tuple[str, float]]:
        """Value grouped by the stock's cached region ("" -> Unknown)."""
        rows = self._chart_rows()
        if rows.empty:
            return []
        regions = self.app.stock_regions()
        grouped = (
            rows.assign(region=[regions.get(s) or "Unknown" for s in rows.index])
            .groupby("region")["value"]
            .sum()
            .sort_values(ascending=False)
        )
        items = [(region, float(value)) for region, value in grouped.items()]
        return items[:REGION_CAP]

    def _active_rows(self) -> list[tuple[str, float]]:
        return self._holdings_rows() if self._section == "holdings" else self._region_rows()

    def _clamp_selection(self) -> None:
        count = len(self._active_rows())
        if self._section == "holdings":
            self._sel_h = max(0, min(self._sel_h, max(0, count - 1)))
        else:
            self._sel_r = max(0, min(self._sel_r, max(0, count - 1)))

    # -- rendering --------------------------------------------------------

    def redisplay(self) -> None:
        body = self.query_one_optional("#dashboard-body", Vertical)
        if body is None:
            return  # screen not mounted yet
        body.remove_children()

        totals = self.app.currency_totals()
        currencies = sorted(totals)
        if self._currency not in currencies:
            self._currency = currencies[0] if currencies else None
        top_n = self._top_n()

        header = (
            "[b]Dashboard[/b]   "
            "[dim]h/l or ←/→: section | k/j or ↑/↓: select | "
            "enter: open | c: currency | +/-: top N | esc/tab: back[/dim]"
        )
        body.mount(Static(header))

        if not totals:
            body.mount(Static("[dim]no positions yet - press b on the portfolio "
                               "page to record a buy[/dim]"))
            return

        # -- totals by currency (never combined) --
        body.mount(Static("[b]Total by currency[/b]"))
        lines = []
        for currency, t in totals.items():
            day, base = t["day"], t["base"]
            pct = f" ({day / base * 100:+.2f}%)" if base else ""
            color = style_for_change(day)
            marker = "*" if currency == self._currency else " "
            cash = t.get("cash", 0.0)
            cash_part = f"  [dim](cash {fmt_price(cash)})[/dim]" if abs(cash) > 1e-9 else ""
            lines.append(
                f"[{color if currency == self._currency else 'dim'}]{marker}[/] "
                f"[b]{currency}[/b]  {fmt_price(t['value'])}{cash_part}   "
                f"[{color}]day {signed(day)}{pct}[/]"
            )
        body.mount(Static("\n".join(lines)))

        # -- charts for the selected currency --
        # Render to the body's INNER width (region minus the 1+1 padding set
        # in app.tcss), not app.size.width - 4. The old guess over-counted by
        # 2 columns, so full-length bars exceeded the Static's box and their
        # values wrapped onto a second line (the recurring GME/US-chart bug).
        width = max(30, body.region.width - 4)
        self._clamp_selection()

        holdings = self._holdings_rows()
        active = "▶ " if self._section == "holdings" else "  "
        body.mount(Static(f"[b]{active}Top {top_n} holdings ({self._currency})[/b]"))
        body.mount(
            Static(render_bar_chart(
                holdings,
                width=width,
                selected=self._sel_h if self._section == "holdings" else None,
            ))
        )

        regions = self._region_rows()
        active = "▶ " if self._section == "regions" else "  "
        body.mount(Static(f"[b]{active}Value by region ({self._currency})[/b]"))
        body.mount(
            Static(render_bar_chart(
                regions,
                width=width,
                selected=self._sel_r if self._section == "regions" else None,
            ))
        )

    # -- actions ----------------------------------------------------------

    def action_back(self) -> None:
        self.app.pop_screen()

    def action_section_prev(self) -> None:
        idx = SECTIONS.index(self._section)
        self._section = SECTIONS[(idx - 1) % len(SECTIONS)]
        self._clamp_selection()
        self.redisplay()

    def action_section_next(self) -> None:
        idx = SECTIONS.index(self._section)
        self._section = SECTIONS[(idx + 1) % len(SECTIONS)]
        self._clamp_selection()
        self.redisplay()

    def action_select_up(self) -> None:
        if self._section == "holdings":
            self._sel_h = max(0, self._sel_h - 1)
        else:
            self._sel_r = max(0, self._sel_r - 1)
        self.redisplay()

    def action_select_down(self) -> None:
        count = len(self._active_rows())
        if self._section == "holdings":
            self._sel_h = min(self._sel_h + 1, max(0, count - 1))
        else:
            self._sel_r = min(self._sel_r + 1, max(0, count - 1))
        self.redisplay()

    def action_open(self) -> None:
        """Open the selected row: holding -> detail screen, region -> its
        exact holdings (region screen)."""
        rows = self._active_rows()
        if not rows or self._currency is None:
            return
        if self._section == "holdings":
            symbol = rows[self._sel_h][0]
            self.app.push_screen(DetailScreen(symbol))
        else:
            region = rows[self._sel_r][0]
            self.app.push_screen(RegionScreen(region, self._currency))

    def action_cycle_currency(self) -> None:
        totals = self.app.currency_totals()
        currencies = sorted(totals)
        if not currencies:
            return
        if self._currency in currencies:
            idx = (currencies.index(self._currency) + 1) % len(currencies)
        else:
            idx = 0
        self._currency = currencies[idx]
        self.redisplay()

    def action_top_n_inc(self) -> None:
        self._set_top_n(self._top_n() + 1)

    def action_top_n_dec(self) -> None:
        self._set_top_n(self._top_n() - 1)