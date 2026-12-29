"""TradeScreen: record a buy or sell for one symbol."""

from __future__ import annotations

from datetime import datetime

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, Label, Static

from portfolio_manager import portfolio
from portfolio_manager.formatting import fmt_price, fmt_qty
from portfolio_manager.screens._compact import CompactMixin

# Fields of the trade form, in focus order (enter moves to the next;
# submitting the last one saves).
TRADE_FIELDS = ("trade-qty", "trade-price", "trade-currency", "trade-fee", "trade-when", "trade-note")

DATETIME_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d")


class TradeScreen(CompactMixin, ModalScreen):
    """Record a buy or sell for one symbol.

    Sells larger than the current position are rejected with a
    "not enough securities" error (the trade is not recorded).
    """

    BINDINGS = [Binding("escape", "cancel", "Cancel", priority=True)]

    def __init__(self, symbol: str, side: str) -> None:
        super().__init__()
        self.symbol = symbol
        self.side = side

    def compose(self) -> ComposeResult:
        with Vertical(id="trade-container"):
            yield Label("", id="trade-title")
            yield Label("", id="trade-position")
            yield Label("Quantity")
            yield Input(id="trade-qty", placeholder="e.g. 100")
            yield Label("Price per share")
            yield Input(id="trade-price")
            yield Label("Currency")
            yield Input(id="trade-currency", placeholder="e.g. USD")
            yield Label("Commission / fee (optional)")
            yield Input(id="trade-fee", placeholder="0")
            yield Label("Date & time  (YYYY-MM-DD HH:MM)")
            yield Input(id="trade-when")
            yield Label("Note (optional)")
            yield Input(id="trade-note")
            yield Static("", id="trade-error")
            yield Label(
                "[dim]enter: next field (save on last) | esc: cancel[/dim]",
                id="trade-hint",
            )

    def on_mount(self) -> None:
        self._apply_compact()
        self.query_one("#trade-title", Label).update(
            f"[b]{self.side.upper()} {self.symbol}[/b]"
        )
        positions = self.app.positions()
        held = portfolio.position_quantity(positions, self.symbol)
        if abs(held) > portfolio.EPSILON:
            row = positions.loc[self.symbol]
            self.query_one("#trade-position", Label).update(
                f"[dim]holding {fmt_qty(held)} @ avg {fmt_price(row['avg_cost'])}[/dim]"
            )
        quote = self.app.quotes.get(self.symbol)
        if quote is not None and quote.price is not None:
            self.query_one("#trade-price", Input).value = f"{quote.price:.2f}"
        # Currency: live quote first, then the stocks info cache. It decides
        # which cash balance the trade moves, so it is shown explicitly.
        currency = (quote.currency if quote is not None else "") or self.app.stock_currency(self.symbol)
        if currency:
            self.query_one("#trade-currency", Input).value = currency
        self.query_one("#trade-when", Input).value = datetime.now().strftime("%Y-%m-%d %H:%M")
        self.query_one("#trade-qty", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        field_id = event.input.id
        if field_id in TRADE_FIELDS[:-1]:
            # Move focus to the next field.
            next_id = TRADE_FIELDS[TRADE_FIELDS.index(field_id) + 1]
            self.query_one(f"#{next_id}", Input).focus()
        else:
            self._submit()

    def _error(self, message: str) -> None:
        self.query_one("#trade-error", Static).update(f"[red]{message}[/red]")

    def _submit(self) -> None:
        """Validate the form and record the trade; errors stay inline."""
        self.query_one("#trade-error", Static).update("")
        qty_text = self.query_one("#trade-qty", Input).value.strip().replace(",", "")
        price_text = self.query_one("#trade-price", Input).value.strip().replace(",", "")
        currency = self.query_one("#trade-currency", Input).value.strip()
        fee_text = self.query_one("#trade-fee", Input).value.strip().replace(",", "") or "0"
        when_text = self.query_one("#trade-when", Input).value.strip()
        note = self.query_one("#trade-note", Input).value.strip()

        try:
            quantity = float(qty_text)
        except ValueError:
            return self._error("quantity must be a number")
        if quantity <= 0:
            return self._error("quantity must be greater than zero")
        try:
            price = float(price_text)
        except ValueError:
            return self._error("price must be a number")
        if price < 0:
            return self._error("price cannot be negative")
        try:
            fee = float(fee_text)
        except ValueError:
            return self._error("fee must be a number")
        if fee < 0:
            return self._error("fee cannot be negative")
        executed_at = None
        for fmt in DATETIME_FORMATS:
            try:
                executed_at = datetime.strptime(when_text, fmt)
                break
            except ValueError:
                continue
        if executed_at is None:
            return self._error("date/time must be YYYY-MM-DD HH:MM")

        ok, message = self.app.add_trade(
            self.symbol, self.side, quantity, price,
            fee=fee, note=note, executed_at=executed_at,
            currency=currency or None,
        )
        if not ok:
            return self._error(message)
        confirmation = (
            f"recorded {self.side} {fmt_qty(quantity)} {self.symbol} @ {fmt_price(price)}"
        )
        if message:  # cash impact note (or "cash not updated")
            confirmation += f" | {message}"
        self.app.notify(confirmation)
        if self.app.home_screen is not None:
            self.app.home_screen.render_rows()
        self.app.pop_screen()

    def action_cancel(self) -> None:
        self.app.pop_screen()