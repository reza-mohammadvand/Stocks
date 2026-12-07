# Stock Market Watch

Stock Market Watch is a Persian, right-to-left dashboard for analysing the Iranian stock market. The current application uses options data to estimate market expectations for underlying stocks and includes a separate stock catalogue that can be expanded with additional indicators over time.

## Current interface

The dashboard has eight main tabs:

- **Stocks**, the default first tab, reads immediately from SQLite and refreshes company, industry, and market-value data from TSETMC in the background.
- **All Stocks** covers the complete TSETMC equity universe plus selected ETFs and serves finalized daily rows from SQLite.
- **Watchlist** stores a persistent user-selected subset of symbols.
- **Stock Strategy** applies enabled screening rules to current or archived rows.
- **Option Strategy** shows a covered-call table with sortable columns and filters for symbols and days to expiry.
- **Options** presents option-based market-expectation analysis.
- **Commodities** lists products and their related stock symbols, with latest available prices, dates, units, and source links.
- **Markets** presents six intraday Tehran-market charts today and is structured to expand with currency, gold, silver, copper, and other cross-market data.

The former Market and Bull Spread views are no longer shown in the interface. Their data retrieval, processing logic, and endpoints remain in the project for future use.

## Features

### Options

The Options and Option Strategy tabs share the same market-expectations response and 30-second refresh. The covered-call table uses call contracts from that response and shows a dash when a valid first bid is unavailable.

Covered-call profit percentage uses an underlying purchase cost of `underlying price × 1.012`: `(strike + bid premium − adjusted purchase cost) / (adjusted purchase cost − bid premium) × 100`. The same percentage feeds the minimum-profit filter, effective annual return and manual calculator. Other displayed metrics retain their own formulas. A compact button to the right of each option symbol opens the five-level TSETMC order book, refreshed every five seconds while the dialog is open. Failed requests retain the visible orders with a short warning; closing the dialog stops polling.

The covered-call table also supports a temporary cost-basis mode. Enter one underlying symbol and a per-share cost in rials, then Apply. Only that underlying's contracts are shown, every table formula and the underlying-price column use the entered cost, and profit percentage skips the `1.012` multiplier. Live option quotes continue refreshing. Sorting, the profit filter and effective annual returns use the recalculated values. Return to normal restores live underlying prices and the prior underlying filter. This mode does not modify saved positions or source quotes.

Option Strategy also stores user-entered covered-call positions in SQLite. Registration accepts the underlying purchase price, call sale price, call symbol, underlying units and sold contract count. Contract size is verified through TSETMC. The My Strategies dialog shows breakeven, current underlying price, profit/loss, cost reduction, fixed strategy return and expiry, with removal and manual refresh controls. Its quotes update every 60 seconds from the shared option dataset, using last-trade prices. The option leg is calculated as sold contracts × contract size × (sale price − current option price).

- Retrieves live Market Watch and best-order data from TSETMC.
- Detects option symbols and maps them to their underlying stocks.
- Calculates break-even distance, weighted averages, and effective returns.
- Shows the nearest expiries for every underlying symbol.
- Ranks options by their share of traded value, including leverage and moneyness status.
- Uses the current ±6% daily range for leveraged-fund underlyings in option-burning calculations; ordinary underlyings retain their configured default range.
- Filters contracts by minimum traded value and minimum leverage, with independent call/put toggles that can also be enabled together.
- Supports symbol search, expiry-day filters, sorting, and calculation details.
- Keeps the last successful dataset visible during refresh and replaces it only after a new response is ready.
- Refreshes market-expectation data automatically.

### Stocks

