# Portfolio Manager

A fast stock **portfolio manager** with a responsive web GUI and a keyboard-driven
terminal (TUI) alternative, built on the same stack and design theme as the
reference `stock-tracker` widget
([Textual](https://textual.io) + [yfinance](https://pypi.org/project/yfinance/),
no API key required), with SQLite-backed trade tracking and pandas position
math.

Track what you own, record buys and sells, and see what it's all worth.

## Screenshots

### Web app

| Web overview | Web holdings (dark mode) |
|--------------|--------------------------|
| ![Web portfolio overview](docs/screenshots/web-overview.png) | ![Web holdings table in dark mode](docs/screenshots/web-holdings.png) |

**Mobile overview**

![Responsive web app on a mobile viewport](docs/screenshots/web-mobile.png)

### Terminal app

| Portfolio | Dashboard |
|-----------|-----------|
| ![Portfolio home](docs/screenshots/home.png) | ![Dashboard](docs/screenshots/dashboard.png) |
| **Detail** (quote + book + history) | **Region drill-down** (exact holdings) |
| ![Detail](docs/screenshots/detail.png) | ![Region](docs/screenshots/region.png) |

Web screenshots were captured from the real app in headless Chromium using a
deterministic portfolio of fictional companies and ETFs. Terminal screenshots
are generated from the real app with the same offline approach; regenerate them
with `python scripts/make_screenshots.py` (requires `cairosvg` for the PNGs; SVG
sources are written alongside).

## Features

Everything the stock-tracker watchlist does (live prices, change vs.
previous close, market-aware polling, sort/filter, adaptive narrow layout,
detail page), plus:

- **Buy/sell tracking** — record every trade (`b` / `x`) with quantity,
  price, currency, optional commission/fee, date & time, and an optional
  note. Sells larger than your position are rejected with a
  *"not enough securities"* error.
- **Cash position** — trades keep your real cash in sync from the moment
  you record them: a buy spends the trade total (incl. fee), a sell adds
  the net proceeds. Existing history is **never** updated retroactively —
  the cash table only moves for trades recorded from now on. Press `c` to
  record cash directly (the modal asks for currency and amount; negative
  to withdraw). Cash shows as `(cash …)` next to each currency total on
  the home summary and dashboard, counts toward the per-currency
  portfolio value, and never contributes to the day change. Withdrawals
  that would take a balance below zero are rejected.
- **Portfolio value by currency** — a summary bar groups your holdings by
  currency (`Portfolio: USD 12,345.67 day +123.45 (+1.01%) | CAD ...`).
  Mixed-currency conversion is deliberately out of scope for v1. Only
  symbols you actually hold count toward the totals.
- **Watchlist + positions** — the home screen lists every symbol you have
  searched or traded (like the reference watchlist); symbols you don't hold
  yet simply show quantity 0. Select one and press `b` to record a buy.
- **Total value per security** — quantity × current price (e.g. 300 shares
  of XYZ @ 10 = 3,000), shown on every home row and on the detail page.
- **Unrealized gain/loss** — per security, `market value − book cost`
  (qty × price − qty × weighted-average cost, fees included). Shown as an
  `Unrealized` column on the home table; rows without a position or price
  show `-`.
- **Price change vs. last close** — per holding `(price − prev close) ×
  shares`, plus the portfolio-wide day change in the summary bar.
- **Detail page = book view** — prev close, day range, volume, market cap
  *and* your book: shares held, weighted-average book price (fees included),
  cost basis, market value, unrealized P/L, and the full transaction
  history for that symbol.
- **Price alerts** — on the detail page press `t` to arm a one-shot alert.
  Two kinds:
  - **price level**: fires when the price goes **above / below** an
    absolute target (`AAPL at 25.30 reached your alert (above 25.00)`),
  - **daily change %**: fires when the day moves **up / down by at least**
    X% (`AAPL day +5.20% reached your alert (up 5.00%)`).
  On firing you get a toast notification and the alert disarms itself.
  The armed alert is shown on the detail page and as an "N price alerts
  armed" indicator in the market bar; `d` in the alert modal clears it.
  Alerts persist in SQLite across restarts.
- **Stock info cache** — every symbol you search or trade is stored in the
  SQLite `stocks` table (full name, region, exchange, currency) so static
  info is re-fetched at most once every 10 days, not on every visit.
- **Dashboard** (`tab` from the home screen) — analytics page with:
  - total portfolio value **per currency** (grouped, never combined),
  - **top-N holdings** bar chart (N is user-configurable with `+` / `-`,
    persisted in the `settings` table),
  - **value by region** bar chart (region from the stocks cache).
  Charts are scoped to one currency at a time (cycle with `c`) — mixing
  currencies in a single bar would be misleading. Bars are rendered as
  block characters (`█`), no charting dependency.
  **Interactive**: `h`/`l` (or `←`/`→`) switches the active section,
  `↑`/`↓` (or `k`/`j`) selects a row (marked `>`), `enter` opens it — a
  holding opens its detail screen, a region opens a screen listing the
  **exact holdings** behind that bar (drill further with `↑`/`↓` / `k`/`j`
  + `enter`).

## Web GUI

Web mode is a responsive browser interface for the same portfolio. It shares
the TUI's SQLite database, pandas position calculations, and price provider;
there is no separate web database or Node.js application to maintain.

### Run web mode

After installing the project, either web entry point works:

```sh
portfolio-manager       # default entry point: opens the web GUI
portfolio-manager-web   # explicit web entry point
```

From a source checkout with dependencies available:

```sh
PYTHONPATH=src python -m portfolio_manager.web --port 8000
```

Open **http://127.0.0.1:8000**. The server binds to localhost by default and
accepts `--host`, `--port`, and `--no-refresh`. For example, the last option
disables automatic market-data polling when you only want an offline shell.

### What web mode includes

- **Overview:** per-currency portfolio value, day change, cash, armed alerts,
  allocation bars (top five holdings plus Other), and value by region. Select a
  region to see the exact holdings behind it.
- **Holdings:** live symbol/company search, clickable column headers with
  ascending/descending sorting, cost basis, market value, and unrealized P/L.
  **Hide zero holdings** removes watchlist entries and closed positions, even
  when those symbols still have previous transactions.
- **Trading and activity:** record buys and sells with quantity, price, fees,
  timestamps, and notes; over-sells are rejected. Browse transaction history
  and manage per-currency cash deposits and withdrawals.
- **Security details:** open a holding for its quote, book, unrealized P/L,
  transaction history, and price-alert controls. Search and add new symbols
  without leaving the app.
- **Price alerts:** create one-shot absolute-price or daily-percentage targets.
  Matching quotes disarm the alert and produce an in-browser toast notification.
- **Responsive design:** desktop and mobile navigation, horizontally scrollable
  data tables, and a persistent light/dark theme that follows the system
  preference until you choose one explicitly.

The HTTP service uses only the Python standard library; the frontend is plain
HTML, CSS, and JavaScript with no build step. Quotes load in the background, so
the first view can briefly show loading states. Currencies remain separate and
are never combined through implicit FX conversion.

**Local-use note:** the default server is intended for localhost. If you change
`--host` to expose it beyond your machine, add appropriate authentication and
authorization first.

## Install & run

Requires Python 3.14+ (same as the reference app).

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -e .
portfolio-manager       # web GUI at http://127.0.0.1:8000
portfolio-manager-tui   # original terminal interface
```

## Terminal keys

The following keys apply to the original `portfolio-manager-tui` interface.
Vim-style keys work throughout: `h`/`l` (dashboard sections) and `k`/`j`
(vertical navigation and scrolling) alongside the arrow keys.

### Home (portfolio)

| Key         | Action                                              |
|-------------|-----------------------------------------------------|
| up/k down/j | Navigate the positions list                         |
| enter       | Open detail page (quote + book info + history)      |
| b           | Record a **buy** for the selected stock             |
| x           | Record a **sell** for the selected stock            |
| a           | Search & cache a stock (appears once you buy it)    |
| c           | Add / withdraw **cash** (asks currency + amount)    |
| d           | Remove a stock (only when it has no history)        |
| r           | Refresh quotes                                      |
| o           | Sort picker (portfolio / symbol / change % order)   |
| f           | Quick filter (type to narrow, live)                 |
| tab         | Swap to the **dashboard**                           |
| ctrl+r      | Clear the active filters                            |
| q           | Quit                                                |

### Dashboard (`tab` from home)

| Key           | Action                                            |
|---------------|---------------------------------------------------|
| h/←  l/→      | Switch section (holdings / regions)               |
| up/k  down/j  | Select a row (marked `>`)                         |
| enter         | Open it — a holding → detail page, a region → its exact holdings |
| c             | Cycle the chart currency                          |
| +  -          | Adjust the top-N holdings count (persisted)       |
| esc / tab     | Back to the portfolio                             |

### Detail page

| Key     | Action                                             |
|---------|----------------------------------------------------|
| b / x   | Record a buy / sell for this stock                 |
| t       | Set / clear a **price alert** (price level or daily %) |
| r       | Refresh this quote                                 |
| up/k  down/j | Scroll the page                                |
| esc / q | Back                                               |

### Region drill-down (from the dashboard)

| Key         | Action                                    |
|-------------|-------------------------------------------|
| up/k  down/j | Navigate the holdings in the region      |
| enter       | Open the selected holding's detail page   |
| esc / q     | Back to the dashboard                     |

### Form modals (buy/sell, cash, price alert)

| Key     | Action                                          |
|---------|-------------------------------------------------|
| enter   | Next field (saves on the last one)              |
| esc     | Cancel                                          |
| d       | (alert modal only) clear the armed alert        |

### Picker modals (add, sort, filter)

| Key         | Action                                                |
|-------------|-------------------------------------------------------|
| up/down     | Move through results / options                        |
| enter       | Add / select the highlighted row (add: enter in the search box searches first, then enter on a result adds it) |
| esc         | Cancel / close (filter: keeps the active filters)     |
| ctrl+r      | (filter only) Clear the active filters                |

Filter specifics: filtering is live as you type; `enter` or `esc` keeps the
filter and closes the dialog; `tab` moves between the **Match company names**
and **Hide zero holdings** checkboxes, and `space` toggles them. Hide zero
holdings shows only current positions, excluding watchlist entries and closed
positions even when their transaction history remains. `ctrl+r` clears the
text and zero-holding filters from either the dialog or the home screen.

## Data model (SQLite via SQLAlchemy)

The database lives at `portfolio.db` in the project root (override the
directory with `PORTFOLIO_MANAGER_CONFIG`).

```
stocks                        transactions
─────────────────────────     ─────────────────────────────
symbol (PK)              ┌──  stock_id (FK → stocks.symbol)
name                     │    side            'buy' | 'sell'
region                   │    quantity
exchange                 │    price           per share
currency                 │    fee             optional commission
info_refreshed_at        │    total           stored monetary total
created_at               │    currency
                         │    note
                         │    executed_at
                         ┘

settings  (key-value user preferences, e.g. dashboard top-N)
─────────────────────────────────────────────
key (PK)  value

cash      (real cash balances, one row per currency)
─────────────────────────────────────────────
currency (PK)  amount  updated_at

price_alerts               (one-shot targets, one per symbol)
─────────────────────────
id (PK)                 ┌── symbol (FK → stocks.symbol)
kind        'price'|'percent'   direction  above|below (price) / up|down (percent)
price         target: absolute price, or percent (e.g. 5 = 5%)
created_at               ┘
```

- `stocks` caches every symbol the user ever searched/traded so the quote
  endpoint isn't hit for static info (refreshed when older than 10 days).
- `transactions.total` stores the **total** monetary amount of the trade:
  **buy** = `quantity × price + fee` (commission raises the cost basis),
  **sell** = `quantity × price − fee` (commission reduces net proceeds).

## Positions math (pandas)

Weighted-average cost: `avg_cost = Σ buy totals / Σ buy quantities`
(fees included); sells reduce quantity but leave the average untouched.
`value = qty × price`, `day change = (price − prev close) × qty`,
`unrealized = value − qty × avg_cost`.

## Behavior notes

- **Data source**: yfinance via the `PriceProvider` protocol
  (reused from the reference app; the quote now also carries region &
  exchange for the info cache).
- **Polling gate**: quotes refresh every 15s only while NYSE/TSX have a
  live session; while closed, the next check is timed to the session open.
- Quote fetches requested mid-flight (e.g. several trades in a row) are
  queued, never dropped.

## Test

```sh
python smoke_test.py   # headless: position math, DB layer, full TUI run
                       # with a fake provider - no network needed
python web_smoke_test.py  # offline web service + HTTP adapter checks
```

## Project layout

```
src/portfolio_manager/
  app.py         Textual App: state, quote polling, trade recording
  web.py         Standard-library HTTP service + JSON API for the web GUI
  web/           Responsive HTML/CSS/JavaScript frontend (no build step)
  config.py      timing/layout constants + sort options + top-N settings
  formatting.py  pure display helpers (prices, changes, styles)
  charts.py      dependency-free horizontal bar charts (Rich Text)
  widgets.py     PositionsTable (frozen-header DataTable workaround)
  screens/       one module per screen
    home.py      positions table + market bar + per-currency summary
    dashboard.py totals by currency + top-holdings & region bar charts
    region.py    exact holdings behind a dashboard region bar
    detail.py    quote + book info (avg cost, P/L) + trade history
    trade.py     buy/sell form (validation, over-sell blocking)
    cash.py      cash deposit/withdraw form (asks currency + amount)
    alert.py     price-alert form (above/below + target, d clears)
    modals.py    add (search) / sort / filter pickers
    _compact.py  shared short-screen modal behaviour
  app.tcss       Textual stylesheet (same theme as the reference)
  providers.py   PriceProvider protocol + YFinanceProvider (from reference)
  markets.py     NYSE/TSX session status (from reference)
  db.py          SQLAlchemy models: stocks + transactions + cash + price_alerts
                 + settings (SQLite)
  portfolio.py   pandas position math: weighted avg cost, valuation, totals
  regions.py     best-effort region identification (country -> name -> exchange)
  regions.json   region keyword/exchange lists - edit data, not code
scripts/
  make_screenshots.py  regenerate terminal README screenshots (offline)
docs/
  screenshots/   Screenshot assets used in this README
smoke_test.py    headless end-to-end smoke test (offline)
web_smoke_test.py offline web service + HTTP smoke test
```

Dependency direction (no cycles): `config` / `formatting` / `widgets` /
`providers` ← `screens` ← `app`.