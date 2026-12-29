"""Regenerate the README screenshots in docs/screenshots/.

Runs the real app headlessly against a deterministic fake provider (no
network, no real holdings) in a throwaway config dir, captures each screen
as SVG via Textual, and converts to PNG with cairosvg when available
(the SVG is kept too; PNG is what the README references).

Usage:  python scripts/make_screenshots.py [output-dir]
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path

# Isolate the database before importing the app (never touch a real db).
os.environ.setdefault(
    "PORTFOLIO_MANAGER_CONFIG", tempfile.mkdtemp(prefix="portfolio-manager-shots-")
)

from portfolio_manager.app import PortfolioApp  # noqa: E402
from portfolio_manager.providers import Quote  # noqa: E402
from portfolio_manager.regions import guess_region  # noqa: E402
from portfolio_manager.screens import (  # noqa: E402
    DashboardScreen,
    DetailScreen,
    RegionScreen,
)

SIZE = (120, 32)  # terminal size in cells for the captures

# Deterministic demo portfolio: two currencies, several regions.
# Deliberately FICTIONAL companies/ETFs - screenshots must not resemble
# any real user's holdings.
QUOTES = {
    "ACME": ("Acme Industrial Corp", 142.30, 145.10, "USD", "NMS"),
    "ZEPH": ("Zeph Media Group", 58.75, 57.90, "USD", "NMS"),
    "EURO": ("EuroZone Europe ETF", 74.85, 75.10, "USD", "PCX"),
    "PACI": ("Pacifica Pacific Rim ETF", 46.60, 46.95, "USD", "PCX"),
    "BRTL": ("Boreal Timber Co.", 31.20, 31.55, "CAD", "TOR"),
}
TRADES = [
    ("ACME", "buy", 500, 142.30),
    ("ZEPH", "buy", 250, 58.75),
    ("EURO", "buy", 200, 74.85),
    ("PACI", "buy", 200, 46.60),
    ("BRTL", "buy", 800, 31.20),
]


class FakeProvider:
    """Offline stand-in for YFinanceProvider with fixed demo data."""

    def get_quote(self, symbol: str) -> Quote:
        if symbol not in QUOTES:
            raise RuntimeError(f"no data for {symbol}")
        name, price, prev, currency, exchange = QUOTES[symbol]
        return Quote(
            symbol=symbol,
            name=name,
            price=price,
            previous_close=prev,
            currency=currency,
            region=guess_region(name=name, exchange=exchange),
            exchange=exchange,
            provider="demo",
        )

    def search(self, query: str):  # pragma: no cover - unused in shots
        return []


async def settle(pilot) -> None:
    for _ in range(40):
        await pilot.pause()


def _mono_family() -> str:
    """A monospace family actually installed on this machine.

    Rich's SVG export template hardcodes "Fira Code, monospace"; cairosvg
    does not honour the fallback list, so on machines without Fira Code the
    box-drawing glyphs (bars, arrows) render as tofu. Swap in the local
    monospace family for the conversion copy.
    """
    import subprocess

    try:
        out = subprocess.run(
            ["fc-match", "monospace", "--format", "%{family[0]}"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        family = out.stdout.strip()
        if family:
            return family
    except Exception:
        pass
    return "monospace"


def save(app, out_dir: Path, name: str) -> None:
    svg = app.export_screenshot()
    (out_dir / f"{name}.svg").write_text(svg, encoding="utf-8")
    try:
        import cairosvg

        png_svg = svg.replace("Fira Code, monospace", f"{_mono_family()}, monospace")
        cairosvg.svg2png(
            bytestring=png_svg.encode("utf-8"),
            write_to=str(out_dir / f"{name}.png"),
            scale=2,
        )
        print(f"  {name}.png + .svg")
    except Exception as exc:  # pragma: no cover - optional dependency
        print(f"  {name}.svg only (cairosvg unavailable: {exc})")


async def capture(out_dir: Path) -> None:
    app = PortfolioApp()
    app.provider = FakeProvider()
    app.fetch_market_statuses = lambda ttl: None  # type: ignore[method-assign]
    from portfolio_manager.markets import MarketStatus

    app.market_statuses = [
        MarketStatus(exchange="NYSE", state="OPEN"),
        MarketStatus(exchange="TSX", state="OPEN"),
    ]

    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        for symbol, side, qty, price in TRADES:
            app.add_trade(symbol, side, qty, price)
        await settle(pilot)

        save(app, out_dir, "home")

        app.push_screen(DetailScreen("ACME"))
        await settle(pilot)
        save(app, out_dir, "detail")
        app.pop_screen()

        app.push_screen(DashboardScreen())
        await settle(pilot)
        await pilot.press("c")  # chart currency -> USD (more holdings shown)
        await settle(pilot)
        save(app, out_dir, "dashboard")
        await pilot.press("right")  # region section, row selected
        await settle(pilot)
        save(app, out_dir, "dashboard-regions")

        app.push_screen(RegionScreen("United States", "USD"))
        await settle(pilot)
        save(app, out_dir, "region")


def main() -> None:
    out_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("docs/screenshots")
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"screenshots -> {out_dir}")
    asyncio.run(capture(out_dir))
    # sanity: nothing personal ever lands in the output
    for f in out_dir.iterdir():
        text = f.read_text(encoding="utf-8", errors="ignore")
        assert "/home/" not in text and "ken@" not in text, f"personal data in {f}"
    print("done")


if __name__ == "__main__":
    main()