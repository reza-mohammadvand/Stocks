"""Build an independent two-year archive for the featured Stocks tab.

The generated SQLite database is deliberately not referenced by app.py.  It
contains raw TSETMC daily price/client-type data, current instrument metadata,
derived dashboard metrics, default technical indicators, industry-relative
returns, total-index history, and explicit estimation/availability flags.

Usage:
    python build_two_year_stock_database.py
    python build_two_year_stock_database.py --workers 4
    python build_two_year_stock_database.py --refresh
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable

import jdatetime

import app as stock_app


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


ROOT = Path(__file__).resolve().parent
DEFAULT_DATABASE = ROOT / "data" / "stocks_two_year_history.db"
SOURCE_DATABASE = ROOT / "data" / "stocks.db"
PRICE_HISTORY_LIMIT = 500
DEFAULT_WORKERS = 4
SCHEMA_VERSION = "1"


def two_year_cutoff(today: date) -> date:
    """Return the same calendar day two years earlier, handling leap days."""
    try:
        return today.replace(year=today.year - 2)
    except ValueError:
        return today.replace(year=today.year - 2, day=28)


def number(value: Any) -> float | None:
    return stock_app.stock_number(value)


def divide(numerator: Any, denominator: Any) -> float | None:
    numerator_value = number(numerator)
    denominator_value = number(denominator)
    if (
        numerator_value is None
        or denominator_value is None
        or denominator_value == 0
    ):
        return None
    return numerator_value / denominator_value


def percent_change(value: Any, base: Any) -> float | None:
    ratio = divide(
        (number(value) - number(base))
        if number(value) is not None and number(base) is not None
        else None,
        base,
    )
    return round(ratio * 100, 6) if ratio is not None else None


def observed_price_power_status(row: dict[str, Any]) -> str | None:
    """Classify estimated queues first, then ordinary price direction."""
    last_price = number(row.get("last_price"))
    closing_price = number(row.get("closing_price"))
    high_price = number(row.get("daily_high_price"))
    low_price = number(row.get("daily_low_price"))
    if last_price is None or closing_price is None:
        return None
    if high_price is not None and last_price == closing_price == high_price:
        return "buy_queue_neutral"
    if high_price is not None and last_price == high_price:
        return "buy_queue"
    if low_price is not None and last_price == closing_price == low_price:
        return "sell_queue_neutral"
    if low_price is not None and last_price == low_price:
        return "sell_queue"
    if last_price > closing_price:
        return "positive"
    if last_price < closing_price:
        return "negative"
    return "neutral"


def rsi_series(values: list[float], period: int = 14) -> list[float | None]:
    result: list[float | None] = [None] * len(values)
    if period < 2 or len(values) < period + 1:
        return result
    changes = [values[index] - values[index - 1] for index in range(1, len(values))]
    gains = [max(change, 0.0) for change in changes]
    losses = [max(-change, 0.0) for change in changes]
    average_gain = sum(gains[:period]) / period
    average_loss = sum(losses[:period]) / period

    def current_rsi() -> float:
        if average_loss == 0:
            return 100.0 if average_gain > 0 else 50.0
        relative_strength = average_gain / average_loss
        return 100 - (100 / (1 + relative_strength))

    result[period] = current_rsi()
    for change_index in range(period, len(changes)):
        average_gain = (
            average_gain * (period - 1) + gains[change_index]
        ) / period
        average_loss = (
            average_loss * (period - 1) + losses[change_index]
        ) / period
        result[change_index + 1] = current_rsi()
    return result


def ema_series(values: list[float], period: int) -> list[float | None]:
    return stock_app.calculate_stock_ema_series(values, period)


def macd_series(
    values: list[float],
    fast_period: int = 12,
    slow_period: int = 26,
    signal_period: int = 9,
) -> tuple[list[float | None], list[float | None], list[float | None]]:
    fast = ema_series(values, fast_period)
    slow = ema_series(values, slow_period)
    macd: list[float | None] = [None] * len(values)
    valid_indexes: list[int] = []
    compact: list[float] = []
    for index, (fast_value, slow_value) in enumerate(zip(fast, slow)):
        if fast_value is None or slow_value is None:
            continue
        macd[index] = fast_value - slow_value
        valid_indexes.append(index)
        compact.append(macd[index])
    compact_signal = ema_series(compact, signal_period)
    signal: list[float | None] = [None] * len(values)
    histogram: list[float | None] = [None] * len(values)
    for index, signal_value in zip(valid_indexes, compact_signal):
        if signal_value is None:
            continue
        signal[index] = signal_value
        histogram[index] = macd[index] - signal_value
    return macd, signal, histogram


def trailing_values(
    rows: list[dict[str, Any]],
    index: int,
    field: str,
    limit: int,
    *,
    allow_negative: bool = False,
) -> list[float]:
    values: list[float] = []
    for previous in reversed(rows[:index]):
        value = number(previous.get(field))
        if value is None or value == 0 or (value < 0 and not allow_negative):
            continue
        values.append(value)
        if len(values) >= limit:
            break
    return values


def trailing_average(
    rows: list[dict[str, Any]],
    index: int,
    field: str,
    limit: int = 30,
    *,
    allow_negative: bool = False,
) -> tuple[float | None, int]:
    values = trailing_values(
        rows,
        index,
        field,
        limit,
        allow_negative=allow_negative,
    )
    return (sum(values) / len(values), len(values)) if values else (None, 0)


def return_series(values: list[float], sessions: int) -> list[float | None]:
    result: list[float | None] = [None] * len(values)
    for index in range(sessions, len(values)):
        starting = values[index - sessions]
        if starting > 0:
            result[index] = (values[index] / starting - 1) * 100
    return result


def fetch_price_history(ins_code: str) -> list[dict[str, Any]]:
    """Fetch 500 TSETMC sessions while retaining priceFirst and raw fields."""
    payload = stock_app.fetch_tsetmc_json(
        "https://cdn.tsetmc.com/api/ClosingPrice/"
        f"GetClosingPriceDailyList/{ins_code}/{PRICE_HISTORY_LIMIT}",
        attempts=3,
    )
    raw_rows = payload.get("closingPriceDaily") or []
    parsed: list[dict[str, Any]] = []
    for item in raw_rows if isinstance(raw_rows, list) else []:
        if not isinstance(item, dict):
            continue
        trade_date = stock_app.normalize_stock_market_date(item.get("dEven"))
        closing_price = number(item.get("pClosing"))
        if not trade_date or closing_price is None or closing_price <= 0:
            continue
        parsed.append({
            "trade_date": trade_date,
            "market_time": stock_app.stock_integer(item.get("hEven")),
            "first_price": number(item.get("priceFirst")),
            "last_price": number(item.get("pDrCotVal")),
            "closing_price": closing_price,
            "yesterday_price": number(item.get("priceYesterday")),
            "daily_high_price": number(item.get("priceMax")),
            "daily_low_price": number(item.get("priceMin")),
            "trade_count": number(item.get("zTotTran")),
            "trade_volume": number(item.get("qTotTran5J")),
            "trade_value": number(item.get("qTotCap")),
        })

    parsed.sort(key=lambda item: item["trade_date"], reverse=True)
    parsed = parsed[:PRICE_HISTORY_LIMIT]
    cumulative_adjustment = 1.0
    adjusted: list[dict[str, Any]] = []
    for index, item in enumerate(parsed):
        adjusted.append({
            **item,
            "adjusted_closing_price": round(
                item["closing_price"] * cumulative_adjustment,
                6,
            ),
        })
        if index + 1 >= len(parsed):
            continue
        older_closing = parsed[index + 1]["closing_price"]
        yesterday_price = item.get("yesterday_price")
        if yesterday_price and yesterday_price > 0 and older_closing > 0:
            cumulative_adjustment *= yesterday_price / older_closing
    return adjusted


def fetch_client_history(ins_code: str) -> list[dict[str, Any]]:
    """Fetch complete daily real/legal values, volumes, and participant counts."""
    by_date: dict[str, dict[str, Any]] = {}
    errors: list[BaseException] = []
    try:
        payload = stock_app.fetch_tsetmc_json(
            f"https://cdn.tsetmc.com/api/ClientType/GetClientTypeHistory/{ins_code}",
            attempts=3,
        )
        raw_rows = payload.get("clientType") or []
        for item in raw_rows if isinstance(raw_rows, list) else []:
            if not isinstance(item, dict):
                continue
            trade_date = stock_app.normalize_stock_market_date(item.get("recDate"))
            if not trade_date:
                continue
            by_date[trade_date] = {
                "trade_date": trade_date,
                "real_buy_volume": number(item.get("buy_I_Volume")),
                "legal_buy_volume": number(item.get("buy_N_Volume")),
                "real_buy_value": number(item.get("buy_I_Value")),
                "legal_buy_value": number(item.get("buy_N_Value")),
                "real_buy_count": number(
                    item.get("buy_I_Count")
                    if item.get("buy_I_Count") is not None
                    else item.get("buy_CountI")
                ),
                "legal_buy_count": number(
                    item.get("buy_N_Count")
                    if item.get("buy_N_Count") is not None
                    else item.get("buy_CountN")
                ),
                "real_sell_volume": number(item.get("sell_I_Volume")),
                "legal_sell_volume": number(item.get("sell_N_Volume")),
                "real_sell_value": number(item.get("sell_I_Value")),
                "legal_sell_value": number(item.get("sell_N_Value")),
                "real_sell_count": number(
                    item.get("sell_I_Count")
                    if item.get("sell_I_Count") is not None
                    else item.get("sell_CountI")
                ),
                "legal_sell_count": number(
                    item.get("sell_N_Count")
                    if item.get("sell_N_Count") is not None
                    else item.get("sell_CountN")
                ),
            }
    except Exception as error:
        errors.append(error)

    # The legacy endpoint often contains trading dates that are absent from
    # GetClientTypeHistory.  Its 13 columns include both real/legal counts,
    # volumes, and values, so merge it rather than accepting silent gaps.
    try:
        response = stock_app.requests.get(
            f"https://old.tsetmc.com/tsev2/data/ClientType.aspx?i={ins_code}",
            headers=stock_app.TSETMC_HEADERS,
            timeout=25,
        )
        response.raise_for_status()
        for raw_row in response.text.strip().split(";"):
            fields = raw_row.split(",")
            if len(fields) < 13:
                continue
            trade_date = stock_app.normalize_stock_market_date(fields[0])
            if not trade_date:
                continue
            legacy = {
                "trade_date": trade_date,
                "real_buy_count": number(fields[1]),
                "legal_buy_count": number(fields[2]),
                "real_sell_count": number(fields[3]),
                "legal_sell_count": number(fields[4]),
                "real_buy_volume": number(fields[5]),
                "legal_buy_volume": number(fields[6]),
                "real_sell_volume": number(fields[7]),
                "legal_sell_volume": number(fields[8]),
                "real_buy_value": number(fields[9]),
                "legal_buy_value": number(fields[10]),
                "real_sell_value": number(fields[11]),
                "legal_sell_value": number(fields[12]),
            }
            existing = by_date.get(trade_date)
            if existing is None:
                by_date[trade_date] = legacy
            else:
                for key, value in legacy.items():
                    if existing.get(key) is None and value is not None:
                        existing[key] = value
    except Exception as error:
        errors.append(error)

    if not by_date and errors:
        raise RuntimeError("؛ ".join(str(error) for error in errors))
    return sorted(by_date.values(), key=lambda item: item["trade_date"], reverse=True)


def create_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        PRAGMA journal_mode=WAL;
        PRAGMA synchronous=NORMAL;
        PRAGMA foreign_keys=ON;

        CREATE TABLE IF NOT EXISTS metadata (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS instruments (
            symbol TEXT PRIMARY KEY,
            ins_code TEXT NOT NULL,
            company TEXT,
            industry TEXT,
            category TEXT,
            session_type TEXT,
            share_count_current REAL,
            floating_share_percent_current REAL,
            floating_share_source TEXT,
            source_updated_at TEXT,
            price_history_count INTEGER NOT NULL DEFAULT 0,
            client_history_count INTEGER NOT NULL DEFAULT 0,
            first_trade_date TEXT,
            last_trade_date TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            error TEXT
        );

        CREATE TABLE IF NOT EXISTS daily_history (
            symbol TEXT NOT NULL,
            ins_code TEXT NOT NULL,
            trade_date TEXT NOT NULL,
            trade_date_jalali TEXT NOT NULL,
            market_time INTEGER,
            company TEXT,
            industry TEXT,
            session_type TEXT,
            is_closed INTEGER NOT NULL DEFAULT 0,
            market_status TEXT NOT NULL DEFAULT 'traded',

            first_price REAL,
            last_price REAL,
            closing_price REAL,
            adjusted_closing_price REAL,
            yesterday_price REAL,
            daily_high_price REAL,
            daily_low_price REAL,
            daily_upper_price REAL,
            daily_lower_price REAL,
            last_price_change_percent REAL,
            closing_price_change_percent REAL,

            trade_count REAL,
            trade_volume REAL,
            trade_value REAL,
            share_count_used REAL,
            floating_share_percent_used REAL,
            floating_share_count_used REAL,
            market_value REAL,
            market_value_is_estimated INTEGER NOT NULL DEFAULT 1,

            real_buy_volume REAL,
            legal_buy_volume REAL,
            real_buy_value REAL,
            legal_buy_value REAL,
            real_buy_count REAL,
            legal_buy_count REAL,
            real_sell_volume REAL,
            legal_sell_volume REAL,
            real_sell_value REAL,
            legal_sell_value REAL,
            real_sell_count REAL,
            legal_sell_count REAL,
            client_values_are_estimated INTEGER NOT NULL DEFAULT 0,
            real_buy_share_percent REAL,
            real_sell_share_percent REAL,

            price_power INTEGER,
            price_power_status TEXT,
            price_power_status_is_estimated INTEGER NOT NULL DEFAULT 1,
            trade_to_float_percent REAL,
            trade_to_float_is_estimated INTEGER NOT NULL DEFAULT 1,
            real_money_flow REAL,
            money_flow_quality REAL,
            real_buy_per_capita REAL,
            real_sell_per_capita REAL,
            real_buy_power REAL,

            average_trade_value_previous_30 REAL,
            average_trade_volume_previous_30 REAL,
            trade_value_ratio_to_average_30 REAL,
            suspicious_volume_ratio_30 REAL,
            average_trade_to_float_previous_30 REAL,
            average_real_money_flow_previous_30 REAL,
            real_money_flow_positive_streak INTEGER,
            average_real_buy_per_capita_previous_30 REAL,
            average_real_buy_power_previous_30 REAL,

            rsi_14 REAL,
            ema_20 REAL,
            ema_50 REAL,
            ema_20_50_cross INTEGER,
            macd_12_26 REAL,
            macd_signal_9 REAL,
            macd_histogram REAL,

            return_10d REAL,
            return_30d REAL,
            industry_average_return_10d REAL,
            industry_average_return_30d REAL,
            below_industry_average_10d REAL,
            below_industry_average_30d REAL,
            market_index_return_10d REAL,
            market_index_return_30d REAL,

            order_book_buy_value REAL,
            order_book_buy_volume REAL,
            order_book_buy_count REAL,
            order_book_sell_value REAL,
            order_book_sell_volume REAL,
            order_book_sell_count REAL,
            order_book_available INTEGER NOT NULL DEFAULT 0,
            daily_limits_available INTEGER NOT NULL DEFAULT 0,

            fetched_at TEXT NOT NULL,
            source TEXT NOT NULL,
            PRIMARY KEY (symbol, trade_date),
            FOREIGN KEY (symbol) REFERENCES instruments(symbol)
        );

        CREATE INDEX IF NOT EXISTS idx_two_year_history_date
        ON daily_history(trade_date DESC);
        CREATE INDEX IF NOT EXISTS idx_two_year_history_industry_date
        ON daily_history(industry, trade_date DESC);

        CREATE TABLE IF NOT EXISTS market_index_history (
            index_key TEXT NOT NULL,
            ins_code TEXT NOT NULL,
            index_name TEXT NOT NULL,
            trade_date TEXT NOT NULL,
            trade_date_jalali TEXT NOT NULL,
            closing_value REAL NOT NULL,
            return_10d REAL,
            return_30d REAL,
            source TEXT NOT NULL,
            fetched_at TEXT NOT NULL,
            PRIMARY KEY(index_key, trade_date)
        );

        CREATE TABLE IF NOT EXISTS free_dollar_history (
            trade_date TEXT PRIMARY KEY,
            trade_date_jalali TEXT,
            price_toman REAL NOT NULL,
            source TEXT NOT NULL,
            fetched_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sync_log (
            symbol TEXT PRIMARY KEY,
            started_at TEXT,
            completed_at TEXT,
            price_rows INTEGER NOT NULL DEFAULT 0,
            client_rows INTEGER NOT NULL DEFAULT 0,
            stored_rows INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL,
            error TEXT
        );
        """
    )
    daily_columns = {
        row[1]
        for row in connection.execute("PRAGMA table_info(daily_history)").fetchall()
    }
    if "is_closed" not in daily_columns:
        connection.execute(
            "ALTER TABLE daily_history "
            "ADD COLUMN is_closed INTEGER NOT NULL DEFAULT 0"
        )
    if "market_status" not in daily_columns:
        connection.execute(
            "ALTER TABLE daily_history "
            "ADD COLUMN market_status TEXT NOT NULL DEFAULT 'traded'"
        )


