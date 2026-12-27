# Stock Market Watch

Stock Market Watch is a Persian, right-to-left dashboard for analysing the Iranian stock market. The current application uses options data to estimate market expectations for underlying stocks and includes a separate stock catalogue that can be expanded with additional indicators over time.

## Current interface

The dashboard has nine main tabs:

- **Stocks**, the default first tab, reads immediately from SQLite and refreshes company, industry, and market-value data from TSETMC in the background.
- **All Stocks** covers the complete TSETMC equity universe plus selected ETFs and serves finalized daily rows from SQLite.
- **Watchlist** stores a persistent user-selected subset of symbols.
- **Stock Strategy** restores saved screening settings but waits for Run Filter before its first execution. Periodic refresh starts screening only after that manual run.
- **Option Strategy** shows a covered-call table with sortable columns and filters for symbols and days to expiry.
- **Options** presents option-based market-expectation analysis.
- **Monthly Reports** discovers ordinary equity symbols automatically, including new IPOs, with sortable sales growth, annual sales forecasts, expected net margin, net profit, expected P/E and P/S alongside company and report metadata. It supports symbol search and a manual report refresh.
- **Commodities** lists products and their related stock symbols, with latest available prices, dates, units, and source links.
- **Markets** presents six intraday Tehran-market charts today and is structured to expand with currency, gold, silver, copper, and other cross-market data.

The former Market and Bull Spread views are no longer shown in the interface. Their data retrieval, processing logic, and endpoints remain in the project for future use.

## Features

### Options

The Options and Option Strategy tabs share the same market-expectations response and 30-second refresh. The covered-call table uses call contracts from that response and shows a dash when a valid first bid is unavailable.

Covered-call profit percentage uses an underlying purchase cost of `underlying price × 1.012`: `(strike + bid premium − adjusted purchase cost) / (adjusted purchase cost − bid premium) × 100`. The same percentage feeds the minimum-profit filter, effective annual return and manual calculator. Other displayed metrics retain their own formulas. A compact button to the right of each option symbol opens the five-level TSETMC order book, refreshed every five seconds while the dialog is open. Failed requests retain the visible orders with a short warning; closing the dialog stops polling.

The covered-call table also supports a temporary cost-basis mode. Enter one underlying symbol and a per-share cost in rials, then Apply. Only that underlying's contracts are shown, every table formula and the underlying-price column use the entered cost, and profit percentage skips the `1.012` multiplier. Live option quotes continue refreshing. Sorting, the profit filter and effective annual returns use the recalculated values. Return to normal restores live underlying prices and the prior underlying filter. This mode does not modify saved positions or source quotes.

The covered-call filters include a minimum effective annual return entered as a percentage. Contracts pass when their calculated effective return is greater than or equal to that threshold; an empty input disables this filter. The profit-limit percentage column is no longer displayed.

Option Strategy also stores user-entered covered-call positions in SQLite. Registration accepts the underlying purchase price, call sale price, call symbol, underlying units and sold contract count. Contract size is verified through TSETMC. The My Strategies dialog shows breakeven, current underlying price, strike, profit/loss, cost reduction, fixed strategy return and expiry, with edit, removal and manual refresh controls. Edit reuses the registration form, prefills its saved values, and updates the same record; changing only the numbers does not require live quotes. Its quotes update every 60 seconds from the shared option dataset, using last-trade prices. The option leg is calculated as sold contracts × contract size × (sale price − current option price).

