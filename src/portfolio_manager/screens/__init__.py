"""Screen package for the stock portfolio TUI.

One module per screen (plus shared modal behaviour); this package re-exports
the public screen classes so callers can simply `from portfolio_manager import
screens` and use screens.HomeScreen etc.

Dependency direction (no cycles): config/formatting/widgets/providers <-
screens <- app. The app imports this package lazily (inside on_mount) since
screens reference the app's types only through `self.app`.
"""

from portfolio_manager.screens.alert import AlertScreen
from portfolio_manager.screens.cash import CashScreen
from portfolio_manager.screens.dashboard import DashboardScreen
from portfolio_manager.screens.detail import DetailScreen
from portfolio_manager.screens.home import HomeScreen
from portfolio_manager.screens.modals import AddScreen, FilterScreen, SortScreen
from portfolio_manager.screens.region import RegionScreen
from portfolio_manager.screens.trade import TradeScreen

__all__ = [
    "AddScreen",
    "AlertScreen",
    "CashScreen",
    "DashboardScreen",
    "DetailScreen",
    "FilterScreen",
    "HomeScreen",
    "RegionScreen",
    "SortScreen",
    "TradeScreen",
]