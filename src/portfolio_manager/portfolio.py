"""Position math on top of the transactions table, done with pandas.

A position per symbol is derived from its buy/sell history using the
weighted-average cost method:

    quantity  = sum(buy qty) - sum(sell qty)
    avg_cost  = sum(buy totals) / sum(buy qty)     (buy totals include fees)

Sells reduce quantity but do not change the average cost, so unrealized
P/L = quantity * current price - quantity * avg_cost. Realized P/L is out
of scope for v1 (per product decision).
"""

from __future__ import annotations

import pandas as pd

from portfolio_manager import db

POSITION_COLUMNS = ("quantity", "avg_cost", "total_cost", "currency")

# Positions smaller than this (absolute) count as flat.
EPSILON = 1e-9


def transactions_frame(session) -> pd.DataFrame:
    """All transactions as a DataFrame (oldest first)."""
    rows = [
        {
            "id": t.id,
            "stock_id": t.stock_id,
            "side": t.side,
            "quantity": t.quantity,
            "price": t.price,
            "fee": t.fee,
            "total": t.total,
            "currency": t.currency,
            "note": t.note,
            "executed_at": t.executed_at,
        }
        for t in db.list_transactions(session, newest_first=False)
    ]
    if not rows:
        return pd.DataFrame(
            columns=[
                "id", "stock_id", "side", "quantity", "price",
                "fee", "total", "currency", "note", "executed_at",
            ]
        )
    return pd.DataFrame(rows)


def positions_frame(tx: pd.DataFrame) -> pd.DataFrame:
    """Aggregate transactions into per-symbol positions.

    Returns a DataFrame indexed by symbol with columns
    quantity / avg_cost / total_cost / currency.
    """
    if tx.empty:
        return pd.DataFrame(columns=list(POSITION_COLUMNS))

    df = tx.copy()
    df["signed_qty"] = df["quantity"].where(df["side"] == "buy", -df["quantity"])

    grouped = df.groupby("stock_id")
    quantity = grouped["signed_qty"].sum()

    buys = df[df["side"] == "buy"]
    buy_cost = buys.groupby("stock_id")["total"].sum()
    buy_qty = buys.groupby("stock_id")["quantity"].sum()
    avg_cost = (buy_cost / buy_qty).reindex(quantity.index).fillna(0.0)

    return pd.DataFrame(
        {
            "quantity": quantity,
            "avg_cost": avg_cost,
            "total_cost": avg_cost * quantity,
            "currency": grouped["currency"].last(),
        }
    )


def held_symbols(positions: pd.DataFrame) -> list[str]:
    """Symbols with a non-zero position."""
    if positions.empty:
        return []
    return [s for s in positions.index if abs(positions.loc[s, "quantity"]) > EPSILON]


def position_quantity(positions: pd.DataFrame, symbol: str) -> float:
    if positions.empty or symbol not in positions.index:
        return 0.0
    return float(positions.loc[symbol, "quantity"])


def valuation_rows(positions: pd.DataFrame, quotes: dict) -> pd.DataFrame:
    """Join positions with live quotes into a per-holding valuation table.

    Adds columns: price, currency (quote first, then transaction), value
    (qty * price), day_change ((price - prev_close) * qty), unrealized
    (value - cost basis). Rows without a usable price get NaN value/day.
    """
    if positions.empty:
        return pd.DataFrame()

    rows = []
    for symbol in positions.index:
        row = positions.loc[symbol]
        qty = float(row["quantity"])
        quote = quotes.get(symbol)
        price = quote.price if quote is not None else None
        prev = quote.previous_close if quote is not None else None
        currency = (
            (quote.currency if quote is not None and quote.currency else "")
            or (row["currency"] or "")
        )
        value = qty * price if price is not None else float("nan")
        day_change = (
            (price - prev) * qty
            if price is not None and prev is not None
            else float("nan")
        )
        unrealized = value - float(row["total_cost"]) if price is not None else float("nan")
        rows.append(
            {
                "symbol": symbol,
                "quantity": qty,
                "avg_cost": float(row["avg_cost"]),
                "cost_basis": float(row["total_cost"]),
                "price": price,
                "currency": currency,
                "value": value,
                "day_change": day_change,
                "unrealized": unrealized,
            }
        )
    return pd.DataFrame(rows).set_index("symbol")


def currency_totals(valuation: pd.DataFrame) -> dict[str, dict[str, float]]:
    """Group valued holdings AND real cash by currency: total value + day
    change.

    Returns {currency: {"value", "day", "base", "cash"}} where base is
    yesterday's value (value - day change), for computing day-change
    percentages, and "cash" is the real-cash portion of the value (shown
    separately so the user can see holdings vs cash). Unpriced holdings are
    skipped. Cash balances add to their currency's value but never to the
    day change (cash doesn't fluctuate intraday).
    """
    totals: dict[str, dict[str, float]] = {}
    if not valuation.empty:
        # Only positions with actual quantity count toward the totals.
        priced = valuation[
            valuation["value"].notna() & (valuation["quantity"].abs() > EPSILON)
        ]
        for currency, group in priced.groupby("currency"):
            value = float(group["value"].sum())
            day = float(group["day_change"].fillna(0.0).sum())
            totals[currency or "?"] = {
                "value": value, "day": day, "base": value - day, "cash": 0.0,
            }
    # Real cash adds to its currency's value but never to the day change
    # (cash doesn't fluctuate intraday). Skipped when no DB is open yet so
    # pure-math callers can use this without persistence.
    if db.initialized():
        with db.session_scope() as session:
            for row in db.all_cash(session):
                if abs(row.amount) > EPSILON:
                    t = totals.setdefault(
                        row.currency, {"value": 0.0, "day": 0.0, "base": 0.0, "cash": 0.0}
                    )
                    t["value"] += float(row.amount)
                    t["cash"] += float(row.amount)
                    t["base"] = t["value"] - t["day"]
    return totals