def instrument_rows() -> tuple[list[dict[str, Any]], dict[str, str]]:
    symbols = stock_app.load_stock_symbols()
    current_rows, metadata = stock_app.read_stock_database()
    by_symbol = {
        stock_app.normalize_symbol(row.get("symbol")): row
        for row in current_rows
    }
    result = []
    for position, symbol in enumerate(symbols):
        normalized = stock_app.normalize_symbol(symbol)
        row = dict(by_symbol.get(normalized) or {})
        row.update({"symbol": symbol, "position": position})
        result.append(row)
    return result, metadata


def resolve_missing_instrument(row: dict[str, Any]) -> dict[str, Any]:
    if str(row.get("ins_code") or "").strip():
        return row
    info = stock_app.find_stock_instrument(row["symbol"]) or {}
    if not info:
        return row
    sector = info.get("sector") or {}
    row.update({
        "ins_code": str(info.get("insCode") or "").strip(),
        "company": row.get("company") or stock_app.clean_stock_text(info.get("lVal30")),
        "industry": row.get("industry") or stock_app.clean_stock_text(sector.get("lSecVal")),
        "share_count": row.get("share_count") or number(info.get("etfIssuedUnit")) or number(info.get("zTitad")),
        "floating_share_percent": (
            row.get("floating_share_percent")
            if row.get("floating_share_percent") is not None
            else number(info.get("kAjCapValCpsIdx"))
        ),
    })
    stock_app.apply_stock_floating_share_override(row)
    return row


