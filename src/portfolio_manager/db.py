"""SQLite persistence via SQLAlchemy 2.0 ORM.

Tables:

  stocks         One row per symbol the user has ever searched/traded.
                 Caches basic info (full name, region, exchange, currency)
                 so static data is not re-fetched from the quote endpoint
                 (re-fetched at most once per INFO_TTL days by the app).
  transactions   Buy/sell records; FK -> stocks.symbol.
  cash           Real cash balances, one row per currency (deposit/withdraw).
  price_alerts   One-shot price-target notifications (symbol, above/below, price).
  settings       Key-value user preferences.

The DB file lives in the project directory (portfolio.db next to
pyproject.toml) so it travels with the checkout, mirroring the reference
stock-tracker's watchlist.json convention. Override the location with the
PORTFOLIO_MANAGER_CONFIG env var (a directory) or pass an explicit path to
init_db() (used by tests).
"""

from __future__ import annotations

import os
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator

from sqlalchemy import (
    DateTime,
    Float,
    ForeignKey,
    String,
    create_engine,
    select,
    text,
)
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    relationship,
)

DB_FILENAME = "portfolio.db"


class Base(DeclarativeBase):
    pass


class Stock(Base):
    """Every stock the user ever searched or traded (info cache)."""

    __tablename__ = "stocks"

    symbol: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), default="")
    region: Mapped[str] = mapped_column(String(64), default="")
    exchange: Mapped[str] = mapped_column(String(32), default="")
    currency: Mapped[str] = mapped_column(String(8), default="")
    # epoch seconds of the last info refresh; the app re-fetches when older
    # than 10 days (INFO_TTL in app.py).
    info_refreshed_at: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[float] = mapped_column(Float, default=time.time)

    transactions: Mapped[list["Transaction"]] = relationship(
        back_populates="stock", cascade="all, delete-orphan"
    )


class Transaction(Base):
    """A single buy or sell of a security."""

    __tablename__ = "transactions"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    stock_id: Mapped[str] = mapped_column(
        ForeignKey("stocks.symbol"), index=True
    )
    side: Mapped[str] = mapped_column(String(4))  # "buy" | "sell"
    quantity: Mapped[float] = mapped_column(Float)
    price: Mapped[float] = mapped_column(Float)  # price per share
    fee: Mapped[float] = mapped_column(Float, default=0.0)  # optional commission
    # Stored monetary total of the transaction:
    #   buy:  quantity * price + fee   (commission raises the cost basis)
    #   sell: quantity * price - fee   (commission reduces net proceeds)
    total: Mapped[float] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(8), default="")
    note: Mapped[str] = mapped_column(String(256), default="")
    executed_at: Mapped[datetime] = mapped_column(DateTime)

    stock: Mapped[Stock] = relationship(back_populates="transactions")


class Cash(Base):
    """Real cash held by the user, one row per currency.

    Unlike securities this needs no buy/sell history: the balance is a
    running total adjusted by the cash modal (deposit / withdraw).
    """

    __tablename__ = "cash"

    currency: Mapped[str] = mapped_column(String(8), primary_key=True)
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    updated_at: Mapped[float] = mapped_column(Float, default=time.time)


class PriceAlert(Base):
    """A one-shot price-target notification for a symbol.

    kind "price" (target in `price` column, an absolute price):
      `above` fires when price >= target, `below` when price <= target.
    kind "percent" (target in `price` column, a percent like 5.0 for 5%):
      `up` fires when the day change % >= target, `down` when it is
      <= -target.

    Fires once (then is removed) when a freshly fetched quote reaches the
    target. One alert per symbol (setting a new one replaces the old).
    """

    __tablename__ = "price_alerts"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(
        ForeignKey("stocks.symbol"), index=True
    )
    # "price" | "percent" (added after the table shipped; see _migrate)
    kind: Mapped[str] = mapped_column(String(8), default="price")
    direction: Mapped[str] = mapped_column(String(8))  # above|below | up|down
    price: Mapped[float] = mapped_column(Float)  # absolute price, or percent
    created_at: Mapped[float] = mapped_column(Float, default=time.time)

    stock: Mapped["Stock"] = relationship()


