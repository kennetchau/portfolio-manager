"""Shared custom widgets."""

from __future__ import annotations

from textual.reactive import Reactive
from textual.strip import Strip
from textual.widgets import DataTable, Header


class AppHeader(Header):
    """Header whose icon glyph is covered by common fonts.

    Textual's default header icon (U+2B58) is missing from many fonts (e.g.
    DejaVu), so it renders as a tofu box in screenshots and on systems
    without that glyph. U+25CB (white circle) looks the same and is
    ubiquitous.
    """

    icon = Reactive("○")


class PositionsTable(DataTable):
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