def fetch_symbol_bundle(row: dict[str, Any], cutoff: str) -> dict[str, Any]:
    started_at = datetime.now(stock_app.IRAN_TIMEZONE).isoformat()
    row = resolve_missing_instrument(dict(row))
    ins_code = str(row.get("ins_code") or "").strip()
    if not ins_code:
        raise ValueError(f"شناسه TSETMC برای {row['symbol']} پیدا نشد.")
    price_rows = [
        item for item in fetch_price_history(ins_code)
        if item["trade_date"] >= cutoff
    ]
    client_rows = [
        item
        for item in fetch_client_history(ins_code)
        if item.get("trade_date") and item["trade_date"] >= cutoff
    ]
    return {
        "instrument": row,
        "prices": price_rows,
        "clients": client_rows,
        "started_at": started_at,
        "completed_at": datetime.now(stock_app.IRAN_TIMEZONE).isoformat(),
    }


def calculate_symbol_rows(bundle: dict[str, Any]) -> list[dict[str, Any]]:
    instrument = bundle["instrument"]
    prices = sorted(bundle["prices"], key=lambda item: item["trade_date"])
    clients = {
        item["trade_date"]: item
        for item in bundle["clients"]
        if item.get("trade_date")
    }
    share_count = number(instrument.get("share_count"))
    floating_percent = number(instrument.get("floating_share_percent"))
    floating_count = (
        share_count * floating_percent / 100
        if share_count and share_count > 0 and floating_percent and floating_percent > 0
        else None
    )
    fetched_at = bundle["completed_at"]
    rows: list[dict[str, Any]] = []

    for price in prices:
        market_day = date.fromisoformat(price["trade_date"])
        session_type = (
            "extended"
            if stock_app.normalize_symbol(instrument["symbol"])
            in {
                stock_app.normalize_symbol(value)
                for value in stock_app.STOCK_EXTENDED_SESSION_SYMBOLS
            }
            else "standard"
        )
        if (number(price.get("trade_count")) or 0) == 0:
            rows.append({
                "symbol": instrument["symbol"],
                "ins_code": str(instrument.get("ins_code") or ""),
                "trade_date": price["trade_date"],
                "trade_date_jalali": jdatetime.date.fromgregorian(
                    date=market_day
                ).strftime("%Y-%m-%d"),
                "market_time": price.get("market_time"),
                "company": instrument.get("company"),
                "industry": instrument.get("industry"),
                "session_type": session_type,
                "is_closed": 1,
                "market_status": "closed",
                "trade_count": 0,
                "market_value_is_estimated": 0,
                "client_values_are_estimated": 0,
                "price_power_status_is_estimated": 0,
                "trade_to_float_is_estimated": 0,
                "order_book_available": 0,
                "daily_limits_available": 0,
                "fetched_at": fetched_at,
                "source": "tsetmc_two_year_backfill",
            })
            continue

        client = clients.get(price["trade_date"], {})
        trade_value = number(price.get("trade_value"))
        trade_volume = number(price.get("trade_volume"))
        real_buy_volume = number(client.get("real_buy_volume"))
        legal_buy_volume = number(client.get("legal_buy_volume"))
        real_sell_volume = number(client.get("real_sell_volume"))
        legal_sell_volume = number(client.get("legal_sell_volume"))

        def side_share(real_volume: float | None, legal_volume: float | None) -> float | None:
            if real_volume is None or real_volume < 0:
                return None
            denominator = (
                trade_volume
                if trade_volume is not None and trade_volume > 0
                else (
                    real_volume + legal_volume
                    if legal_volume is not None and legal_volume >= 0
                    else None
                )
            )
            return divide(real_volume, denominator)

        real_buy_share = side_share(real_buy_volume, legal_buy_volume)
        real_sell_share = side_share(real_sell_volume, legal_sell_volume)
        real_buy_value = number(client.get("real_buy_value"))
        legal_buy_value = number(client.get("legal_buy_value"))
        real_sell_value = number(client.get("real_sell_value"))
        legal_sell_value = number(client.get("legal_sell_value"))
        values_estimated = 0
        if real_buy_value is None and trade_value is not None and real_buy_share is not None:
            real_buy_value = trade_value * real_buy_share
            values_estimated = 1
        if real_sell_value is None and trade_value is not None and real_sell_share is not None:
            real_sell_value = trade_value * real_sell_share
            values_estimated = 1

        real_money_flow = (
            real_buy_value - real_sell_value
            if real_buy_value is not None and real_sell_value is not None
            else None
        )
        real_buy_count = number(client.get("real_buy_count"))
        real_sell_count = number(client.get("real_sell_count"))
        real_buy_per_capita = divide(real_buy_value, real_buy_count)
        real_sell_per_capita = divide(real_sell_value, real_sell_count)
        real_buy_power = divide(real_buy_per_capita, real_sell_per_capita)
        last_price = number(price.get("last_price"))
        closing_price = number(price.get("closing_price"))
        price_power = (
            1 if last_price is not None and closing_price is not None and last_price > closing_price
            else (
                -1 if last_price is not None and closing_price is not None and last_price < closing_price
                else (0 if last_price is not None and closing_price is not None else None)
            )
        )
        row = {
            **price,
            "symbol": instrument["symbol"],
            "ins_code": str(instrument.get("ins_code") or ""),
            "trade_date_jalali": jdatetime.date.fromgregorian(date=market_day).strftime("%Y-%m-%d"),
            "company": instrument.get("company"),
            "industry": instrument.get("industry"),
            "session_type": session_type,
            "is_closed": 0,
            "market_status": "traded",
            "last_price_change_percent": percent_change(last_price, price.get("yesterday_price")),
            "closing_price_change_percent": percent_change(closing_price, price.get("yesterday_price")),
            "share_count_used": share_count,
            "floating_share_percent_used": floating_percent,
            "floating_share_count_used": floating_count,
            "market_value": closing_price * share_count if closing_price and share_count else None,
            "real_buy_volume": real_buy_volume,
            "legal_buy_volume": legal_buy_volume,
            "real_buy_value": real_buy_value,
            "legal_buy_value": legal_buy_value,
            "real_buy_count": real_buy_count,
            "legal_buy_count": number(client.get("legal_buy_count")),
            "real_sell_volume": real_sell_volume,
            "legal_sell_volume": legal_sell_volume,
            "real_sell_value": real_sell_value,
            "legal_sell_value": legal_sell_value,
            "real_sell_count": real_sell_count,
            "legal_sell_count": number(client.get("legal_sell_count")),
            "client_values_are_estimated": values_estimated,
            "real_buy_share_percent": real_buy_share * 100 if real_buy_share is not None else None,
            "real_sell_share_percent": real_sell_share * 100 if real_sell_share is not None else None,
            "price_power": price_power,
            "trade_to_float_percent": (
                trade_volume / floating_count * 100
                if trade_volume is not None and floating_count
                else None
            ),
            "real_money_flow": real_money_flow,
            "money_flow_quality": (
                real_money_flow / trade_value * 100
                if real_money_flow is not None and trade_value and trade_value > 0
                else None
            ),
            "real_buy_per_capita": real_buy_per_capita,
            "real_sell_per_capita": real_sell_per_capita,
            "real_buy_power": real_buy_power,
            "fetched_at": fetched_at,
            "source": "tsetmc_two_year_backfill",
        }
        row["price_power_status"] = observed_price_power_status(row)
        rows.append(row)

    active_rows = [row for row in rows if not row.get("is_closed")]
    adjusted_values = [
        float(row["adjusted_closing_price"])
        for row in active_rows
    ]
    rsi = rsi_series(adjusted_values, 14)
    ema20 = ema_series(adjusted_values, 20)
    ema50 = ema_series(adjusted_values, 50)
    macd, signal, histogram = macd_series(adjusted_values)
    returns10 = return_series(adjusted_values, 10)
    returns30 = return_series(adjusted_values, 30)

    for index, row in enumerate(active_rows):
        average_trade_value, _ = trailing_average(active_rows, index, "trade_value")
        average_trade_volume, _ = trailing_average(active_rows, index, "trade_volume")
        average_turnover, _ = trailing_average(active_rows, index, "trade_to_float_percent")
        average_flow, _ = trailing_average(
            active_rows,
            index,
            "real_money_flow",
            allow_negative=True,
        )
        average_buy_per_capita, _ = trailing_average(
            active_rows,
            index,
            "real_buy_per_capita",
        )
        average_buy_power, _ = trailing_average(
            active_rows,
            index,
            "real_buy_power",
        )
        streak = 0
        for candidate in reversed(active_rows[: index + 1]):
            flow = number(candidate.get("real_money_flow"))
            if flow is None or flow <= 0:
                break
            streak += 1
        cross = None
        if index > 0 and ema20[index] is not None and ema50[index] is not None:
            previous_fast = ema20[index - 1]
            previous_slow = ema50[index - 1]
            if previous_fast is not None and previous_slow is not None:
                cross = (
                    1 if previous_fast <= previous_slow and ema20[index] > ema50[index]
                    else (-1 if previous_fast >= previous_slow and ema20[index] < ema50[index] else 0)
                )
        row.update({
            "average_trade_value_previous_30": average_trade_value,
            "average_trade_volume_previous_30": average_trade_volume,
            "trade_value_ratio_to_average_30": divide(row.get("trade_value"), average_trade_value),
            "suspicious_volume_ratio_30": divide(row.get("trade_volume"), average_trade_volume),
            "average_trade_to_float_previous_30": average_turnover,
            "average_real_money_flow_previous_30": average_flow,
            "real_money_flow_positive_streak": streak,
            "average_real_buy_per_capita_previous_30": average_buy_per_capita,
            "average_real_buy_power_previous_30": average_buy_power,
            "rsi_14": rsi[index],
            "ema_20": ema20[index],
            "ema_50": ema50[index],
            "ema_20_50_cross": cross,
            "macd_12_26": macd[index],
            "macd_signal_9": signal[index],
            "macd_histogram": histogram[index],
            "return_10d": returns10[index],
            "return_30d": returns30[index],
        })
    return rows