- Retrieves live Market Watch and best-order data from TSETMC.
- Detects option symbols and maps them to their underlying stocks.
- Calculates break-even distance, weighted averages, and effective returns.
- Shows the nearest expiries for every underlying symbol.
- Ranks options by their share of traded value, including leverage and moneyness status.
- From December 26, 2026, option-burning fallback ranges are ±5% for ordinary stocks, rights and ETFs, and ±8% for leveraged equity funds. Actual TSETMC daily limits take precedence, preserving the base-market yellow/orange/red boards' ±3%/±2%/±1% limits and negotiated-market exceptions. The server includes each underlying's resolved range in the shared response; the browser fallback follows the same dated policy. Historical stock queues and price-power charts continue using each saved session's actual ceiling/floor; earlier sessions are not rewritten with today's limits.
- Filters contracts by minimum traded value and minimum leverage, with independent call/put toggles that can also be enabled together.
- Supports symbol search, expiry-day filters, sorting, and calculation details.
- Keeps the last successful dataset visible during refresh and replaces it only after a new response is ready.
- Refreshes market-expectation data automatically.

### Monthly Reports

The report universe follows the project's complete TSETMC equity catalogue;
Folad and Kachad remain fallback seeds. New ordinary-stock listings are registered
with their authoritative instrument identifiers automatically, without editing
Python or restarting the server. Cached catalogue changes are checked at most
once a minute when the tab is loaded. Each manual **Refresh** additionally checks
the live market-watch catalogue in the background, so a new IPO can be included
before the complete-stock tab's scheduled daily close update. Cached rows load
without an online catalogue request. Funds, options, rights and secondary
numbered instruments are excluded from this company-report universe. Existing
registered symbols and their stored reports survive a temporary discovery failure.

Each symbol uses its own fiscal metadata, monthly reports, income statements,
market cap, forecasts, margins, and expected valuation. New symbols appear with
empty report fields until their reports are fetched; source gaps remain visible
in the incomplete-data dialog. Opening an uninitialized report database
bootstraps BourseView data once. Subsequent visits immediately read SQLite; the
**Refresh** button checks reports in a background worker. Existing rows remain
visible during refresh and source failures. The
displayed update date is the last successful refresh, using the Tehran calendar day without a time of day. Table widths adapt to the available space, units appear below headings, and header hover does not move or restyle their contents.

The refresh status shows completed/total progress and a final count of updated,
skipped and incomplete symbols. A missing detailed sales report is a per-symbol
issue: it is recorded in the issues dialog and later symbols continue processing.
It is not displayed as a batch-stopping failure after the whole list completes.
Provider-wide authentication or quota failures are reported separately and stop
further requests. Completed batch counters persist across server restarts, and a
temporary failure while polling progress does not cancel polling or clear rows.

Refreshes first check each symbol's public filings. Complete cached reports with
no unseen monthly or income-statement announcement are skipped after that single
listing request, including in the default zero-day mode. Filing IDs, publication
times and titles detect new reports and corrections to older periods. Download
checkpoints are saved only after successful report downloads; existing complete
rows bootstrap their checkpoints from the previously saved filings. New symbols
and incomplete/failed rows are retried to fill missing data. Dollar-file changes
still recalculate forecasts locally. A bulk market-watch quote refresh updates
market caps and P/E/P/S independently of whether reports need downloading.

`data/monthly_report_exclusions.json` is the editable exclusion list, initially
`[]`. Add display-symbol strings to hide them and omit them from report refreshes.
Changes take effect on the next tab load or refresh without a restart; removing
a symbol from this list re-enables it. Historical reports are retained. If the
file is unreadable or invalid, the last valid exclusions are retained, including
across restarts, with a short warning. Selected-symbol refresh still applies only
to selected symbols; with no selection it includes every active discovered symbol.

`data/monthly_report_excluded_industries.json` excludes entire industries from
this report tab and its refresh jobs, including future IPOs: banks and credit
institutions; insurance and pension funds; multi-industry holding companies;
real-estate development and property; and investment companies. The industry is
kept in the report database, normalized against the official catalogue labels,
and applied together with symbol exclusions. A new IPO's unknown industry is
resolved from TSETMC instrument metadata during online discovery; with active
industry exclusions it waits for classification before becoming eligible.
Excluded companies' stored reports are retained, and other dashboard tabs are
unaffected. Removing an industry from the file re-enables its companies. Invalid
files retain the last valid rules across restarts.

