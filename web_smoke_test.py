"""Offline smoke tests for the web service and HTTP adapter.

Run from the project root with:
    PYTHONPATH=src python web_smoke_test.py

The test uses a temporary SQLite database and a fake provider; it never
modifies portfolio.db or requires market-data network access.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

_tmp = tempfile.mkdtemp(prefix="portfolio-web-test-")
os.environ["PORTFOLIO_MANAGER_CONFIG"] = _tmp

import sys  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent / "src"))

from portfolio_manager import db  # noqa: E402
from portfolio_manager.providers import Quote, SearchResult  # noqa: E402
from portfolio_manager.web import PortfolioHTTPServer, PortfolioService  # noqa: E402


class FakeProvider:
    name = "offline-test"

    def get_quote(self, symbol: str) -> Quote:
        prices = {"AAPL": (12.0, 11.0, "USD"), "SHOP": (22.0, 21.0, "CAD")}
        price, previous, currency = prices.get(symbol, (10.0, 10.0, "USD"))
        return Quote(
            symbol=symbol,
            name={"AAPL": "Apple Inc.", "SHOP": "Shopify Inc."}.get(symbol, symbol),
            price=price,
            previous_close=previous,
            currency=currency,
            region="United States" if currency == "USD" else "Canada",
            exchange="NMS",
        )

    def search(self, query: str) -> list[SearchResult]:
        return [SearchResult("AAPL", "Apple Inc.", "NMS")]


def settle(service: PortfolioService) -> None:
    for _ in range(200):
        with service._lock:
            if not service._refreshing and not service._pending:
                return
        time.sleep(0.01)
    raise AssertionError("quote worker did not settle")


def main() -> None:
    service = PortfolioService(FakeProvider())
    with db.session_scope() as session:
        db.update_stock_info(session, "AAPL", name="Apple Inc.", currency="USD")
        db.update_stock_info(session, "SHOP", name="Shopify Inc.", currency="CAD")
    service.refresh_quotes(["AAPL", "SHOP"], background=False)

    service.add_trade(
        "AAPL", "buy", 10, 10, fee=1, currency="USD",
        executed_at="2026-01-02T10:30",
    )
    settle(service)
    data = service.snapshot()
    apple = next(item for item in data["holdings"] if item["symbol"] == "AAPL")
    assert apple["quantity"] == 10
    assert apple["avg_cost"] == 10.1
    assert apple["value"] == 120
    assert data["cash"]["USD"] == -101
    assert data["totals"]["USD"]["day"] == 10

    try:
        service.add_trade("AAPL", "sell", 999, 12, currency="USD")
    except ValueError as exc:
        assert "not enough securities" in str(exc)
    else:
        raise AssertionError("over-sell was not rejected")

    service.add_cash("USD", 200)
    assert service.snapshot()["cash"]["USD"] == 99
    service.set_alert("AAPL", "price", "above", 11)
    service.refresh_quotes(["AAPL"], background=False)
    settle(service)
    assert service.drain_notifications()[0]["title"] == "Price alert"
    assert service.snapshot()["alerts"] == []
    assert service.set_top_n(5) == 5
    assert service.search("apple")[0]["symbol"] == "AAPL"

    server = PortfolioHTTPServer(("127.0.0.1", 0), service)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with urllib.request.urlopen(url + "/api/portfolio") as response:
            payload = json.loads(response.read())
            assert response.status == 200
            assert len(payload["holdings"]) == 2
        with urllib.request.urlopen(url + "/") as response:
            assert b"Portfolio Manager" in response.read()
        request = urllib.request.Request(
            url + "/api/trades",
            data=json.dumps({"symbol": "AAPL", "side": "sell", "quantity": 999, "price": 12}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(request)
        except urllib.error.HTTPError as exc:
            assert exc.code == 400
            assert "not enough securities" in json.loads(exc.read())["error"]
        else:
            raise AssertionError("HTTP over-sell was not rejected")
    finally:
        server.shutdown()
        server.server_close()
        service.close()
    print("web service and HTTP checks passed")


if __name__ == "__main__":
    main()