DAILY_COLUMNS = [
    "symbol", "ins_code", "trade_date", "trade_date_jalali", "market_time",
    "company", "industry", "session_type", "is_closed", "market_status",
    "first_price", "last_price",
    "closing_price", "adjusted_closing_price", "yesterday_price",
    "daily_high_price", "daily_low_price", "daily_upper_price",
    "daily_lower_price", "last_price_change_percent",
    "closing_price_change_percent", "trade_count", "trade_volume",
    "trade_value", "share_count_used", "floating_share_percent_used",
    "floating_share_count_used", "market_value", "market_value_is_estimated",
    "real_buy_volume", "legal_buy_volume", "real_buy_value", "legal_buy_value",
    "real_buy_count", "legal_buy_count", "real_sell_volume", "legal_sell_volume",
    "real_sell_value", "legal_sell_value", "real_sell_count", "legal_sell_count",
    "client_values_are_estimated", "real_buy_share_percent",
    "real_sell_share_percent", "price_power", "price_power_status",
    "price_power_status_is_estimated", "trade_to_float_percent",
    "trade_to_float_is_estimated", "real_money_flow", "money_flow_quality",
    "real_buy_per_capita", "real_sell_per_capita", "real_buy_power",
    "average_trade_value_previous_30", "average_trade_volume_previous_30",
    "trade_value_ratio_to_average_30", "suspicious_volume_ratio_30",
    "average_trade_to_float_previous_30", "average_real_money_flow_previous_30",
    "real_money_flow_positive_streak", "average_real_buy_per_capita_previous_30",
    "average_real_buy_power_previous_30", "rsi_14", "ema_20", "ema_50",
    "ema_20_50_cross", "macd_12_26", "macd_signal_9", "macd_histogram",
    "return_10d", "return_30d", "industry_average_return_10d",
    "industry_average_return_30d", "below_industry_average_10d",
    "below_industry_average_30d", "market_index_return_10d",
    "market_index_return_30d", "order_book_buy_value", "order_book_buy_volume",
    "order_book_buy_count", "order_book_sell_value", "order_book_sell_volume",
    "order_book_sell_count", "order_book_available", "daily_limits_available",
    "fetched_at", "source",
]