Each row has a selection checkbox. Refresh targets selected symbols, or all
enabled symbols when nothing is selected; the select-all checkbox also clears
the selection. The refresh lookback defaults to zero (check the latest available
report and fill missing source periods). A positive number checks announcements
published during that many preceding days, including corrections to older
periods. Publication timestamps and official tracking numbers come first from
BourseView's public filings JSON, cross-checked against Codal. Its latest 50
filings are used when they cover the requested window; older windows fall back
to the paginated official Codal search API. An unavailable or insufficient
source is reported rather than silently treated as having no announcements.
Lookback refreshes also recognize newly published income statements, even when
no new monthly sales report was published. Their announcement dates do not
replace the monthly report's period or publication timestamp.
Sales figures continue to come from BourseView. Raw filings and Codal responses
are stored alongside the report data. The available public
sales response covers a rolling set of months; previously saved months are
retained. A lookback with no new announcements preserves the row's successful
update time and values.

The table shows the reporting month and successful update time per symbol.
Fiscal year ends are displayed as a Persian day and month (for example,
`۲۹ اسفند`), with the full fiscal date preserved for sorting and tooltips.
Publication timestamps remain stored for lookback searches but have no table
column. Growth percentages are displayed as rounded whole numbers; calculations
and sorting retain their original precision. The latest-report switch filters
for the **previous calendar month's** reporting period in Tehran: Dey shows
Azar, and Farvardin shows Esfand of the previous year. The incomplete-data
dialog lists affected symbols, missing columns, and the causes, including
missing comparison months and source failures. Column units appear inline.

All received company metadata, fiscal-year metadata, and monthly sales/production
responses are stored in the separate `data/monthly_reports.db` SQLite database.
Normalized monthly values are upserted by symbol, metric, year, and month. New
reports and revisions update derived results without deleting older months.
Changed raw responses are retained; identical responses reuse the stored payload
and update its last-seen timestamp. This database is ignored by Git and is
independent of `data/stocks.db`.