class Setting(Base):
    """Simple key-value store for user preferences (e.g. dashboard top N)."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    value: Mapped[str] = mapped_column(String(256), default="")


# -- engine / sessions ---------------------------------------------------

_engine = None


def config_dir() -> Path:
    """Directory holding the DB file (env override or project root)."""
    override = os.environ.get("PORTFOLIO_MANAGER_CONFIG")
    if override:
        return Path(override)
    here = Path(__file__).resolve().parent
    for directory in (here, *here.parents):
        if (directory / "pyproject.toml").exists():
            return directory
    return Path.cwd()


def _migrate(engine) -> None:
    """Lightweight in-place migrations for databases created by older
    versions (create_all only adds missing tables, never columns)."""
    with engine.begin() as conn:
        rows = conn.execute(text("PRAGMA table_info(price_alerts)")).fetchall()
        if rows and "kind" not in {row[1] for row in rows}:
            conn.execute(
                text(
                    "ALTER TABLE price_alerts ADD COLUMN kind VARCHAR(8) "
                    "NOT NULL DEFAULT 'price'"
                )
            )


def init_db(db_path: str | Path | None = None):
    """Create (or reopen) the SQLite database. Returns the Engine."""
    global _engine
    if db_path is None:
        db_path = config_dir() / DB_FILENAME
    _engine = create_engine(
        f"sqlite:///{db_path}",
        # sessions are short-lived per operation; allow cross-thread use so
        # background workers can read/write without pool-thread pinning.
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(_engine)
    _migrate(_engine)
    return _engine


def initialized() -> bool:
    """True once init_db() has created an engine (pure-math callers can check)."""
    return _engine is not None


@contextmanager
def session_scope() -> Iterator[Session]:
    """Transactional session: commits on success, rolls back on error."""
    if _engine is None:
        raise RuntimeError("database not initialized; call init_db() first")
    # expire_on_commit=False so ORM objects stay usable after the session
    # closes (they are read as plain data snapshots by the UI layer).
    session = Session(_engine, expire_on_commit=False)
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


# -- stock helpers --------------------------------------------------------


def get_stock(session: Session, symbol: str) -> Stock | None:
    return session.get(Stock, symbol)


def ensure_stock(session: Session, symbol: str) -> Stock:
    """Return the stock row, inserting a bare row if it does not exist."""
    symbol = symbol.strip().upper()
    stock = session.get(Stock, symbol)
    if stock is None:
        stock = Stock(symbol=symbol)
        session.add(stock)
        session.flush()
    return stock


def update_stock_info(
    session: Session,
    symbol: str,
    name: str = "",
    region: str = "",
    exchange: str = "",
    currency: str = "",
    refreshed: bool = False,
) -> Stock:
    """Upsert a stock row, refreshing its cached info fields."""
    stock = ensure_stock(session, symbol)
    if name:
        stock.name = name
    if region:
        stock.region = region
    if exchange:
        stock.exchange = exchange
    if currency:
        stock.currency = currency
    if refreshed:
        stock.info_refreshed_at = time.time()
    return stock


def all_stocks(session: Session) -> list[Stock]:
    """All cached stocks, oldest first (used for the default sort order)."""
    return list(session.scalars(select(Stock).order_by(Stock.created_at)))


def delete_stock(session: Session, symbol: str) -> None:
    stock = session.get(Stock, symbol)
    if stock is not None:
        session.delete(stock)  # cascades to its transactions


# -- setting helpers ------------------------------------------------------


def get_setting(session: Session, key: str, default: str = "") -> str:
    row = session.get(Setting, key)
    return row.value if row is not None else default


def set_setting(session: Session, key: str, value: str) -> None:
    row = session.get(Setting, key)
    if row is None:
        session.add(Setting(key=key, value=value))
    else:
        row.value = value


# -- cash helpers ---------------------------------------------------------


def get_cash(session: Session, currency: str) -> float:
    """Current cash balance for a currency (0.0 when never set)."""
    row = session.get(Cash, currency.strip().upper())
    return float(row.amount) if row is not None else 0.0


def adjust_cash(session: Session, currency: str, delta: float) -> float:
    """Add (or subtract, with a negative delta) cash; returns the new balance.

    A zero balance deletes the row so the table only holds real cash.
    """
    currency = currency.strip().upper()
    row = session.get(Cash, currency)
    new = (float(row.amount) if row is not None else 0.0) + delta
    if abs(new) < 1e-9:
        if row is not None:
            session.delete(row)
        return 0.0
    if row is None:
        row = Cash(currency=currency, amount=new)
        session.add(row)
    else:
        row.amount = new
    row.updated_at = time.time()
    session.flush()
    return new


def all_cash(session: Session) -> list[Cash]:
    """All nonzero cash balances, sorted by currency."""
    return list(session.scalars(select(Cash).order_by(Cash.currency)))


# -- price alert helpers ---------------------------------------------------


def set_price_alert(
    session: Session, symbol: str, direction: str, price: float, kind: str = "price"
) -> PriceAlert:
    """Set the price alert for a symbol (replaces any existing one)."""
    symbol = symbol.strip().upper()
    if kind not in ("price", "percent"):
        raise ValueError(f"kind must be 'price' or 'percent', got {kind!r}")
    legal = ("above", "below") if kind == "price" else ("up", "down")
    if direction not in legal:
        raise ValueError(f"direction must be one of {legal}, got {direction!r}")
    ensure_stock(session, symbol)
    for existing in list(
        session.scalars(select(PriceAlert).where(PriceAlert.symbol == symbol))
    ):
        session.delete(existing)
    alert = PriceAlert(symbol=symbol, kind=kind, direction=direction, price=price)
    session.add(alert)
    session.flush()
    return alert


def get_price_alert(session: Session, symbol: str) -> PriceAlert | None:
    return session.scalars(
        select(PriceAlert).where(PriceAlert.symbol == symbol.strip().upper())
    ).first()


def list_price_alerts(session: Session) -> list[PriceAlert]:
    """All armed alerts, sorted by symbol."""
    return list(session.scalars(select(PriceAlert).order_by(PriceAlert.symbol)))


def delete_price_alert(session: Session, symbol: str) -> None:
    """Disarm the alert for a symbol (no-op when there is none)."""
    alert = get_price_alert(session, symbol)
    if alert is not None:
        session.delete(alert)


# -- transaction helpers --------------------------------------------------


def add_transaction(
    session: Session,
    symbol: str,
    side: str,
    quantity: float,
    price: float,
    fee: float = 0.0,
    currency: str = "",
    note: str = "",
    executed_at: datetime | None = None,
) -> Transaction:
    """Insert a buy/sell record; stores the computed monetary total."""
    if side not in ("buy", "sell"):
        raise ValueError(f"side must be 'buy' or 'sell', got {side!r}")
    fee = fee or 0.0
    if side == "buy":
        total = quantity * price + fee
    else:
        total = quantity * price - fee
    stock = ensure_stock(session, symbol)
    txn = Transaction(
        stock=stock,
        side=side,
        quantity=quantity,
        price=price,
        fee=fee,
        total=total,
        currency=currency or stock.currency or "",
        note=note or "",
        executed_at=executed_at or datetime.now(),
    )
    session.add(txn)
    session.flush()
    return txn


def list_transactions(
    session: Session, symbol: str | None = None, newest_first: bool = True
) -> list[Transaction]:
    stmt = select(Transaction).order_by(
        Transaction.executed_at.desc() if newest_first else Transaction.executed_at
    )
    if symbol is not None:
        stmt = stmt.where(Transaction.stock_id == symbol.strip().upper())
    return list(session.scalars(stmt))