def insert_bundle(connection: sqlite3.Connection, bundle: dict[str, Any]) -> int:
    instrument = bundle["instrument"]
    rows = calculate_symbol_rows(bundle)
    symbol = instrument["symbol"]
    normalized_overrides = stock_app.normalized_stock_floating_share_overrides()
    float_source = (
        "manual_override"
        if stock_app.normalize_symbol(symbol) in normalized_overrides
        else "tsetmc_current"
    )
    values = []
    defaults = {
        "market_value_is_estimated": 1,
        "price_power_status_is_estimated": 1,
        "trade_to_float_is_estimated": 1,
        "order_book_available": 0,
        "daily_limits_available": 0,
    }
    for row in rows:
        values.append(tuple(row.get(column, defaults.get(column)) for column in DAILY_COLUMNS))

    with connection:
        # The parent row must exist before inserting daily rows because foreign
        # key enforcement is enabled for this standalone archive.
        connection.execute(
            """
            INSERT INTO instruments (symbol, ins_code, status)
            VALUES (?, ?, 'running')
            ON CONFLICT(symbol) DO UPDATE SET
                ins_code=excluded.ins_code,
                status='running',
                error=NULL
            """,
            (symbol, str(instrument.get("ins_code") or "")),
        )
        connection.execute("DELETE FROM daily_history WHERE symbol = ?", (symbol,))
        connection.execute(
            f"""
            INSERT INTO daily_history ({', '.join(DAILY_COLUMNS)})
            VALUES ({', '.join('?' for _ in DAILY_COLUMNS)})
            """,
            values[0],
        ) if len(values) == 1 else connection.executemany(
            f"""
            INSERT INTO daily_history ({', '.join(DAILY_COLUMNS)})
            VALUES ({', '.join('?' for _ in DAILY_COLUMNS)})
            """,
            values,
        )
        connection.execute(
            """
            INSERT INTO instruments (
                symbol, ins_code, company, industry, category, session_type,
                share_count_current, floating_share_percent_current,
                floating_share_source, source_updated_at, price_history_count,
                client_history_count, first_trade_date, last_trade_date,
                status, error
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'complete', NULL)
            ON CONFLICT(symbol) DO UPDATE SET
                ins_code=excluded.ins_code,
                company=excluded.company,
                industry=excluded.industry,
                category=excluded.category,
                session_type=excluded.session_type,
                share_count_current=excluded.share_count_current,
                floating_share_percent_current=excluded.floating_share_percent_current,
                floating_share_source=excluded.floating_share_source,
                source_updated_at=excluded.source_updated_at,
                price_history_count=excluded.price_history_count,
                client_history_count=excluded.client_history_count,
                first_trade_date=excluded.first_trade_date,
                last_trade_date=excluded.last_trade_date,
                status='complete', error=NULL
            """,
            (
                symbol,
                str(instrument.get("ins_code") or ""),
                instrument.get("company"),
                instrument.get("industry"),
                instrument.get("category"),
                rows[0]["session_type"] if rows else "standard",
                number(instrument.get("share_count")),
                number(instrument.get("floating_share_percent")),
                float_source,
                bundle["completed_at"],
                len(bundle["prices"]),
                len(bundle["clients"]),
                rows[0]["trade_date"] if rows else None,
                rows[-1]["trade_date"] if rows else None,
            ),
        )
        connection.execute(
            """
            INSERT INTO sync_log (
                symbol, started_at, completed_at, price_rows, client_rows,
                stored_rows, status, error
            ) VALUES (?, ?, ?, ?, ?, ?, 'complete', NULL)
            ON CONFLICT(symbol) DO UPDATE SET
                started_at=excluded.started_at,
                completed_at=excluded.completed_at,
                price_rows=excluded.price_rows,
                client_rows=excluded.client_rows,
                stored_rows=excluded.stored_rows,
                status='complete', error=NULL
            """,
            (
                symbol,
                bundle["started_at"],
                bundle["completed_at"],
                len(bundle["prices"]),
                len(bundle["clients"]),
                len(rows),
            ),
        )
    return len(rows)


