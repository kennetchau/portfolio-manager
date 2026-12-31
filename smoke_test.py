"""Headless end-to-end smoke test (no network required).

Covers:
  1. pandas position math (weighted-average cost, sells, valuation,
     per-currency totals)
  2. the SQLAlchemy layer (schema, FK, stored totals, sell blocking)
  3. the Textual app running headless with a fake provider: home rows,
     summary bar, trade recording, over-sell rejection.

Run:  python smoke_test.py
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

# Use a throwaway DB before the app touches it.
_tmp = tempfile.mkdtemp(prefix="portfolio-manager-test-")
os.environ["PORTFOLIO_MANAGER_CONFIG"] = _tmp

sys.path.insert(0, str(Path(__file__).parent / "src"))

import pandas as pd  # noqa: E402
from textual.widgets import Static  # noqa: E402

from portfolio_manager import db, portfolio  # noqa: E402
from portfolio_manager.providers import Quote  # noqa: E402

FAILURES: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    status = "ok " if condition else "FAIL"
    print(f"  [{status}] {name}" + (f" - {detail}" if detail and not condition else ""))
    if not condition:
        FAILURES.append(name)


def close(a: float | None, b: float, tol: float = 1e-6) -> bool:
    return a is not None and abs(a - b) < tol


# -- 1. position math ------------------------------------------------------

def test_position_math() -> None:
    print("position math (pandas)")
    tx = pd.DataFrame(
        [
            # AAPL: buy 100 @ 10 (+10 fee) then buy 200 @ 11 -> avg = (1010+2200)/300
            {"stock_id": "AAPL", "side": "buy", "quantity": 100, "price": 10.0, "fee": 10.0, "total": 1010.0, "currency": "USD"},
            {"stock_id": "AAPL", "side": "buy", "quantity": 200, "price": 11.0, "fee": 0.0, "total": 2200.0, "currency": "USD"},
            # SHOP: buy 5 @ 20, sell 2 @ 25
            {"stock_id": "SHOP", "side": "buy", "quantity": 5, "price": 20.0, "fee": 0.0, "total": 100.0, "currency": "CAD"},
            {"stock_id": "SHOP", "side": "sell", "quantity": 2, "price": 25.0, "fee": 0.0, "total": 50.0, "currency": "CAD"},
            # Fully closed position: buy then sell everything
            {"stock_id": "ZZZ", "side": "buy", "quantity": 10, "price": 1.0, "fee": 0.0, "total": 10.0, "currency": "USD"},
            {"stock_id": "ZZZ", "side": "sell", "quantity": 10, "price": 2.0, "fee": 0.0, "total": 20.0, "currency": "USD"},
        ]
    )
    pos = portfolio.positions_frame(tx)

    check("AAPL quantity", close(pos.loc["AAPL", "quantity"], 300))
    check("AAPL weighted avg cost incl. fee", close(pos.loc["AAPL", "avg_cost"], 3210 / 300))
    check("SHOP quantity after sell", close(pos.loc["SHOP", "quantity"], 3))
    check("SHOP avg cost unchanged by sell", close(pos.loc["SHOP", "avg_cost"], 20.0))
    check("ZZZ is flat", close(pos.loc["ZZZ", "quantity"], 0.0))
    check("held_symbols excludes flat", portfolio.held_symbols(pos) == ["AAPL", "SHOP"])

    quotes = {
        "AAPL": Quote(symbol="AAPL", price=12.0, previous_close=11.0, currency="USD"),
        "SHOP": Quote(symbol="SHOP", price=22.0, previous_close=21.0, currency="CAD"),
    }
    val = portfolio.valuation_rows(pos, quotes)
    check("AAPL value = 300 * 12", close(val.loc["AAPL", "value"], 3600))
    check("AAPL day change = 300 * 1", close(val.loc["AAPL", "day_change"], 300))
    check("AAPL unrealized", close(val.loc["AAPL", "unrealized"], 3600 - 300 * (3210 / 300)))
    check("SHOP value = 3 * 22", close(val.loc["SHOP", "value"], 66))
    check("SHOP unrealized = value - cost", close(val.loc["SHOP", "unrealized"], 66 - 3 * 20.0))

    totals = portfolio.currency_totals(val)
    check("USD subtotal", close(totals["USD"]["value"], 3600))
    check("CAD subtotal", close(totals["CAD"]["value"], 66))
    check("USD day change", close(totals["USD"]["day"], 300))
    check("two currency groups", set(totals) == {"USD", "CAD"})


# -- 1b. region heuristics ---------------------------------------------------

def test_regions() -> None:
    print("region heuristics")
    from portfolio_manager import regions
    from portfolio_manager.regions import guess_region

    check(
        "regions.json loaded",
        len(regions.NAME_KEYWORDS) > 0 and len(regions.EXCHANGE_REGIONS) > 0,
    )
    # structured country wins
    check("country field wins", guess_region("Any Name", "PCX", "France") == "France")
    # name keywords for exposure funds
    check("india ETF via name", guess_region("Franklin FTSE India ETF", "PCX") == "India")
    check("vietnam ETF via name", guess_region("VanEck Vietnam ETF", "BTS") == "Vietnam")
    check("malaysia ETF via name", guess_region("iShares MSCI Malaysia Index Fun", "PCX") == "Malaysia")
    check("TSX in name -> Canada", guess_region("iSHARES SP TSX 60 INDEX ETF", "TOR") == "Canada")
    # "ex-<place>" must not trigger; the pacific keyword catches it instead
    check("ex-japan excluded, pacific matched", guess_region("iShares MSCI Pacific Ex-Japan I", "PCX") == "Pacific")
    # truncated/glued names still match (substring keywords)
    check("glued name FTSEEuropean", guess_region("Vanguard FTSEEuropean ETF", "PCX") == "Europe")
    # exchange fallback
    check("exchange fallback PCX", guess_region("iShares Core S&P 500 ETF", "PCX") == "United States")
    check("exchange fallback TOR", guess_region("GLOBAL X HIGH INTEREST SAVINGS ", "TOR") == "Canada")
    check("nothing identifiable", guess_region("", "") == "")


# -- 1c. bar charts ---------------------------------------------------------

def test_charts() -> None:
    print("bar charts")
    from portfolio_manager.charts import render_bar_chart

    chart = str(render_bar_chart([("AAPL", 3600.0), ("SHOP", 66.0)], width=50))
    check("chart shows labels", "AAPL" in chart and "SHOP" in chart)
    check("chart shows bars", "█" in chart)
    check("chart shows values", "3,600.00" in chart)
    empty = str(render_bar_chart([], width=50))
    check("empty chart placeholder", "no data" in empty, empty)

    # regression: no row (selected or not) may exceed the requested width -
    # otherwise its value wraps onto a second line (the CASH.TO/GME bug)
    for width in (30, 40, 60, 80):
        for selected in (0, None):
            chart = render_bar_chart(
                [("CASH.TO", 72380.05), ("XIU.TO", 66550.00), ("BB.TO", 65730.00)],
                width=width,
                selected=selected,
            )
            over = [ln for ln in str(chart).split("\n") if len(ln) > width]
            check(
                f"rows fit width {width} (selected={selected})",
                not over,
                str(over),
            )

    # the dashboard must size charts to the Static's inner width, not the
    # app width: a 160-col screen gives the body a 156-col inner region, and
    # charts built for 160 wrapped their values onto a second line there.
    async def _dashboard_width() -> None:
        import tempfile as _tf

        from portfolio_manager import db as _db
        from portfolio_manager.providers import Quote as _Quote

        _cfg = _tf.mkdtemp()
        _prev_cfg = os.environ.get("PORTFOLIO_MANAGER_CONFIG")
        os.environ["PORTFOLIO_MANAGER_CONFIG"] = _cfg
        try:
            _db.init_db()
            prices = {"GME": 64515.0, "IVV": 33361.2, "VGK": 15339.6}
            with _db.session_scope() as s:
                for sym, price in prices.items():
                    _db.update_stock_info(s, sym, name=sym, currency="USD")
                    _db.add_transaction(
                        s, sym, "buy", 100, price / 100, currency="USD"
                    )

            from portfolio_manager.app import PortfolioApp

            class _Fake:
                def get_quote(self, symbol):
                    return _Quote(symbol=symbol, name=symbol, price=100.0,
                                  previous_close=100.0, currency="USD")

            app = PortfolioApp()
            app.provider = _Fake()
            async with app.run_test(size=(160, 24)) as pilot:
                await pilot.pause()
                app.refresh_quotes(list(prices))
                await pilot.pause()
                await pilot.pause()
                await pilot.press("tab")  # open dashboard
                await pilot.pause()
                from textual.widgets import Static

                for w in app.screen.query(Static):
                    content = getattr(w, "_Static__content", None)
                    if isinstance(content, str):
                        continue
                    # a chart Static: content must fit its own region width
                    maxw = max(len(ln) for ln in content.plain.split("\n"))
                    check(
                        f"chart fits body inner width (<= {w.region.width})",
                        maxw <= w.region.width,
                        f"content {maxw} > region {w.region.width}",
                    )
        finally:
            if _prev_cfg is None:
                os.environ.pop("PORTFOLIO_MANAGER_CONFIG", None)
            else:
                os.environ["PORTFOLIO_MANAGER_CONFIG"] = _prev_cfg

    asyncio.run(_dashboard_width())


# -- 2. database layer ------------------------------------------------------

def _cached_name(path: Path) -> str:
    db.init_db(path)
    with db.session_scope() as session:
        stock = db.get_stock(session, "AAPL")
        return stock.name if stock else ""


def test_database() -> None:
    print("database (sqlalchemy + sqlite)")
    path = Path(_tmp) / "unit-test.db"
    db.init_db(path)
    with db.session_scope() as session:
        db.update_stock_info(session, "AAPL", name="Apple Inc.", region="US", currency="USD", refreshed=True)
        db.add_transaction(session, "AAPL", "buy", 300, 10.0, fee=5.0, executed_at=datetime(2024, 1, 2, 10, 0))
        db.add_transaction(session, "AAPL", "sell", 100, 12.0, fee=1.0, executed_at=datetime(2024, 2, 2, 10, 0))
        txns = db.list_transactions(session, "AAPL")

    check("transactions recorded", len(txns) == 2)
    buy = next(t for t in txns if t.side == "buy")
    sell = next(t for t in txns if t.side == "sell")
    check("buy total includes fee", close(buy.total, 300 * 10 + 5))
    check("sell total nets the fee", close(sell.total, 100 * 12 - 1))
    check("stock info cached", _cached_name(path) == "Apple Inc.")

    # foreign key: transactions reference stocks.symbol
    with db.session_scope() as session:
        conn = session.connection().connection
        fks = conn.execute("PRAGMA foreign_key_list(transactions)").fetchall()
    check("transactions has FK to stocks", any(row[2] == "stocks" for row in fks), str(fks))

    # position from the DB itself
    with db.session_scope() as session:
        pos = portfolio.positions_frame(portfolio.transactions_frame(session))
    check("db-backed position quantity", close(pos.loc["AAPL", "quantity"], 200))
    check("db-backed avg cost", close(pos.loc["AAPL", "avg_cost"], (300 * 10 + 5) / 300))


# -- 3. headless app --------------------------------------------------------

class FakeProvider:
    name = "fake"

    def __init__(self) -> None:
        self.quotes = {
            "AAPL": Quote(symbol="AAPL", name="Apple Inc.", price=12.0, previous_close=11.0,
                          currency="USD", region="US", exchange="NMS"),
            "SHOP": Quote(symbol="SHOP", name="Shopify Inc.", price=22.0, previous_close=21.0,
                          currency="CAD", region="CA", exchange="CNQ"),
            "MSFT": Quote(symbol="MSFT", name="Microsoft Corp.", price=50.0, previous_close=49.0,
                          currency="USD", region="US", exchange="NMS"),
        }

    def get_quote(self, symbol: str) -> Quote:
        if symbol not in self.quotes:
            raise RuntimeError(f"no fake quote for {symbol}")
        return self.quotes[symbol]

    def search(self, query: str):
        return []


async def settle(pilot, n: int = 12) -> None:
    """Let background workers (quotes) finish and the UI process messages."""
    for _ in range(n):
        await pilot.pause()  # noqa: intentionally not settle()


async def test_app() -> None:
    print("headless app (textual)")
    from portfolio_manager.app import PortfolioApp

    app = PortfolioApp()
    app.provider = FakeProvider()
    # Avoid hitting the network for market session status.
    app.fetch_market_statuses = lambda ttl: None  # type: ignore[method-assign]

    async with app.run_test() as pilot:
        await settle(pilot)

        # add the symbols first (as the UI does via `a`): the info cache and
        # quotes then carry the currency that trades will be denominated in
        app.cache_symbol("AAPL")
        app.cache_symbol("SHOP")
        await settle(pilot)

        # record trades
        ok, msg = app.add_trade("AAPL", "buy", 300, 10.0, fee=5.0)
        check("buy recorded", ok, msg)
        ok, msg = app.add_trade("SHOP", "buy", 5, 20.0)
        check("second buy recorded", ok, msg)
        await settle(pilot)

        home = app.home_screen
        await settle(pilot)
        check("home shows both positions", home is not None and home.query_one("#quotes").row_count == 2)

        valuation = app.valuation()
        check("home valuation AAPL value", close(valuation.loc["AAPL", "value"], 3600))
        totals = app.currency_totals()
        check("summary groups by currency", set(totals) == {"USD", "CAD"})
        # USD total = holdings 3,600 + cash moved by the trades (-3,005 spent
        # on the AAPL buy incl. fee); buys/sells keep the cash position in sync
        check("USD total value (holdings + cash)", close(totals.get("USD", {}).get("value", 0), 595))
        check("buy moved cash", close(totals.get("USD", {}).get("cash", 0), -3005))

        # over-sell must be blocked with "not enough securities"
        ok, msg = app.add_trade("AAPL", "sell", 999, 12.0)
        check("over-sell blocked", not ok and "not enough securities" in msg, msg)
        ok, msg = app.add_trade("AAPL", "sell", 100, 12.0)
        check("valid sell recorded", ok, msg)

        valuation = app.valuation()
        check("position after sell", close(valuation.loc["AAPL", "quantity"], 200))
        day = valuation.loc["AAPL", "day_change"]
        check("day change = qty * (price - prev close)", close(day, 200 * 1.0), str(day))
        # unrealized: 200 * 12 (market) - 200 * avg cost (3005/300)
        check(
            "unrealized P/L after partial sell",
            close(valuation.loc["AAPL", "unrealized"], 200 * 12 - 200 * (3005 / 300)),
            str(valuation.loc["AAPL", "unrealized"]),
        )

        # home table columns: Chg % renamed to Day Chg %, Unrealized appended
        cols = [str(c.label.plain) for c in home.query_one("#quotes").columns.values()]
        check(
            "home headers renamed + Unrealized column",
            "Day Chg %" in cols and "Unrealized" in cols and "Chg %" not in cols,
            str(cols),
        )

        # summary bar: both currencies visible (wide), stacked (narrow)
        bar = home.query_one("#summary-bar")
        home.render_summary()
        wide = str(bar.render())
        check("summary shows currencies", "USD" in wide and "CAD" in wide, wide)
        home._narrow = True
        home.render_summary()
        check("summary stacks per currency when narrow", "\n" in str(bar.render()))
        home._narrow = False
        home.render_summary()

        # removing a stock with history is refused; empty cache entries go
        app.cache_symbol("TSLA")
        ok, msg = app.remove_stock("AAPL")
        check("remove blocked with history", not ok, msg)
        ok, msg = app.remove_stock("TSLA")
        check("remove allowed when empty", ok, msg)

        # regression: a searched-but-not-held symbol must appear on the
        # home screen (qty 0) and be tradeable, and must not affect totals
        app.cache_symbol("MSFT")
        await settle(pilot)
        home.render_rows()
        keys = list(app.home_screen.query_one("#quotes").rows.keys())
        check("cached symbol listed on home", any(str(k.value) == "MSFT" for k in keys), str(keys))
        valuation = app.valuation()
        check("cached symbol shows qty 0", "MSFT" in valuation.index and close(valuation.loc["MSFT", "quantity"], 0))
        app.set_hide_zero_holdings(True)
        keys = {str(k.value) for k in home.query_one("#quotes").rows.keys()}
        check(
            "open-only filter hides zero-qty watchlist row",
            "MSFT" not in keys and "AAPL" in keys,
            str(keys),
        )
        app.set_hide_zero_holdings(False)
        totals = app.currency_totals()
        # AAPL 200 @ 12 = 2400 USD holdings; cash = -3,005 (AAPL buy) + 1,200
        # (AAPL sell) = -1,805; MSFT (qty 0) must not add to it
        check("zero-qty excluded from totals", close(totals.get("USD", {}).get("value", -1), 595))
        ok, msg = app.add_trade("MSFT", "buy", 10, 50.0)
        check("buying a cached symbol works", ok, msg)
        check("MSFT now held", close(app.valuation().loc["MSFT", "quantity"], 10))

        # trade modal rejects over-sell in the UI too
        from portfolio_manager.screens import TradeScreen

        app.push_screen(TradeScreen("SHOP", "sell"))
        await settle(pilot)
        screen = app.screen
        screen.query_one("#trade-qty").value = "99"
        screen.query_one("#trade-price").value = "22"
        screen._submit()
        await settle(pilot)
        error_text = str(screen.query_one("#trade-error").render())
        check("modal shows not-enough error", "not enough securities" in error_text, error_text)
        app.pop_screen()
        await settle(pilot)

        ok, msg = app.add_trade("SHOP", "sell", 5, 22.0)
        check("closing sell allowed", ok, msg)
        check("SHOP now flat", close(app.valuation().loc["SHOP", "quantity"], 0.0))

        # The filter dialog must hide flat positions even though SHOP still
        # has a complete buy/sell history. Escape must preserve that filter;
        # Ctrl+R is the dedicated reset shortcut in both dialog and home.
        from portfolio_manager.screens.modals import FilterScreen

        app.push_screen(FilterScreen())
        await settle(pilot)
        filter_screen = app.screen
        check(
            "filter dialog has zero-holding toggle",
            filter_screen.query_one("#zero-toggle") is not None,
        )
        filter_screen.query_one("#zero-toggle").value = True
        await settle(pilot)
        check("zero-holding toggle updates app state", app.hide_zero_holdings)
        keys = {str(k.value) for k in home.query_one("#quotes").rows.keys()}
        check(
            "open-only filter hides closed position with history",
            "SHOP" not in keys and "AAPL" in keys and "MSFT" in keys,
            str(keys),
        )
        filter_screen.query_one("#filter-input").value = "A"
        await settle(pilot)
        await pilot.press("escape")
        await settle(pilot)
        check(
            "escape closes dialog without clearing filters",
            app.screen is home and app.hide_zero_holdings and app.filter_text == "A",
        )
        keys = {str(k.value) for k in home.query_one("#quotes").rows.keys()}
        check("escape preserves closed-position filtering", "SHOP" not in keys, str(keys))

        await pilot.press("f")
        await settle(pilot)
        check("filter dialog reopens with option enabled", isinstance(app.screen, FilterScreen))
        await pilot.press("ctrl+r")
        await settle(pilot)
        check(
            "ctrl+r clears filters from dialog",
            app.screen is home and not app.hide_zero_holdings and app.filter_text == "",
        )
        keys = {str(k.value) for k in home.query_one("#quotes").rows.keys()}
        check("dialog reset restores closed position", "SHOP" in keys, str(keys))

        app.set_hide_zero_holdings(True)
        await pilot.press("ctrl+r")
        await settle(pilot)
        check("ctrl+r clears filters from home", not app.hide_zero_holdings)

        # compact cell keeps price AND change percentage, without clutter
        from portfolio_manager.formatting import stacked_cell

        cell = str(stacked_cell(
            Quote(symbol="X", price=11.0, previous_close=10.0, currency="USD")
        ))
        check("compact cell shows change pct", "%" in cell, cell)
        check("compact cell has no qty/value clutter", "sh" not in cell and "=" not in cell, cell)

        # startup backfill fills blank regions offline from name/exchange
        from portfolio_manager import db

        with db.session_scope() as session:
            db.update_stock_info(session, "FLIN", name="Franklin FTSE India ETF", exchange="PCX")
            # stale exchange-fallback regions get overridden by name exposure
            db.update_stock_info(session, "VGK", name="Vanguard FTSEEuropean ETF",
                                 exchange="PCX", region="United States")
            # a structured country value is never overridden
            db.update_stock_info(session, "HKD", name="AMTD Digital Inc",
                                 exchange="NYQ", region="France")
        app.backfill_regions()
        with db.session_scope() as session:
            stock = db.get_stock(session, "FLIN")
            check("backfill fills blank region", stock is not None and stock.region == "India",
                  stock.region if stock else "missing")
            vgk = db.get_stock(session, "VGK")
            check("backfill overrides stale fallback", vgk is not None and vgk.region == "Europe",
                  vgk.region if vgk else "missing")
            hkd = db.get_stock(session, "HKD")
            check("backfill keeps country value", hkd is not None and hkd.region == "France",
                  hkd.region if hkd else "missing")


async def test_narrow() -> None:
    print("headless app (narrow terminal)")
    from portfolio_manager.app import PortfolioApp

    app = PortfolioApp()
    app.provider = FakeProvider()
    app.fetch_market_statuses = lambda ttl: None  # type: ignore[method-assign]

    async with app.run_test(size=(50, 20)) as pilot:
        await settle(pilot)
        app.add_trade("AAPL", "buy", 300, 10.0)
        app.add_trade("SHOP", "buy", 5, 20.0)
        await settle(pilot)
        home = app.home_screen
        check("narrow mode active", home._narrow)
        home.render_rows()  # exercises the stacked multi-line cells
        await pilot.pause()
        check(
            "narrow summary stacks currencies",
            "\n" in str(home.query_one("#summary-bar").render()),
        )


async def test_dashboard() -> None:
    print("headless app (dashboard)")
    from portfolio_manager import db
    from portfolio_manager.app import PortfolioApp
    from portfolio_manager.config import DEFAULT_TOP_HOLDINGS, TOP_HOLDINGS_KEY
    from portfolio_manager.screens import (
        DashboardScreen,
        DetailScreen,
        HomeScreen,
        RegionScreen,
    )

    app = PortfolioApp()
    app.provider = FakeProvider()
    app.fetch_market_statuses = lambda ttl: None  # type: ignore[method-assign]

    async with app.run_test() as pilot:
        await settle(pilot)
        app.add_trade("AAPL", "buy", 300, 10.0)
        app.add_trade("SHOP", "buy", 5, 20.0)
        await settle(pilot)

        # regression: trading must not stamp info_refreshed_at with empty
        # fields, or the region/name cache would stay blank for 10 days
        with db.session_scope() as session:
            shop = db.get_stock(session, "SHOP")
        check(
            "trade fills stock info (region)",
            shop is not None and shop.region == "CA",
            shop.region if shop else "missing",
        )

        def body_text() -> str:
            body = app.screen.query_one("#dashboard-body")
            return "\n".join(str(w.render()) for w in body.query(Static))

        # tab swaps home -> dashboard
        await pilot.press("tab")
        await settle(pilot)
        check("tab opens dashboard", isinstance(app.screen, DashboardScreen))

        text = body_text()
        check("dashboard shows currency totals", "USD" in text and "CAD" in text, text)
        # charts are per-currency; default is the first (CAD) - cycle to USD
        # to see AAPL's bars
        await pilot.press("c")
        await settle(pilot)
        text = body_text()
        check("dashboard shows holding bars", "AAPL" in text, text)
        check("dashboard shows region chart", "US" in text, text)

        # currency cycling re-scopes the charts
        dash = app.screen
        check("c cycles currency", dash._currency == "USD", str(dash._currency))

        # top-N is configurable and persisted
        with db.session_scope() as session:
            stored = db.get_setting(session, TOP_HOLDINGS_KEY, "")
        check("top_n defaults unset", stored == "", stored)
        await pilot.press("plus")
        await settle(pilot)
        with db.session_scope() as session:
            stored = db.get_setting(session, TOP_HOLDINGS_KEY, "")
        check("plus persists top_n", stored == str(DEFAULT_TOP_HOLDINGS + 1), stored)
        check("dashboard header shows top n", f"Top {DEFAULT_TOP_HOLDINGS + 1}" in body_text())

        # a second USD holding so up/down selection is meaningful
        app.add_trade("MSFT", "buy", 10, 50.0)
        await settle(pilot)
        dash.redisplay()

        # up/down selects a holding; enter opens its detail screen
        check("holding selected by default", dash._sel_h == 0, str(dash._sel_h))
        await pilot.press("down")
        await settle(pilot)
        check("down moves selection", dash._sel_h == 1, str(dash._sel_h))
        check("selection marked in chart", "> " in body_text())
        await pilot.press("enter")
        await settle(pilot)
        check(
            "enter opens detail for holding",
            isinstance(app.screen, DetailScreen) and app.screen.symbol == "MSFT",
            f"{type(app.screen).__name__}:{getattr(app.screen, 'symbol', '')}",
        )
        await pilot.press("escape")
        await settle(pilot)
        check("back to dashboard", isinstance(app.screen, DashboardScreen))

        # right switches to the region section; enter drills into exact holdings
        await pilot.press("right")
        await settle(pilot)
        check("section switched to regions", dash._section == "regions", dash._section)
        await pilot.press("enter")
        await settle(pilot)
        check("enter opens region screen", isinstance(app.screen, RegionScreen))
        region_screen = app.screen
        check(
            "region screen lists exact holdings (US = AAPL + MSFT)",
            region_screen.query_one("#region-quotes").row_count == 2,
            str(region_screen.query_one("#region-quotes").row_count),
        )
        await pilot.press("enter")
        await settle(pilot)
        check("region holding opens detail", isinstance(app.screen, DetailScreen))
        await pilot.press("escape")
        await settle(pilot)
        check("back to region screen", isinstance(app.screen, RegionScreen))
        await pilot.press("escape")
        await settle(pilot)
        check("back to dashboard", isinstance(app.screen, DashboardScreen))

        # vim h/l also switch sections (alongside left/right)
        await pilot.press("h")
        await settle(pilot)
        check("h switches section back", dash._section == "holdings", dash._section)
        await pilot.press("l")
        await settle(pilot)
        check("l switches section forward", dash._section == "regions", dash._section)

        # esc returns to the portfolio page
        await pilot.press("escape")
        await settle(pilot)
        check("esc returns home", isinstance(app.screen, HomeScreen))


async def test_cash() -> None:
    print("headless app (cash)")
    from portfolio_manager import db
    from portfolio_manager.app import PortfolioApp
    from portfolio_manager.screens import CashScreen

    # db-level: adjust/withdraw, zero balance deletes the row
    with db.session_scope() as session:
        check("cash starts empty", db.get_cash(session, "EUR") == 0.0)
        check("deposit returns new balance", close(db.adjust_cash(session, "EUR", 1000.0), 1000.0))
        check("withdraw adjusts down", close(db.adjust_cash(session, "EUR", -250.0), 750.0))
        db.adjust_cash(session, "EUR", -750.0)
        # other currencies may hold balances (earlier tests traded in them) -
        # only EUR must be gone once its balance hits zero
        check("zero balance deletes row", all(r.currency != "EUR" for r in db.all_cash(session)))

    app = PortfolioApp()
    app.provider = FakeProvider()
    app.fetch_market_statuses = lambda ttl: None  # type: ignore[method-assign]

    async with app.run_test() as pilot:
        await settle(pilot)

        ok, msg = app.add_cash("EUR", 500.0)
        check("add_cash ok", ok, msg)
        totals = app.currency_totals()
        check(
            "cash-only currency appears in totals",
            "EUR" in totals and close(totals["EUR"]["value"], 500.0),
            str(totals),
        )
        check("cash contributes no day change", close(totals["EUR"]["day"], 0.0))
        check("cash base equals value", close(totals["EUR"]["base"], 500.0))
        ok, msg = app.add_cash("EUR", -9999.0)
        check("over-withdrawal blocked", not ok and "not enough cash" in msg, msg)
        ok, msg = app.add_cash("1US", 100.0)
        check("invalid currency rejected", not ok, msg)

        # UI: c on home opens the cash modal, which asks for currency + amount
        await pilot.press("c")
        await settle(pilot)
        check("c opens cash modal", isinstance(app.screen, CashScreen), type(app.screen).__name__)
        screen = app.screen
        # pre-filled with one of the currencies cash already exists in
        # (earlier tests traded in USD/CAD, so this isn't necessarily EUR)
        balances = app.cash_balances()
        prefilled = screen.query_one("#cash-currency").value
        check(
            "cash modal pre-fills an existing currency",
            bool(prefilled) and prefilled in balances,
            f"{prefilled!r} not in {balances}",
        )
        screen.query_one("#cash-currency").value = "EUR"
        screen.query_one("#cash-amount").value = "250"
        screen._submit()
        await settle(pilot)
        check("modal records the deposit", close(app.cash_balances().get("EUR", 0.0), 750.0))
        check("modal closes after save", not isinstance(app.screen, CashScreen))
        totals = app.currency_totals()
        check("totals include the cash", close(totals["EUR"]["value"], 750.0), str(totals))
        check("totals track the cash portion", close(totals["EUR"]["cash"], 750.0))

        # summary bar and dashboard show the cash position
        home = app.home_screen
        home.render_summary()
        summary = str(home.query_one("#summary-bar").render())
        check("summary shows cash position", "cash 750.00" in summary, summary)

        # inline validation errors stay on the modal
        app.push_screen(CashScreen())
        await settle(pilot)
        screen = app.screen
        screen.query_one("#cash-amount").value = "abc"
        screen._submit()
        error_text = str(screen.query_one("#cash-error").render())
        check("modal shows amount error", "number" in error_text, error_text)
        screen.query_one("#cash-amount").value = "-99999"
        screen._submit()
        error_text = str(screen.query_one("#cash-error").render())
        check("modal shows over-withdrawal error", "not enough cash" in error_text, error_text)
        app.pop_screen()
        await settle(pilot)

        # cleanup so other checks see a clean slate
        ok, _ = app.add_cash("EUR", -750.0)
        check("cleanup withdrawal", ok)

        # -- trades keep the cash position in sync (from now on) ----------

        usd_before = app.cash_balances().get("USD", 0.0)
        ok, note = app.add_trade("AAPL", "buy", 10, 12.0)  # fake quote: 12 USD
        check("trade recorded", ok, note)
        check("buy spends cash", close(app.cash_balances().get("USD", 0.0), usd_before - 120.0))
        check("buy note mentions cash", "cash" in note, note)
        ok, note = app.add_trade("AAPL", "sell", 10, 12.0)
        check("sell adds proceeds", close(app.cash_balances().get("USD", 0.0), usd_before), note)

        # no retroactive updates: trades already in the history (inserted
        # directly into the DB, e.g. before this feature existed) must NOT
        # touch the cash table
        eur_before = app.cash_balances().get("EUR", 0.0)
        with db.session_scope() as session:
            db.add_transaction(session, "MSFT", "buy", 1, 50.0, currency="EUR")
        check(
            "legacy trades don't touch cash",
            close(app.cash_balances().get("EUR", 0.0), eur_before),
            str(app.cash_balances()),
        )


async def test_alert() -> None:
    print("headless app (price alerts)")
    from portfolio_manager import db
    from portfolio_manager.app import PortfolioApp
    from portfolio_manager.screens import AlertScreen, DetailScreen

    # db level: one alert per symbol (setting replaces), delete works
    with db.session_scope() as session:
        db.set_price_alert(session, "AAPL", "above", 15.0)
        db.set_price_alert(session, "AAPL", "below", 10.0)
        aapl = [a for a in db.list_price_alerts(session) if a.symbol == "AAPL"]
        check(
            "one alert per symbol (replace)",
            len(aapl) == 1 and aapl[0].direction == "below" and close(aapl[0].price, 10.0),
            str([(a.symbol, a.direction, a.price) for a in aapl]),
        )
        db.delete_price_alert(session, "AAPL")
        check("alert deleted", db.get_price_alert(session, "AAPL") is None)

    app = PortfolioApp()
    app.provider = FakeProvider()
    app.fetch_market_statuses = lambda ttl: None  # type: ignore[method-assign]

    # notifications=True: run_test disables toasts by default; the alert
    # test asserts on the notification collection.
    async with app.run_test(notifications=True) as pilot:
        await settle(pilot)

        # validation
        ok, msg = app.set_price_alert("AAPL", "sideways", 10)
        check("bad direction rejected", not ok, msg)
        ok, msg = app.set_price_alert("AAPL", "above", "abc")
        check("bad price rejected", not ok, msg)
        ok, msg = app.set_price_alert("AAPL", "above", -5)
        check("negative price rejected", not ok, msg)
        ok, msg = app.set_price_alert("AAPL", "above", 0)
        check("zero price rejected", not ok, msg)

        # not crossed: above 100 with the fake price at 12 stays armed + silent
        ok, msg = app.set_price_alert("AAPL", "above", 100.0)
        check("alert set", ok, msg)
        before = len(app._notifications)
        app.refresh_quotes(["AAPL"])
        await settle(pilot)
        check("uncrossed alert stays armed",
              app.price_alerts().get("AAPL") == ("price", "above", 100.0),
              str(app.price_alerts()))
        check("uncrossed alert silent", len(app._notifications) == before)

        # percent alerts: kind/direction must match the type
        ok, msg = app.set_price_alert("AAPL", "above", 5, kind="percent")
        check("percent rejects above/below", not ok, msg)
        ok, msg = app.set_price_alert("AAPL", "up", 5, kind="price")
        check("price rejects up/down", not ok, msg)

        # fake AAPL day change is +9.09% (12 vs prev close 11):
        # "up 50%" stays armed, "up 5%" fires, "down 5%" stays armed
        ok, msg = app.set_price_alert("AAPL", "up", 50.0, kind="percent")
        app.refresh_quotes(["AAPL"])
        await settle(pilot)
        check("uncrossed percent alert stays armed",
              app.price_alerts().get("AAPL") == ("percent", "up", 50.0),
              str(app.price_alerts()))
        ok, msg = app.set_price_alert("AAPL", "down", 5.0, kind="percent")
        app.refresh_quotes(["AAPL"])
        await settle(pilot)
        check("rising day does not fire a down alert",
              app.price_alerts().get("AAPL") == ("percent", "down", 5.0),
              str(app.price_alerts()))
        ok, msg = app.set_price_alert("AAPL", "up", 5.0, kind="percent")
        app.refresh_quotes(["AAPL"])
        await settle(pilot)
        check("crossed percent alert disarmed", "AAPL" not in app.price_alerts(),
              str(app.price_alerts()))
        notes = [n.message for n in app._notifications]
        check(
            "percent notification shown",
            any("AAPL" in s and "%" in s for s in notes),
            str(notes),
        )

        # crossed price alert: below 12.00 with the price AT 12.00 fires
        ok, msg = app.set_price_alert("AAPL", "below", 12.0)
        check("crossed alert set", ok, msg)
        app.refresh_quotes(["AAPL"])
        await settle(pilot)
        check("crossed alert disarmed", "AAPL" not in app.price_alerts(),
              str(app.price_alerts()))
        notes = [n.message for n in app._notifications]
        check(
            "alert notification shown",
            any("AAPL" in s and "alert" in s.lower() for s in notes),
            str(notes),
        )

        # detail screen: t opens the alert modal; saving arms the alert
        app.push_screen(DetailScreen("AAPL"))
        await settle(pilot)
        await pilot.press("t")
        await settle(pilot)
        check("t opens alert modal", isinstance(app.screen, AlertScreen),
              type(app.screen).__name__)
        screen = app.screen
        screen.query_one("#alert-price").value = "13"
        screen._submit()
        await settle(pilot)
        check("modal sets the alert", app.price_alerts().get("AAPL") == ("price", "above", 13.0),
              str(app.price_alerts()))
        check("modal closes after save", not isinstance(app.screen, AlertScreen))
        # the detail screen underneath shows the armed alert
        detail = next(s for s in app.screen_stack if isinstance(s, DetailScreen))
        detail_text = "\n".join(
            str(w.render()) for w in detail.query("#detail-body Static")
        )
        check("detail shows armed alert", "above 13.00" in detail_text, detail_text)

        # percent alert via the modal: switching the type swaps the
        # direction choices and saves a percent alert
        await pilot.press("t")
        await settle(pilot)
        screen = app.screen
        from textual.widgets import Select

        screen.query_one("#alert-kind", Select).value = "percent"
        await settle(pilot)  # let the Changed message swap the options
        check(
            "direction options follow kind",
            screen.query_one("#alert-direction", Select).value == "up",
            str(screen.query_one("#alert-direction", Select).value),
        )
        screen.query_one("#alert-price").value = "5"
        screen._submit()
        await settle(pilot)
        check(
            "modal sets percent alert",
            app.price_alerts().get("AAPL") == ("percent", "up", 5.0),
            str(app.price_alerts()),
        )

        # d clears the armed alert from the modal
        await pilot.press("t")
        await settle(pilot)
        screen = app.screen
        screen.action_clear()
        await settle(pilot)
        check("d clears the alert", "AAPL" not in app.price_alerts(),
              str(app.price_alerts()))

        # cleanup
        app.clear_price_alert("AAPL")
        await pilot.press("escape")
        await settle(pilot)

    # migration: a price_alerts table from before the kind column existed
    # gains the column (default 'price') and old rows stay usable
    import sqlite3

    mig_dir = tempfile.mkdtemp(prefix="sp-mig-")
    mig_path = os.path.join(mig_dir, "old.db")
    conn = sqlite3.connect(mig_path)
    conn.execute(
        "CREATE TABLE price_alerts (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "symbol VARCHAR(16), direction VARCHAR(8), price FLOAT, created_at FLOAT)"
    )
    conn.execute(
        "INSERT INTO price_alerts (symbol, direction, price, created_at) "
        "VALUES ('AAPL', 'above', 15.0, 1.0)"
    )
    conn.commit()
    conn.close()
    db.init_db(mig_path)
    with db.session_scope() as session:
        a = db.get_price_alert(session, "AAPL")
        check(
            "legacy alert migrated to kind=price",
            a is not None
            and a.kind == "price"
            and a.direction == "above"
            and close(a.price, 15.0),
            str(a),
        )


def main() -> None:
    test_position_math()
    test_regions()
    test_charts()
    test_database()
    asyncio.run(test_app())
    asyncio.run(test_narrow())
    asyncio.run(test_dashboard())
    asyncio.run(test_cash())
    asyncio.run(test_alert())
    print()
    if FAILURES:
        print(f"{len(FAILURES)} check(s) FAILED: {FAILURES}")
        sys.exit(1)
    print("all checks passed")


if __name__ == "__main__":
    main()