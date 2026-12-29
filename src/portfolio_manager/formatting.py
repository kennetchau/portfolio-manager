"""Display formatting helpers shared by the app and all screens.

Pure functions only (no textual/app state), so they are trivially testable
and usable from anywhere.
"""

from __future__ import annotations

import math

from rich.text import Text

from portfolio_manager.providers import Quote


def fmt_price(value: float | None) -> str:
    return "-" if value is None else f"{value:,.2f}"


def fmt_qty(qty: float) -> str:
    if abs(qty - round(qty)) < 1e-9:
        return f"{int(round(qty)):,}"
    return f"{qty:,.4f}".rstrip("0").rstrip(".")


def fmt_change(quote: Quote) -> str:
    """Per-share change vs previous close, with percentage."""
    change = quote.change
    pct = quote.change_pct
    if change is None:
        return "-"
    sign = "+" if change >= 0 else ""
    pct_part = f" ({sign}{pct:.2f}%)" if pct is not None else ""
    return f"{sign}{change:,.2f}{pct_part}"


def fmt_money(value: float | None, currency: str = "") -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "-"
    return f"{value:,.2f}{' ' + currency if currency else ''}"


def signed(value: float | None) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "-"
    return f"{value:+,.2f}"


def fmt_big(value: int | None) -> str:
    if value is None:
        return "-"
    for unit, div in (("T", 1e12), ("B", 1e9), ("M", 1e6), ("K", 1e3)):
        if abs(value) >= div:
            return f"{value / div:.2f}{unit}"
    return str(value)


def change_style(quote: Quote) -> str:
    """Color style for a quote's change (green/red/dim)."""
    return style_for_change(quote.change)


def style_for_change(change: float | None) -> str:
    if change is None:
        return "dim"
    return "green" if change >= 0 else "red"


def stacked_cell(quote: Quote) -> Text:
    """Compact-mode cell: price on top, change (+%) underneath."""
    cell = Text()
    label = fmt_price(quote.price)
    if quote.currency and quote.price is not None:
        label += f" {quote.currency}"
    cell.append(label, style="bold")
    cell.append("\n")
    cell.append(fmt_change(quote), style=change_style(quote))
    return cell