def mark_error(
    connection: sqlite3.Connection,
    row: dict[str, Any],
    started_at: str,
    error: BaseException,
) -> None:
    completed_at = datetime.now(stock_app.IRAN_TIMEZONE).isoformat()
    message = str(error)[:2000]
    with connection:
        connection.execute(
            """
            INSERT INTO instruments (symbol, ins_code, status, error)
            VALUES (?, ?, 'error', ?)
            ON CONFLICT(symbol) DO UPDATE SET status='error', error=excluded.error
            """,
            (row["symbol"], str(row.get("ins_code") or ""), message),
        )
        connection.execute(
            """
            INSERT INTO sync_log (symbol, started_at, completed_at, status, error)
            VALUES (?, ?, ?, 'error', ?)
            ON CONFLICT(symbol) DO UPDATE SET
                started_at=excluded.started_at,
                completed_at=excluded.completed_at,
                status='error', error=excluded.error
            """,
            (row["symbol"], started_at, completed_at, message),
        )


def store_market_index(connection: sqlite3.Connection, cutoff: str) -> dict[str, dict[str, float | None]]:
    fetched_at = datetime.now(stock_app.IRAN_TIMEZONE).isoformat()
    points = [
        point
        for point in stock_app.fetch_market_index_history(PRICE_HISTORY_LIMIT)
        if point["trade_date"] >= cutoff
    ]
    points.sort(key=lambda item: item["trade_date"])
    values = [float(point["closing_value"]) for point in points]
    returns10 = return_series(values, 10)
    returns30 = return_series(values, 30)
    records = []
    by_date: dict[str, dict[str, float | None]] = {}
    for index, point in enumerate(points):
        market_day = date.fromisoformat(point["trade_date"])
        records.append((
            stock_app.MARKET_INDEX_KEY,
            stock_app.MARKET_INDEX_INS_CODE,
            stock_app.MARKET_INDEX_NAME,
            point["trade_date"],
            jdatetime.date.fromgregorian(date=market_day).strftime("%Y-%m-%d"),
            point["closing_value"],
            returns10[index],
            returns30[index],
            "tsetmc_index_history",
            fetched_at,
        ))
        by_date[point["trade_date"]] = {
            "return_10d": returns10[index],
            "return_30d": returns30[index],
        }
    with connection:
        connection.executemany(
            """
            INSERT INTO market_index_history (
                index_key, ins_code, index_name, trade_date,
                trade_date_jalali, closing_value, return_10d, return_30d,
                source, fetched_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(index_key, trade_date) DO UPDATE SET
                closing_value=excluded.closing_value,
                return_10d=excluded.return_10d,
                return_30d=excluded.return_30d,
                fetched_at=excluded.fetched_at
            """,
            records,
        )
    return by_date


