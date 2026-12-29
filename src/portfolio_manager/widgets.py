"""Shared custom widgets."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.reactive import Reactive
from textual.strip import Strip
from textual.widgets import DataTable, Header, Select
from textual.widgets._select import SelectCurrent, SelectOverlay


class AppHeader(Header):
    """Header whose icon glyph is covered by common fonts.

    Textual's default header icon (U+2B58) is missing from many fonts (e.g.
    DejaVu), so it renders as a tofu box in screenshots and on systems
    without that glyph. U+25CB (white circle) looks the same and is
    ubiquitous.
    """

    icon = Reactive("○")


class VimSelectOverlay(SelectOverlay):
    """Select dropdown that also navigates with j/k (vim keys).

    Textual 8.x OptionList only binds up/down; the overlay's type-to-search
    ``_on_key`` swallows every other printable key (with ``event.stop()``),
    so screen-level j/k bindings never see them either. Priority bindings on
    the focused widget itself are checked before that handler runs and are
    exempt from the consumed-key filter, so they are the only way in.
    """

    BINDINGS = [
        Binding("j", "cursor_down", "", priority=True, show=False),
        Binding("k", "cursor_up", "", priority=True, show=False),
    ]


class VimSelect(Select):
    """Select whose dropdown overlay accepts j/k in addition to up/down."""

    def compose(self) -> ComposeResult:
        yield SelectCurrent(self.prompt)
        yield VimSelectOverlay(type_to_search=self._type_to_search).data_bind(
            compact=Select.compact
        )


class VimDataTable(DataTable):
    """DataTable that also moves the cursor with j/k (vim keys).

    The home/region screens bind j/k at screen level, but DataTables inside
    modal screens (sort picker, add-results) had no vim navigation because
    Textual's DataTable only binds up/down. Binding on the widget keeps the
    behaviour consistent everywhere; screens with their own j/k bindings are
    unaffected (the widget binding simply wins, same action).
    """

    BINDINGS = [
        Binding("j", "cursor_down", "", show=False),
        Binding("k", "cursor_up", "", show=False),
    ]


class PositionsTable(VimDataTable):
    """DataTable with a frozen header row, tolerant of empty tables.

    textual 8.2.8 crashes when a table with fixed_rows >= 1 renders while
    empty (KeyError on the missing fixed row key), e.g. right after clear()
    when the portfolio is empty. Guard render_line so a missing fixed row is
    simply skipped. (Inherited from the reference stock-tracker.)
    """

    def render_line(self, y: int) -> Strip:
        if 0 <= self.row_count < self.fixed_rows:
            scroll_x, scroll_y = self.scroll_offset
            header_offset = self.header_height if self.show_header else 0
            if y >= header_offset:
                y += scroll_y
            return self._render_line(y, scroll_x, scroll_x + self.size.width, self.rich_style)
        return super().render_line(y)