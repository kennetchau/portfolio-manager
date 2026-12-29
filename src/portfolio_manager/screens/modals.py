"""Small modal helpers: Add (search), Sort picker, Filter."""

from __future__ import annotations

from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Checkbox, DataTable, Input, Label

from portfolio_manager.config import SORT_LABELS, SORT_OPTIONS
from portfolio_manager.providers import SearchResult
from portfolio_manager.screens._compact import CompactMixin
from portfolio_manager.widgets import VimDataTable


class AddScreen(CompactMixin, ModalScreen):
    """Type a symbol (or company keyword); cache it in the stocks table."""

    BINDINGS = [Binding("escape", "cancel", "Cancel", priority=True)]

    def compose(self) -> ComposeResult:
        with Vertical(id="add-container"):
            yield Label("Add stock - type a symbol or company name:")
            yield Input(placeholder="e.g. AAPL or Apple")
            yield VimDataTable(id="results", cursor_type="row")
            yield Label("[dim]up/down or j/k + enter (or click): add | esc: cancel[/dim]", id="add-hint")

    def on_mount(self) -> None:
        self._apply_compact()
        self.query_one(Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        query = event.value.strip()
        if not query:
            return
        table = self.query_one("#results", DataTable)
        table.clear(columns=["Symbol", "Name"])
        table.add_columns("Symbol", "Name")
        self.fetch_search(query)

    def on_fetch_search_results(self, results: list[SearchResult]) -> None:
        table = self.query_one("#results", DataTable)
        table.clear()
        if not results:
            table.add_row("(no matches)", "")
            return
        for hit in results:
            table.add_row(hit.symbol, f"{hit.name} ({hit.exchange})" if hit.exchange else hit.name, key=hit.symbol)
        table.focus()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        symbol = str(event.row_key.value)
        if symbol == "(no matches)":
            return
        # Cache the symbol; it appears on the home screen right away.
        self.app.cache_symbol(symbol)
        self.app.notify(f"{symbol} added - select it and press b to buy")
        self.app.pop_screen()

    def action_cancel(self) -> None:
        self.app.pop_screen()

    @work(thread=True)
    def fetch_search(self, query: str) -> None:
        results = self.app.provider.search(query)
        self.app.call_from_thread(self.on_fetch_search_results, results)


class SortScreen(CompactMixin, ModalScreen):
    """Pick which column/order to sort the positions by."""

    BINDINGS = [Binding("escape", "cancel", "Cancel", priority=True)]

    def compose(self) -> ComposeResult:
        with Vertical(id="sort-container"):
            yield Label("Sort positions by:")
            yield VimDataTable(id="sort-options", cursor_type="row")
            yield Label("[dim]up/down or j/k + enter (or click): select | esc: cancel[/dim]", id="sort-hint")

    def on_mount(self) -> None:
        self._apply_compact()
        table = self.query_one("#sort-options", DataTable)
        table.add_columns("Sort by")
        for mode, label in SORT_OPTIONS:
            marker = "* " if mode == self.app.sort_mode else "   "
            table.add_row(f"{marker}{label}", key=mode)
        try:
            row = [m for m, _ in SORT_OPTIONS].index(self.app.sort_mode)
            table.move_cursor(row=row)
        except ValueError:
            pass
        table.focus()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        mode = str(event.row_key.value)
        if mode in SORT_LABELS:
            self.app.sort_mode = mode
            self.app.home_screen.render_rows()
        self.app.pop_screen()

    def action_cancel(self) -> None:
        self.app.pop_screen()


class FilterScreen(CompactMixin, ModalScreen):
    """Quick filter: the positions narrow as you type (symbol match).

    Company-name matching is an optional sub-feature: toggle the checkbox
    (click, or Tab from the input then Space).
    """

    BINDINGS = [Binding("escape", "cancel", "Cancel", priority=True)]

    def compose(self) -> ComposeResult:
        with Vertical(id="filter-container"):
            yield Label(id="filter-mode")
            yield Input(id="filter-input", placeholder="e.g. G")
            yield Checkbox("Match company names too", id="name-toggle")
            yield Label(
                "[dim]typing filters live | enter: keep | esc: clear | "
                "tab: move focus to checkbox, space toggles[/dim]",
                id="filter-hint",
            )

    def on_mount(self) -> None:
        self._apply_compact()
        inp = self.query_one("#filter-input", Input)
        inp.value = self.app.filter_text
        self.query_one("#name-toggle", Checkbox).value = self.app.filter_by_name
        self._update_mode_label()
        inp.focus()

    def _update_mode_label(self) -> None:
        mode = "symbol + company names" if self.app.filter_by_name else "symbol only"
        self.query_one("#filter-mode", Label).update(f"Filtering by: [b]{mode}[/b]")

    def on_input_changed(self, event: Input.Changed) -> None:
        self.app.set_filter(event.value)

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        self.app.filter_by_name = bool(event.value)
        self._update_mode_label()
        # re-apply current filter text so the list updates immediately
        self.app.set_filter(self.query_one("#filter-input", Input).value)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.app.pop_screen()  # keep the filter applied

    def action_cancel(self) -> None:
        self.app.set_filter("")
        self.app.pop_screen()