def copy_dollar_history(connection: sqlite3.Connection, cutoff: str) -> int:
    if not SOURCE_DATABASE.exists():
        return 0
    source = sqlite3.connect(SOURCE_DATABASE)
    source.row_factory = sqlite3.Row
    try:
        records = source.execute(
            """
            SELECT trade_date, trade_date_jalali, free_dollar_price, captured_at
            FROM market_daily_snapshots
            WHERE trade_date >= ? AND free_dollar_price IS NOT NULL
            ORDER BY trade_date
            """,
            (cutoff,),
        ).fetchall()
    finally:
        source.close()
    with connection:
        connection.executemany(
            """
            INSERT INTO free_dollar_history (
                trade_date, trade_date_jalali, price_toman, source, fetched_at
            ) VALUES (?, ?, ?, 'existing_market_snapshot', ?)
            ON CONFLICT(trade_date) DO UPDATE SET
                price_toman=excluded.price_toman,
                fetched_at=excluded.fetched_at
            """,
            [
                (
                    row["trade_date"],
                    row["trade_date_jalali"],
                    row["free_dollar_price"],
                    row["captured_at"],
                )
                for row in records
            ],
        )
    return len(records)


def update_industry_and_index_metrics(
    connection: sqlite3.Connection,
    index_by_date: dict[str, dict[str, float | None]],
) -> None:
    records = connection.execute(
        """
        SELECT symbol, trade_date, industry, is_closed, return_10d, return_30d
        FROM daily_history
        ORDER BY trade_date, industry, symbol
        """
    ).fetchall()
    groups10: dict[tuple[str, str], list[float]] = defaultdict(list)
    groups30: dict[tuple[str, str], list[float]] = defaultdict(list)
    for row in records:
        if row["is_closed"]:
            continue
        industry = stock_app.clean_stock_text(row["industry"])
        if not industry:
            continue
        if row["return_10d"] is not None:
            groups10[(row["trade_date"], industry)].append(row["return_10d"])
        if row["return_30d"] is not None:
            groups30[(row["trade_date"], industry)].append(row["return_30d"])
    averages10 = {key: sum(values) / len(values) for key, values in groups10.items()}
    averages30 = {key: sum(values) / len(values) for key, values in groups30.items()}
    updates = []
    for row in records:
        if row["is_closed"]:
            updates.append((
                None, None, None, None, None, None,
                row["symbol"], row["trade_date"],
            ))
            continue
        industry = stock_app.clean_stock_text(row["industry"])
        key = (row["trade_date"], industry)
        average10 = averages10.get(key)
        average30 = averages30.get(key)
        index_values = index_by_date.get(row["trade_date"], {})
        updates.append((
            average10,
            average30,
            average10 - row["return_10d"]
            if average10 is not None and row["return_10d"] is not None
            else None,
            average30 - row["return_30d"]
            if average30 is not None and row["return_30d"] is not None
            else None,
            index_values.get("return_10d"),
            index_values.get("return_30d"),
            row["symbol"],
            row["trade_date"],
        ))
    with connection:
        connection.executemany(
            """
            UPDATE daily_history SET
                industry_average_return_10d=?,
                industry_average_return_30d=?,
                below_industry_average_10d=?,
                below_industry_average_30d=?,
                market_index_return_10d=?,
                market_index_return_30d=?
            WHERE symbol=? AND trade_date=?
            """,
            updates,
        )


def refresh_observed_price_power_statuses(connection: sqlite3.Connection) -> None:
    """Rebuild estimated historical labels without another network backfill."""
    records = connection.execute(
        """
        SELECT symbol, trade_date, is_closed, last_price, closing_price,
               daily_high_price, daily_low_price
        FROM daily_history
        """
    ).fetchall()
    updates = [
        (
            None if row["is_closed"] else observed_price_power_status(dict(row)),
            row["symbol"],
            row["trade_date"],
        )
        for row in records
    ]
    with connection:
        connection.executemany(
            """
            UPDATE daily_history
            SET price_power_status=?, price_power_status_is_estimated=1
            WHERE symbol=? AND trade_date=?
            """,
            updates,
        )


def store_metadata(
    connection: sqlite3.Connection,
    *,
    cutoff: str,
    symbol_count: int,
    dollar_rows: int,
) -> None:
    now = datetime.now(stock_app.IRAN_TIMEZONE).isoformat()
    counts = connection.execute(
        """
        SELECT COUNT(1), COUNT(DISTINCT symbol), MIN(trade_date), MAX(trade_date)
        FROM daily_history
        """
    ).fetchone()
    limitations = {
        "market_value": "estimated_with_current_share_count",
        "trade_to_float_percent": "estimated_with_current_share_count_and_float",
        "price_power_status": "estimated_from_observed_daily_high_low_in_requested_priority",
        "daily_price_limits": "unavailable_historically",
        "five_level_order_book": "unavailable_historically",
        "free_dollar_history": "only_existing_project_snapshots_were_copied",
        "zero_trade_days": "stored_as closed rows; all market and derived values are null",
        "custom_strategy_periods": "calculate_from_raw_history; default 10/14/20/30/50/12-26-9 fields are materialized",
    }
    metadata = {
        "schema_version": SCHEMA_VERSION,
        "created_or_updated_at": now,
        "timezone": "Asia/Tehran",
        "requested_start_date": cutoff,
        "requested_end_date": datetime.now(stock_app.IRAN_TIMEZONE).date().isoformat(),
        "requested_symbol_count": str(symbol_count),
        "stored_symbol_count": str(counts[1] or 0),
        "stored_daily_row_count": str(counts[0] or 0),
        "stored_min_trade_date": str(counts[2] or ""),
        "stored_max_trade_date": str(counts[3] or ""),
        "copied_free_dollar_days": str(dollar_rows),
        "price_source": "TSETMC ClosingPriceDailyList",
        "client_type_source": "TSETMC ClientType history",
        "index_source": "TSETMC IndexB2History",
        "limitations_json": json.dumps(limitations, ensure_ascii=False),
        "used_by_application": "false",
    }
    with connection:
        connection.executemany(
            """
            INSERT INTO metadata(key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value=excluded.value
            """,
            metadata.items(),
        )