- Retrieves official company and industry data from TSETMC for the configured symbols.
- Calculates market value from the latest closing price and listed shares, or issued ETF units for funds.
- Shows the latest traded price and closing price, with each price's percentage change from the previous close displayed underneath.
- Includes trading value and volume, listed-share count, free-float percentage, monthly average volume, and individual/institutional buy and sell volumes and participant counts.
- Reapplies configured manual free-float percentages for instruments whose TSETMC metadata omits that value, so online refreshes cannot clear the supplied figures.
- Keeps free float blank for `اهرم`, `توان`, `موج`, and `جوانه کوچک`, displaying a dash and skipping free-float-turnover calculation for those instruments.
- Derives free-float turnover, real-money flow, money-flow quality (real-money flow divided by trading value), price power (last trade versus closing price), real buy/sell per-capita values, and real buy power from the stored TSETMC fields. Trading value and real-money flow can be viewed in thousand US dollars using the latest dollar quote already received by the Markets tab.
- Calculates separate buy-side and sell-side value, volume, and order-count totals across the first five order-book levels for every symbol.
- Stores the latest complete catalogue in `data/stocks.db` and serves it immediately on page load.
- Replaces the SQLite rows atomically only after a background refresh is ready, so the table never disappears while online data is loading.
- Archives one complete row per symbol and trading day in SQLite. Standard symbols keep the first valid update received at or after 12:30 Tehran time; `عیار`, `طلا`, `کهربا`, `مثقال`, `نقرابی`, and `نقران` keep the first valid update received at or after their 18:00 close.
- Verifies the TSETMC market date before archiving, so a stale previous-session response is not recorded as a new day.
- Provides a manual refresh button without clearing the currently displayed table.
- Provides normal and industry-grouped views.
- Provides separate searches for symbol/company and industry.
- Sorts every column using a three-state cycle: ascending, descending, then the default market-value order.
- Filters rows by a minimum and/or maximum market value.
- Displays market value as a whole number in **HEMAT** (trillion tomans), with the unit shown in the column heading.
- Scales share and volume figures to fixed million/billion units shown on a second header line while retaining the exact value as a tooltip.
- Links every stock symbol directly to its official TSETMC instrument page.
- Supports horizontal table scrolling with the scrollbar, touch gestures, or mouse drag.
- Keeps the stock-table header visible inside a height-limited, vertically scrollable table area.
- Lets users hide or restore columns; the selection is saved in browser storage.
- Includes a persistent watchlist tab where symbols can be added directly from the Stocks table or removed from the Watchlist. Watchlist rows are stored in SQLite, reuse the full stock-column set, and remain available after a page refresh.
- Includes a Strategy tab that combines enabled filters with AND logic and can run against either the curated top-stock list or the complete-market universe. Trading value uses a configurable multiple of its N-day average (default 1×/30 days), and suspicious volume uses the same model with a 3×/30-day default. Trading value, free-float turnover, real buy power, suspicious volume, and money-flow quality use fixed greater-than-or-equal comparisons; real-money flow supports positive-day streaks and comparison with its N-day average. Daily averages use the selected universe's SQLite snapshots, report partial history, and exclude zero or missing values.
- Adds an industry-relative growth rule that calculates each symbol's N-session closing-price return, compares it with the simple average return of its own industry, and keeps symbols below that average while reporting the percentage-point gap.
- Adds quick buy-queue and sell-queue rankings in the Strategy toolbar. Both support live or previous-day data, rank by queue value, and show traded value, traded share of total value, and consecutive queue days.
- Adds configurable RSI, EMA, and MACD strategy rules based on archived daily closing prices. RSI supports a custom period, single threshold, or inclusive lower/upper range. EMA can compare the closing price with one EMA or detect a real upward/downward crossover between custom short and long periods. MACD supports custom fast, slow, and signal periods plus Signal/zero-line comparisons. Symbols with insufficient history are excluded with a coverage warning.
- Automatically backfills 500 TSETMC trading sessions of closing prices for every complete-market symbol. This covers every supported RSI, EMA, and MACD period, including the maximum MACD slow-plus-signal lookback. Historical closes are adjusted onto the newest price scale by chaining TSETMC's previous-close field across corporate actions; later eligible daily closes are appended once and feed RSI, EMA, and MACD dynamically.
- Backfills 60 trading sessions of every non-technical Strategy metric from TSETMC price/value and client-type history: trading value, price power, real-money flow, per-capita real buy/sell values, real buy power, and money-flow quality. Historical free-float turnover is marked as estimated because it uses the latest available share count and free-float percentage; newly archived daily values are exact.
- Adds an independent latest-saved-data switch to the Stocks, Watchlist, and Strategy tabs. Each symbol uses its own newest daily SQLite snapshot, so the previous close remains available before the next market session populates live values.
- Archives refreshed watchlist symbols under the same 12:30/18:00 session rules, including symbols that are not part of the main stock catalogue.
- Stores persistent symbol notes in SQLite. Notes support importance levels from 1 to 5, editing, deletion, per-symbol history, and an all-symbol overview grouped by symbol.
- Uses a responsive glass-style interface with Persian typography and right-to-left controls.

### All Stocks

- Reuses the Stocks tab's complete column set, sorting, filters, industry grouping, column selector, dollar view, notes, history charts, TSETMC links, and watchlist actions.
- Discovers ordinary TSE/IFB equities plus leveraged, equity, sector, mixed, government and non-precious commodity ETFs. Fixed-income and gold/silver funds, derivatives, debt securities, rights, raw commodity certificates and symbols ending in digits remain excluded.
- Finalizes ordinary, leveraged, equity and sector instruments with the first eligible request at or after 12:30 Tehran time; supported extended-session commodity funds are finalized at or after 18:00.
- Keeps the previous finalized rows visible until the new phase has been fetched completely and published atomically.
- Stores an independent daily row for every resolved symbol in `all_stock_daily_snapshots`; stale previous-market-day responses remain visible as the latest row but are not archived under a new date.
- Provides a manual online-refresh button that updates the displayed SQLite rows atomically without creating extra daily archive records or changing the once-per-day close rules.

