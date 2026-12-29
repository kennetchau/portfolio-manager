"""AlertScreen: set / clear a one-shot price or daily-% alert for a symbol."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, Label, Select, Static

from portfolio_manager.formatting import fmt_price
from portfolio_manager.screens._compact import CompactMixin
from portfolio_manager.widgets import VimSelect

# Alert types and their direction choices: (label, value) tuples.
KINDS = [("price level", "price"), ("daily change %", "percent")]
DIRECTIONS_PRICE = [
    ("goes ABOVE the target", "above"),
    ("goes BELOW the target", "below"),
]
DIRECTIONS_PERCENT = [
    ("is UP by at least", "up"),
    ("is DOWN by at least", "down"),
]


def _directions(kind: str) -> list[tuple[str, str]]:
    return DIRECTIONS_PRICE if kind == "price" else DIRECTIONS_PERCENT


class AlertScreen(CompactMixin, ModalScreen):
    """Arm a one-shot alert: when a fetched quote reaches the target the
    app notifies and the alert disarms itself. Two kinds:

    - price: fires when the price goes above/below an absolute target
    - percent: fires when the day change is up/down by at least X%

    One alert per symbol; setting a new one replaces the existing.
    """

    BINDINGS = [
        Binding("escape", "cancel", "Cancel", priority=True),
        Binding("d", "clear", "Clear", show=False),
    ]

    def __init__(self, symbol: str) -> None:
        super().__init__()
        self.symbol = symbol

    def compose(self) -> ComposeResult:
        # Initial state comes from any armed alert for this symbol (the
        # selects are built with the matching options so no dynamic fixup
        # is needed before the user interacts).
        existing = self.app.price_alerts().get(self.symbol)
        kind = existing[0] if existing else "price"
        direction = existing[1] if existing else _directions(kind)[0][1]
        self._options_kind = kind  # kind the direction options were built for
        with Vertical(id="alert-container"):
            yield Label("", id="alert-title")
            yield Static("", id="alert-current")
            yield Label("Alert type")
            yield VimSelect(KINDS, id="alert-kind", value=kind)
            yield Label("Notify me when the price")
            yield VimSelect(_directions(kind), id="alert-direction", value=direction)
            yield Label(
                "Target price" if kind == "price" else "Target % (e.g. 5 = 5%)",
                id="alert-target-label",
            )
            yield Input(
                id="alert-price",
                placeholder="e.g. 25.00" if kind == "price" else "e.g. 5",
            )
            yield Static("", id="alert-error")
            yield Label(
                "[dim]enter: save | d: clear alert | esc: cancel[/dim]",
                id="alert-hint",
            )

    def on_mount(self) -> None:
        self._apply_compact()
        self.query_one("#alert-title", Label).update(
            f"[b]Price alert - {self.symbol}[/b]"
        )
        quote = self.app.quotes.get(self.symbol)
        lines = []
        if quote is not None and quote.price is not None:
            lines.append(f"[dim]current price: {fmt_price(quote.price)}[/dim]")
            if quote.change_pct is not None:
                lines.append(f"[dim]day change: {quote.change_pct:+.2f}%[/dim]")
        existing = self.app.price_alerts().get(self.symbol)
        if existing:
            kind, direction, target = existing
            unit = "%" if kind == "percent" else ""
            lines.append(f"[dim]armed: {direction} {fmt_price(target)}{unit}[/dim]")
            self.query_one("#alert-price", Input).value = f"{target:g}"
        else:
            lines.append("[dim]no alert armed[/dim]")
            if quote is not None and quote.price is not None:
                # convenience: start from the current price
                self.query_one("#alert-price", Input).value = f"{quote.price:.2f}"
        self.query_one("#alert-current", Static).update("\n".join(lines) + "\n")
        self.query_one("#alert-price", Input).focus()

    def on_select_changed(self, event: Select.Changed) -> None:
        """Switching the alert type swaps the direction choices and the
        target field's label/placeholder."""
        if event.select.id != "alert-kind":
            return
        kind = str(event.select.value)
        if kind == getattr(self, "_options_kind", None):
            # The mount-time initial value posts a Changed too; the options
            # already match, and rebuilding would reset the direction select
            # to blank (allow_blank defaults to True).
            return
        self._options_kind = kind
        direction = self.query_one("#alert-direction", Select)
        options = _directions(kind)
        direction.set_options(options)
        direction.value = options[0][1]  # set_options leaves it blank
        self.query_one("#alert-target-label", Label).update(
            "Target price" if kind == "price" else "Target % (e.g. 5 = 5%)"
        )
        self.query_one("#alert-price", Input).placeholder = (
            "e.g. 25.00" if kind == "price" else "e.g. 5"
        )

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "alert-price":
            self._submit()

    def _error(self, message: str) -> None:
        self.query_one("#alert-error", Static).update(f"[red]{message}[/red]")

    def _submit(self) -> None:
        self.query_one("#alert-error", Static).update("")
        kind = str(self.query_one("#alert-kind", Select).value)
        direction = str(self.query_one("#alert-direction", Select).value)
        price = self.query_one("#alert-price", Input).value.strip()
        ok, message = self.app.set_price_alert(
            self.symbol, direction, price, kind=kind
        )
        if not ok:
            return self._error(message)
        target = float(price.replace(",", ""))
        unit = "%" if kind == "percent" else ""
        self.app.notify(
            f"alert set: {self.symbol} {direction} {fmt_price(target)}{unit} "
            f"(fires on next price update)"
        )
        self._refresh_detail()
        self.app.pop_screen()

    def action_clear(self) -> None:
        if self.symbol not in self.app.price_alerts():
            return self._error("no alert armed for this symbol")
        self.app.clear_price_alert(self.symbol)
        self.app.notify(f"alert cleared for {self.symbol}")
        self._refresh_detail()
        self.app.pop_screen()

    def _refresh_detail(self) -> None:
        """Keep an open detail screen for this symbol in sync."""
        from portfolio_manager.screens.detail import DetailScreen  # cycle guard

        for screen in self.app.screen_stack:
            if isinstance(screen, DetailScreen) and screen.symbol == self.symbol:
                screen.redisplay()

    def action_cancel(self) -> None:
        self.app.pop_screen()