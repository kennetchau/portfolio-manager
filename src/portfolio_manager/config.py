"""App-wide configuration constants (timing, layout thresholds, sort modes).

Kept separate from app.py so screens can use them without importing the
App class (clean dependency direction: config <- screens <- app).
"""

from __future__ import annotations

QUOTE_TTL = 120.0  # seconds before a cached quote is considered stale
POLL_INTERVAL = 15.0  # seconds between auto-refreshes
NARROW_WIDTH = 70  # below this terminal width, use the compact layout
COMPACT_HEIGHT = 16  # below this terminal height, modals drop their chrome
INFO_TTL = 10 * 24 * 3600  # stock info cache: re-fetch after 10 days

# Sort options offered by the sort picker (key -> label).
SORT_OPTIONS = (
    ("default", "Portfolio order"),
    ("symbol_asc", "Symbol A - Z"),
    ("symbol_desc", "Symbol Z - A"),
    ("change_desc", "Change %: high to low"),
    ("change_asc", "Change %: low to high"),
    ("value_desc", "Value: high to low (grouped by currency)"),
    ("value_asc", "Value: low to high (grouped by currency)"),
)
SORT_LABELS = {
    "default": "portfolio",
    "symbol_asc": "sym a-z",
    "symbol_desc": "sym z-a",
    "change_desc": "chg% hi-lo",
    "change_asc": "chg% lo-hi",
    "value_desc": "val hi-lo",
    "value_asc": "val lo-hi",
}

# Dashboard: how many holdings the top-holdings chart shows (persisted in
# the settings table under TOP_HOLDINGS_KEY; user-adjustable with +/-).
TOP_HOLDINGS_KEY = "top_holdings"
DEFAULT_TOP_HOLDINGS = 10
TOP_HOLDINGS_MIN = 1
TOP_HOLDINGS_MAX = 50