### Markets

- Shows a compact cross-market overview above the charts: US dollar, NIMA negotiated-market dollar, 18-karat gold, global gold and silver ounces, global copper per metric ton, silver-bullion and copper-cathode certificates, plus IME rebar, zinc-ingot, and iron-ore-pellet certificate prices.
- Prefers Rahavard365's live last-trade WebSocket feed for listed prices. The US-dollar card never falls back to Rahavard's stale historical trade row; other assets may use their current `last_trade` response when no broadcast quote is available.
- Shows the latest net real-money flow for all gold funds, all silver funds, exchange-listed fixed-income funds, and the stock market. Fixed-income flow uses its direct TSETMC group row; dedicated fund groups are omitted from the scrollable industry panel to avoid duplication.
- Shows a dedicated market-value panel with aggregate TSE/IFB/base-market
  capitalization in billions of US dollars from Chartix/TSETMC and the retail
  trading value reported by TradersArena.
- Reads Rahavard365 asset and commodity-fund data through the Flask backend, and uses Yahoo Finance for the global copper futures quote.
- Retrieves public intraday market series from TradersArena through the Flask backend.
- Shows six responsive SVG charts covering buy/sell order value, last-trade price distribution, stock money flow, positive/negative breadth, current order and queue value, and market excitement. The order chart includes the buy-to-sell percentage, while price-distribution bars show both count and share plus aggregate positive/negative percentages.
- Stores one updatable SQLite snapshot per Tehran day containing the latest
  free-dollar quote, share-only market trading value, aggregate dollar market
  capitalization,
  combined retail trading value, all overview money flows, and every
  non-gold/non-silver industry money flow. Each of the three market-value cards
  can open its saved daily history chart.
- Limits line charts to the regular 09:00–12:30 Tehran stock-market session.
- Supports on-demand refresh while preserving the previous in-memory dataset if a live refresh fails.
- Automatically checks the Stocks, All Stocks, Watchlist, Stock Strategy, and Markets datasets every two minutes in the background, regardless of the active tab. All Stocks checks are database-only after that day's eligible close phase has been finalized.

### Commodities

- Reads the commodity-to-symbol list from `data/commodity_catalog.json`.
- Uses Iran Mercantile Exchange trade reports for the volume-weighted price on the latest available trade date. Other rows identify the price basis and provider individually.
- Iranian power and naphtha prices come from Iran Energy Exchange. LME cash settlement prices prefer the exchange's official Cash Ask table, with Westmetall as a dated fallback. Certificate prices use Rahavard or BourseEye, Malaysian palm oil uses MPOC, Brent futures use Yahoo Finance, and the two agricultural FOB references use MOSTAGRO.
- Unavailable international assessments link to their original publishers, including ICIS, Argus and Fastmarkets. These reference links do not provide a numeric feed. Access to some assessments requires a publisher subscription. Product grade, delivery basis, currency and publication date must match before a feed can populate that row.
- Loads saved quotes from SQLite first. The dashboard server refreshes prices every hour, and the open dashboard reloads the commodity table on an hourly interval after the tab has been visited. The refresh button triggers an on-demand update. If a source fails, the last valid quote stays visible.
- Stores each product's last received quote per market date in `commodity_daily_quotes`. Price changes compare against the latest earlier market date, so intraday updates keep the prior daily close as their baseline. Steel-product ratios appear beside prices and use the previous daily prices of both products. Changes show absolute and percentage differences and the actual date interval. Existing latest quotes seed the history when refreshed; comparisons remain unavailable until an earlier observation exists.
- Shows numeric quotes and a source icon in a separate column. A dash in the price cell indicates that a numeric quote is unavailable, and the icon opens the product's reference page.

## Data endpoints

