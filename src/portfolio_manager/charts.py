"""Minimal horizontal bar charts rendered as Rich Text.

Textual ships no chart widget; block-character bars keep the CLI feel and
avoid an extra dependency. Pure functions only, so they are unit-testable.
"""

from __future__ import annotations

from rich.text import Text

from portfolio_manager.formatting import fmt_money

BAR_CHAR = "█"


def render_bar_chart(
    rows: list[tuple[str, float]],
    width: int = 60,
    label_width: int = 12,
    value_width: int = 14,
    style: str = "cyan",
    selected: int | None = None,
) -> Text:
    """Render (label, value) pairs as horizontal bars, longest = full width.

    Values are assumed non-negative; the largest value gets `scale` blocks
    and everything else is proportional. Labels are truncated with an
    ellipsis. When `selected` is set, that row is marked with a "> " cursor
    and its label is bolded (dashboard selection).
    """
    text = Text()
    if not rows:
        text.append("(no data)", style="dim")
        return text
    max_value = max(value for _, value in rows)
    # Always reserve the 2-char selection-marker column (blank when the row
    # is not selected) so EVERY full-length bar row fits within `width` and
    # its value never wraps. Floor is 0: at degenerate widths the bar
    # collapses but the row must still fit.
    marker_w = 2
    scale = max(0, width - label_width - value_width - marker_w - 2)
    for i, (label, value) in enumerate(rows):
        is_sel = selected == i
        text.append("> " if is_sel else "  ", style="bold yellow" if is_sel else "")
        shown = label if len(label) <= label_width else label[: label_width - 1] + "…"
        bar_len = int(round(value / max_value * scale)) if max_value > 0 and value > 0 else 0
        text.append(f"{shown:<{label_width}} ", style="bold" if is_sel else "")
        text.append(BAR_CHAR * bar_len, style=style)
        text.append(f" {fmt_money(value):>{value_width}}")
        text.append("\n")
    return text