"""Shared modal-screen behaviour."""

from __future__ import annotations

from textual import events

from portfolio_manager.config import COMPACT_HEIGHT


class CompactMixin:
    """Drop modal chrome (hints, margins) on short screens so everything fits."""

    def on_resize(self, event: events.Resize) -> None:
        self._apply_compact(event.size.height)

    def _apply_compact(self, height: int | None = None) -> None:
        height = self.app.size.height if height is None else height
        if height < COMPACT_HEIGHT:
            self.add_class("compact")
        else:
            self.remove_class("compact")