- Sales calculations use **the actual monthly report's fiscal-YTD grand total**, retrieved through BourseView's authenticated `/productions/report` JSON endpoint (`periodicity=m`, `as_reported=true`, `currency=IRR`, 24 periods). The explicit sales grand-total row (`productionItemKey=4002`, `productKey=999999`) is used once; product rows are never added to it. Its million-rial unit is validated and normalized to rials.
- Public `/stockMonthlyRevenue` chart data is retained for reference but is **never treated as cumulative report data**. Actual report totals are stored under the separate `report_cumulative_sales` metric. If detailed reports cannot be retrieved, the UI reports that gap instead of calculating from chart values.
- Standalone monthly sales are `this report's cumulative grand total - previous report's cumulative grand total`, with the first month of each company's fiscal year using its cumulative figure directly. Prior-year comparisons use the corresponding actual prior-year report totals from the 24-period response and saved history.
- After a fiscal year-end change, historical monthly and quarterly statements retain their own reported fiscal-month counters. A new fiscal year's first month/quarter resets independently of today's calendar. The prior-year YTD comparison sums standalone sales across the same calendar-month window as the current fiscal YTD, so an 11-month period is not compared with an old 8-month cumulative report. Incomplete history for such a window is reported rather than silently mixing periods.
- Financial-YTD sales growth: `(latest cumulative sales / same-period previous-year cumulative sales - 1) * 100`. This equals the ratio of summed standalone monthly differences when all months are available, without repeatedly adding cumulative totals. A missing intermediate month does not invalidate this direct cumulative comparison.
- Monthly sales growth: `(latest standalone monthly sales / previous standalone monthly sales - 1) * 100`. Missing adjacent cumulative figures leave monthly sales/growth blank; fiscal-year resets never subtract the previous year's final cumulative amount.
- **Expected annual sales** adds actual fiscal-YTD sales to a sequential dollar-normalized forecast through fiscal year-end. For target month `t`, forecast sales are `previous month's sales / previous month's dollar rate * (1 + weighted growth) * target month's dollar rate`. Weighted growth is `50% * the same calendar month's prior-year dollar-sales growth + 50% * arithmetic mean of the preceding 12 monthly dollar-sales growth rates`. Dollar-sales growth is `(sales_t / dollar_t) / (sales_(t-1) / dollar_(t-1)) - 1`. Cap each positive rate above 50% at 50% before using it in either weighted component; negative rates retain their actual values. Each newly predicted growth rate enters the next month's rolling 12-month window and replaces its oldest observation. Forecasts follow each company's fiscal calendar; at fiscal year-end the annual figure equals actual reported sales. Missing required history or dollar prices, nonpositive historical denominators, and negative monthly sales produce a dash and an explanation instead of a partial annual total. Monthly source prices, USD amounts, raw/applied growth rates, all rolling-window observations, predicted monthly sales and subtotals are retained for audit. Net profit and expected P/E use the recalculated annual sales.
- **Monthly dollar inputs** come from the user-maintained `Dollar.xlsx` in the project root: years across the first row and Persian month names down the first column. The `av` row is ignored. Save monthly edits to that same file; the next Monthly Reports load or refresh detects changed contents and recomputes cached forecasts without fetching reports again or changing their source-update dates. Valid rates and their source sheet/cell are stored in `monthly_dollar_rates` inside `data/monthly_reports.db`. Blank/zero/invalid required prices are never guessed. A temporarily unreadable file keeps the last successfully imported rates with a visible issue until it can be read again; the workbook itself is never rewritten by the application.
- **Expected P/S** is market cap divided by expected annual sales, using unrounded amounts in the same currency. It is persisted with the cached valuation, appears as the last sortable column, and recalculates when reports, market cap or dollar inputs change. It remains available when net-margin data is missing; missing inputs or zero annual sales produce a dash.
- **Expected net profit margin (%)** uses `50% * latest quarter's net margin + 30% * arithmetic mean of the last four consecutive quarter margins + 20% * the next fiscal quarter's margin one year earlier`. The seasonal quarter is derived from the income-statement calendar, independently of the latest monthly sales report. The API `/statements/income` is requested with `periodicity=q`, `as_reported=true`, `consolidated=false`, `currency=IRR`, sixteen periods, and actual scenarios. This provides the predecessor cumulative statement needed to derive twelve standalone quarters even when the oldest quarter is not the first fiscal quarter. Sales (item 44), gross profit (item 52), and net profit (item 66) come from the same nonconsolidated income statements; cumulative year-to-date amounts are differenced to standalone quarters, with the first fiscal quarter used directly. The denominator is quarterly statement sales, never monthly production-report sales. Losses and zero net income remain valid, while missing consecutive quarters, missing prior cumulative statements, fiscal-year changes, or nonpositive sales produce a dash and an explanation instead of changing the weights. Raw responses and normalized cumulative statements are retained in `quarterly_income` within `data/monthly_reports.db`. The summary preserves all four independent quarterly margins and each weighted component; the displayed percentage has two decimal places and sorts at full precision.
- **Margin outlier adjustment:** compare the three raw components before weighting. A positive component at least twice each of the other two is checked against the arithmetic mean of the latest twelve consecutive standalone quarterly net margins. If it is strictly more than 1.5 times that positive twelve-quarter mean, replace it with the gross margin of the same quarter. For the four-quarter component, apply both tests to the original four-quarter net-margin mean; the replacement is the arithmetic mean of those same four quarters' gross margins. Gross margin is gross profit divided by statement sales, not operating profit. All decisions use the original components, and the 50/30/20 weights stay unchanged. Missing twelve-quarter history or gross profit retains the original value with an issue; a nonpositive reference mean also produces an issue rather than an ambiguous percentage comparison. Original values, replacement values, periods, and the twelve-quarter reference are persisted and shown in the margin tooltip. On unchanged filings, an outstanding history check fetches only income statements once per latest quarter and calculation version. Previously cached gross profit is recovered from raw statements, and cached valuations are recalculated locally when this rule changes.
- **Net profit** is the expected annual sales multiplied by the expected net margin divided by 100. It is stored in rials and displayed in HEMAT. **Expected P/E** divides the row's market cap by that expected net profit, using unrounded amounts in the same currency. Both columns sort at full precision and are recalculated/stored with report updates and cache migrations. Zero profit produces a dash for P/E with an explanation; negative profit produces the negative ratio defined by the formula. Missing inputs remain blank. A missing new market-cap response uses the same last positive cached market cap as the displayed market-value column.
- The derived monthly breakdown is persisted in the summary, while original API responses and source amounts remain unchanged. Versioned calculation migration recomputes existing summaries without fetching data again or changing their source-update timestamps. Negative monthly differences are retained as calculated and reported in the incomplete-data dialog.
- Fiscal-year boundaries come from company metadata; incomplete comparisons and nonpositive denominators show a dash.
- Market cap is fetched from the same public company API and displayed in HEMAT (10^13 rials).
- `GET /monthly-reports` reads the cached row and refresh status; `GET /monthly-reports?refresh=1` starts a refresh. Repeated clicks cannot create overlapping workers.
- `POST /monthly-reports/refresh` accepts `{"days": 7, "symbols": ["فولاد", "کچاد"]}`. `days: 0` is the normal mode; an empty `symbols` list means all enabled symbols. Invalid selections are rejected rather than widening the refresh scope.
- Public metadata uses anonymous requests. Detailed reports require an authorized BourseView account. The application reads `BOURSEVIEW_USERNAME` / `BOURSEVIEW_PASSWORD` environment variables, or the current user's Windows Credential Manager generic credential `StockDashboard/BourseView`. Account credentials are kept outside the repository and SQLite; authenticated session cookies remain in memory. Normal Mofid sign-in, CSRF fields, and the BourseView callback are used. A login that requires manual verification stops and reports the need for user action.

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
- Large Stocks, All Stocks, Stock Strategy and covered-call tables keep the complete dataset in memory while mounting only rows near the viewport. Search, industry grouping, sorting, counts and exports still use all matching rows. The frozen header/symbol controller updates only the necessary scroll offsets, and Persian number formatters are reused between cells.
- Price and strategy history coverage scans run in background workers and are throttled to once per five minutes for an unchanged symbol universe. Page and catalogue requests do not wait for those scans. Live quote refresh intervals remain unchanged.
- Keeps the stock-table header visible inside a height-limited, vertically scrollable table area.
- Lets users hide or restore columns; the selection is saved in browser storage.
- Includes a persistent watchlist tab where symbols can be added directly from the Stocks table or removed from the Watchlist. Watchlist rows are stored in SQLite, reuse the full stock-column set, and remain available after a page refresh.
- Includes a Strategy tab that combines enabled filters with AND logic and can run against either the curated top-stock list or the complete-market universe. Trading value uses a configurable multiple of its N-day average (default 1×/30 days), and suspicious volume uses the same model with a 3×/30-day default. Trading value, free-float turnover, real buy power, suspicious volume, and money-flow quality use fixed greater-than-or-equal comparisons; real-money flow supports positive-day streaks and comparison with its N-day average. Daily averages use the selected universe's SQLite snapshots, report partial history, and exclude zero or missing values.
- Adds an industry-relative growth rule that calculates each symbol's N-session closing-price return, compares it with the simple average return of its own industry, and keeps symbols below that average while reporting the percentage-point gap.
- Adds quick buy-queue and sell-queue rankings in the Strategy toolbar. Both support live or previous-day data, rank by queue value, and show traded value, traded share of total value, and consecutive queue days.
- The Strategy tab's latest-saved-data switch also controls both queue rankings. Saved mode reads each symbol's latest complete daily snapshot without requesting live quotes or mixing live fields into the calculation. The separate previous-day queue switch takes precedence and excludes today's snapshots. Queue history uses complete daily snapshots rather than adjusted-price or indicator-only backfills.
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