def validate_database(connection: sqlite3.Connection, expected_symbols: int) -> dict[str, Any]:
    result = dict(
        connection.execute(
            """
            SELECT
                COUNT(1) AS daily_rows,
                COUNT(DISTINCT symbol) AS symbols,
                MIN(trade_date) AS first_date,
                MAX(trade_date) AS last_date,
                SUM(CASE WHEN real_money_flow IS NOT NULL THEN 1 ELSE 0 END) AS flow_rows,
                SUM(CASE WHEN rsi_14 IS NOT NULL THEN 1 ELSE 0 END) AS rsi_rows,
                SUM(CASE WHEN macd_signal_9 IS NOT NULL THEN 1 ELSE 0 END) AS macd_rows,
                SUM(CASE WHEN trade_to_float_percent IS NOT NULL THEN 1 ELSE 0 END) AS float_rows
            FROM daily_history
            """
        ).fetchone()
    )
    result["complete_symbols"] = connection.execute(
        "SELECT COUNT(1) FROM instruments WHERE status='complete'"
    ).fetchone()[0]
    result["error_symbols"] = connection.execute(
        "SELECT COUNT(1) FROM instruments WHERE status='error'"
    ).fetchone()[0]
    result["expected_symbols"] = expected_symbols
    result["closed_rows"] = connection.execute(
        "SELECT COUNT(1) FROM daily_history WHERE is_closed=1"
    ).fetchone()[0]
    database_path = connection.execute("PRAGMA database_list").fetchone()[2]
    result["database_size_bytes"] = Path(database_path).stat().st_size
    result["daily_column_count"] = len(
        connection.execute("PRAGMA table_info(daily_history)").fetchall()
    )
    result["market_index_rows"] = connection.execute(
        "SELECT COUNT(1) FROM market_index_history"
    ).fetchone()[0]
    result["free_dollar_rows"] = connection.execute(
        "SELECT COUNT(1) FROM free_dollar_history"
    ).fetchone()[0]
    result["price_power_status_counts"] = {
        row[0] or "missing": row[1]
        for row in connection.execute(
            """
            SELECT price_power_status, COUNT(1)
            FROM daily_history
            GROUP BY price_power_status
            ORDER BY COUNT(1) DESC
            """
        ).fetchall()
    }
    result["lowest_price_coverage"] = [
        {
            "symbol": row[0],
            "price_rows": row[1],
            "client_rows": row[2],
            "first_date": row[3],
        }
        for row in connection.execute(
            """
            SELECT symbol, price_history_count, client_history_count,
                   first_trade_date
            FROM instruments
            ORDER BY price_history_count ASC, symbol ASC
            LIMIT 8
            """
        ).fetchall()
    ]
    result["integrity_check"] = connection.execute("PRAGMA integrity_check").fetchone()[0]
    return result


def build_database(
    database_path: Path,
    workers: int,
    refresh: bool,
    selected_symbols: set[str] | None = None,
) -> dict[str, Any]:
    today = datetime.now(stock_app.IRAN_TIMEZONE).date()
    cutoff = two_year_cutoff(today).isoformat()
    instruments, source_metadata = instrument_rows()
    if selected_symbols:
        instruments = [
            row for row in instruments
            if stock_app.normalize_symbol(row["symbol"]) in selected_symbols
        ]
    database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database_path)
    connection.row_factory = sqlite3.Row
    create_schema(connection)

    completed = {
        row[0]
        for row in connection.execute(
            "SELECT symbol FROM instruments WHERE status='complete'"
        ).fetchall()
    }
    if refresh:
        completed.clear()
    pending = [row for row in instruments if row["symbol"] not in completed]
    print(
        f"Database: {database_path}\n"
        f"Cutoff: {cutoff} | Symbols: {len(instruments)} | "
        f"Pending: {len(pending)} | Workers: {workers}",
        flush=True,
    )

    total_stored = 0
    errors = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as executor:
        futures = {
            executor.submit(fetch_symbol_bundle, row, cutoff): row
            for row in pending
        }
        for completed_count, future in enumerate(as_completed(futures), start=1):
            source_row = futures[future]
            started_at = datetime.now(stock_app.IRAN_TIMEZONE).isoformat()
            try:
                bundle = future.result()
                stored = insert_bundle(connection, bundle)
                total_stored += stored
                print(
                    f"[{completed_count}/{len(pending)}] {source_row['symbol']}: "
                    f"{stored} daily rows",
                    flush=True,
                )
            except Exception as error:  # keep other symbols resumable
                errors += 1
                mark_error(connection, source_row, started_at, error)
                print(
                    f"[{completed_count}/{len(pending)}] {source_row['symbol']}: "
                    f"ERROR {error}",
                    file=sys.stderr,
                    flush=True,
                )

    print("Updating index and cross-sectional industry metrics...", flush=True)
    index_by_date = store_market_index(connection, cutoff)
    update_industry_and_index_metrics(connection, index_by_date)
    refresh_observed_price_power_statuses(connection)
    dollar_rows = copy_dollar_history(connection, cutoff)
    store_metadata(
        connection,
        cutoff=cutoff,
        symbol_count=len(instruments),
        dollar_rows=dollar_rows,
    )
    validation = validate_database(connection, len(instruments))
    validation["newly_stored_rows"] = total_stored
    validation["run_errors"] = errors
    validation["source_last_update"] = source_metadata.get("last_successful_update")
    connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    connection.close()
    return validation


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build an independent two-year database for featured stocks."
    )
    parser.add_argument(
        "--database",
        type=Path,
        default=DEFAULT_DATABASE,
        help=f"Output SQLite path (default: {DEFAULT_DATABASE})",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=DEFAULT_WORKERS,
        help="Concurrent TSETMC symbol requests (default: 4)",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Refetch symbols that were already completed.",
    )
    parser.add_argument(
        "--symbol",
        action="append",
        default=[],
        help="Build only one symbol; may be supplied multiple times.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    selected = {
        stock_app.normalize_symbol(symbol)
        for symbol in args.symbol
        if stock_app.normalize_symbol(symbol)
    } or None
    started = time.monotonic()
    validation = build_database(
        args.database.resolve(),
        max(1, min(args.workers, 12)),
        args.refresh,
        selected,
    )
    validation["elapsed_seconds"] = round(time.monotonic() - started, 2)
    print(json.dumps(validation, ensure_ascii=False, indent=2), flush=True)
    return 0 if validation["error_symbols"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