| Endpoint | Purpose |
|---|---|
| `/market-expectations` | Option-based market-expectation analysis |
| `/order-book` | Live five-level buy/sell orders from TSETMC; accepts `ins_code` or an exact `symbol` |
| `/saved-option-strategies` | Reads saved covered-call positions with `GET` and registers a position with `POST` |
| `/saved-option-strategies/<id>` | Removes a saved covered-call position with `DELETE` |
| `/option-bases` | Underlying-symbol discovery and option-root mapping |
| `/stocks` | SQLite-backed online stock catalogue and trading indicators; use `use_saved_data=1` for each symbol's latest daily snapshot |
| `/stocks/history` | Latest archived daily stock rows; accepts optional `date=YYYY-MM-DD` and `symbol=...` filters |
| `/all-stocks` | Complete equity catalogue from SQLite; automatically starts only an eligible, not-yet-finalized daily close phase |
| `/all-stocks/history` | Complete-market daily archive; accepts optional `date=YYYY-MM-DD` and `symbol=...` filters |
| `/stock-watchlist` | Persistent watchlist collection: `GET` reads rows, `POST` adds a symbol, `GET ?refresh=1` refreshes live data, and `GET ?use_saved_data=1` reads latest snapshots |
| `/stock-watchlist/<symbol>` | Removes a watchlist symbol with `DELETE` |
| `/stock-notes` | Reads all notes or one symbol's notes with `GET`; creates a persistent note with `POST` |
| `/stock-notes/<id>` | Updates a note with `PUT` or removes it with `DELETE` |
| `/stock-strategy` | Evaluates enabled stock-strategy rules against current or latest saved rows and archived daily averages |
| `/watch-market` | Cross-market price/money-flow overview plus six intraday Markets-tab charts; use `refresh=1` to force a live refresh |
| `/watch-market/history` | Newest saved daily cross-market snapshots; accepts an optional `limit` |
| `/commodities` | Commodity catalogue and saved quote cache; use `refresh=1` for an on-demand online refresh |
| `/data` | Preserved data service for the former Market view |
| `/spread-data` | Preserved Bull Call Spread data and calculations |

Local snapshots are stored in:

- `data/trade_value_snapshot.json`
- `data/order_book_snapshot.json`

The latest configured and complete-market catalogues, the daily
`stock_daily_snapshots` and `all_stock_daily_snapshots` archives, adjusted
`stock_price_history`, `stock_strategy_history`, and the daily
`market_daily_snapshots` archive are stored in `data/stocks.db`. Each
archived stock row includes Gregorian and Jalali trade dates, the capture time,
session type, and the complete stock-row payload. Market snapshots keep the
latest value received during each Tehran calendar day.
The browser requests a stock refresh every two minutes while always keeping the
current database rows visible. The backend cache interval defaults to five
minutes for ordinary non-forced requests and can be changed with
`STOCK_DATA_CACHE_SECONDS`. Request `/stocks?refresh=1` to start a forced
background refresh.

## Requirements

- Python 3.10 or later
- Internet access when live market data is required

## Installation

```powershell
git clone https://github.com/reza-mohammadvand/Stocks.git
cd Stocks
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

## Running the application

### Windows Command Prompt

Open CMD in the project directory and run:

```cmd
run.cmd
```

The launcher uses the project's `.venv`, creates it when needed, installs any
missing requirements, and starts the server without opening a browser. The
default port is `5050`. A different port can be passed directly:

```cmd
run.cmd 6060
```

Then open `http://127.0.0.1:5050` (or the selected port) in a browser.

### Manual start

The default application port is `5050`:

```powershell
python app.py
```

Open:

```text
http://127.0.0.1:5050
```

To use another port in PowerShell:

```powershell
$env:STOCK_DASHBOARD_PORT = "6060"
python app.py
```

Enable Flask debug mode only during local development:

```powershell
$env:STOCK_DASHBOARD_DEBUG = "1"
python app.py
```

On Linux or macOS:

```bash
STOCK_DASHBOARD_PORT=6060 python app.py
```

## Project structure

```text
Stocks/
|-- app.py                         # Flask app and market-data services
|-- run.cmd                        # One-command Windows CMD launcher
|-- requirements.txt               # Python dependencies
|-- templates/
|   |-- indextest.html             # Current dashboard interface
|   `-- index.html                 # Preserved legacy view
|-- static/
|   |-- scripttest.js              # Current UI behaviour and analysis logic
|   |-- script.js                  # Preserved legacy UI script
|   |-- style.css                  # Base styles
|   |-- theme.css                  # Current glass theme and responsive layout
|   |-- Stocks.png                 # Hero image for the Stocks tab
|   |-- Options.png                # Hero image for the Options tab
|   |-- fonts/
|   |   |-- Vazirmatn-Variable.woff2
|   |   `-- OFL-Vazirmatn.txt
|   |-- logo.png
|   `-- iransans.ttf
`-- data/
    |-- stock_symbols.json          # Ordered symbol allow-list
    |-- stocks.db                    # SQLite stock catalogue and update metadata
    |-- trade_value_snapshot.json
    `-- order_book_snapshot.json
```

## Disclaimer

This project is an analysis and educational tool. It does not execute trades and does not constitute investment advice.
