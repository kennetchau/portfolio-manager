"""Best-effort region identification for a security.

Layered approach (first match wins):

1. Yahoo's structured ``country`` field - reliable when present (stocks),
   usually missing for ETFs/funds.
2. Keyword scan of the display name - catches exposure funds the structured
   field doesn't cover ("Franklin FTSE India ETF" -> India, "VanEck Vietnam
   ETF" -> Vietnam, "Vanguard FTSEEuropean ETF" -> Europe). Keywords match
   as substrings because Yahoo truncates names at ~32 characters and can
   glue words together ("FTSEEuropean"). "ex-<place>" phrases are stripped
   first so "MSCI Pacific Ex-Japan" is NOT labelled Japan (it matches the
   "pacific" keyword instead).
3. Exchange code -> listing country as the final default (TOR -> Canada,
   PCX/NYQ/... -> United States).

Region is display metadata only - no math depends on it.

The keyword and exchange lists live in ``regions.json`` (packaged next to
this module) so they can be maintained without touching code. If the file
is missing or malformed, identification degrades gracefully to "" rather
than breaking the app.
"""

from __future__ import annotations

import json
import re
from importlib import resources

# Ordered keyword -> region. More specific exposures first (order = priority).
NAME_KEYWORDS: list[tuple[str, str]] = []
# Listing exchange code -> country.
EXCHANGE_REGIONS: dict[str, str] = {}


def _load_data() -> None:
    global NAME_KEYWORDS, EXCHANGE_REGIONS
    try:
        raw = json.loads(
            resources.files("portfolio_manager").joinpath("regions.json").read_text("utf-8")
        )
        NAME_KEYWORDS = [
            (str(keyword).strip().lower(), str(region))
            for keyword, region in raw.get("keywords", [])
        ]
        EXCHANGE_REGIONS = {
            str(code).strip().upper(): str(region)
            for code, region in raw.get("exchanges", {}).items()
        }
    except Exception:
        # Missing/corrupt data file: keep the empty defaults; region
        # identification simply degrades to "" instead of crashing.
        NAME_KEYWORDS = []
        EXCHANGE_REGIONS = {}


_load_data()

# "Ex-Japan" / "ex china" style phrases that must not trigger a match.
_EX_PHRASE = re.compile(r"\bex[-\s][a-z]+", re.IGNORECASE)


def name_region(name: str = "") -> str:
    """Region implied by the display name alone ("" if none)."""
    text = _EX_PHRASE.sub(" ", name or "").lower()
    for keyword, region in NAME_KEYWORDS:
        if keyword in text:  # substring: names can be truncated/glued
            return region
    return ""


def exchange_region(exchange: str = "") -> str:
    return EXCHANGE_REGIONS.get((exchange or "").strip().upper(), "")


def guess_region(name: str = "", exchange: str = "", country: str = "") -> str:
    """Return the best-effort region, or "" if nothing is identifiable."""
    if country:
        return country
    return name_region(name) or exchange_region(exchange)