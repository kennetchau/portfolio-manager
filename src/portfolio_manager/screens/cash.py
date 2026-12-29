"""CashScreen: record a real-cash deposit or withdrawal per currency."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, Label, Static

from portfolio_manager.formatting import fmt_price
from portfolio_manager.screens._compact import CompactMixin

# Fields of the cash form, in focus order (enter moves to the next;
# submitting the last one saves).
CASH_FIELDS = ("cash-currency", "cash-amount")


class CashScreen(CompactMixin, ModalScreen):
    """Ask for a currency and an amount, then adjust that cash balance.

    A negative amount withdraws; a withdrawal that would take the balance
    below zero is rejected with an inline error.
    """

    BINDINGS = [Binding("escape", "cancel", "Cancel", priority=True)]

    def compose(self) -> ComposeResult:
        with Vertical(id="cash-container"):
            yield Label("[b]Cash[/b]", id="cash-title")
            yield Static("", id="cash-balances")
            yield Label("Currency")
            yield Input(id="cash-currency", placeholder="e.g. USD")
            yield Label("Amount  (negative to withdraw)")
            yield Input(id="cash-amount", placeholder="e.g. 1000")
            yield Static("", id="cash-error")
            yield Label(
                "[dim]enter: next field (save on last) | esc: cancel[/dim]",
                id="cash-hint",
            )

    def on_mount(self) -> None:
        self._apply_compact()
        balances = self.app.cash_balances()
        if balances:
            lines = [
                f"[dim]{currency}: {fmt_price(amount)}[/dim]"
                for currency, amount in sorted(balances.items())
            ]
            self.query_one("#cash-balances", Static).update(
                "\n".join(lines) + "\n"
            )
        else:
            self.query_one("#cash-balances", Static).update(
                "[dim]no cash recorded yet[/dim]\n"
            )
        # Pre-fill the currency: an existing cash currency if there is one,
        # otherwise a currency the portfolio already trades in.
        currency = ""
        if balances:
            currency = sorted(balances)[0]
        else:
            for code in sorted(self.app.currency_totals()):
                if code != "?":
                    currency = code
                    break
        if currency:
            self.query_one("#cash-currency", Input).value = currency
        self.query_one("#cash-currency", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        field_id = event.input.id
        if field_id in CASH_FIELDS[:-1]:
            next_id = CASH_FIELDS[CASH_FIELDS.index(field_id) + 1]
            self.query_one(f"#{next_id}", Input).focus()
        else:
            self._submit()

    def _error(self, message: str) -> None:
        self.query_one("#cash-error", Static).update(f"[red]{message}[/red]")

    def _submit(self) -> None:
        """Validate the form and record the cash change; errors stay inline."""
        self.query_one("#cash-error", Static).update("")
        currency = self.query_one("#cash-currency", Input).value.strip()
        amount_text = self.query_one("#cash-amount", Input).value.strip().replace(",", "")

        try:
            amount = float(amount_text)
        except ValueError:
            return self._error("amount must be a number")
        if amount == 0:
            return self._error("amount cannot be zero")

        ok, message = self.app.add_cash(currency, amount)
        if not ok:
            return self._error(message)
        verb = "added" if amount > 0 else "withdrew"
        balance = self.app.cash_balances().get(currency.strip().upper(), 0.0)
        self.app.notify(
            f"{verb} {fmt_price(abs(amount))} {currency.strip().upper()} "
            f"(balance {fmt_price(balance)})"
        )
        if self.app.home_screen is not None:
            self.app.home_screen.render_rows()
        self.app.pop_screen()

    def action_cancel(self) -> None:
        self.app.pop_screen()