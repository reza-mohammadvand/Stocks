"""Cached public BourseView monthly reports, isolated from the trading database."""

import hashlib
import json
import logging
import math
import re
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import jdatetime
import requests
from bourseview_auth import BourseViewAuth, BourseViewAuthError
from income_statement_metrics import MARGIN_WARNINGS, calculate_expected_net_margin, parse_income_statements
from monthly_dollar_rates import DEFAULT_DOLLAR_FILE, DollarRateError, MonthlyDollarRateSource
from monthly_sales_forecast import forecast_dollar_sales


IRAN_TIMEZONE = timezone(timedelta(hours=3, minutes=30))
API_ROOT = "https://bv.emofid.com/gateway"
CODAL_SEARCH_URL = "https://search.codal.ir/api/search/v2/q"
AUTHENTICATED_ENDPOINTS = {"/productions/report", "/statements/income"}
MONTHLY_REPORT_INSTRUMENTS = (
    {"symbol": "فولاد", "company": "فولاد مبارکه اصفهان", "isin": "IRO1FOLD0001"},
    {"symbol": "کچاد", "company": "معدنی‌وصنعتی‌چادرملو", "isin": "IRO1CHML0001"},
)
METRICS = {"مبلغ فروش": "sales_amount", "مقدار فروش": "sales_volume", "مقدار تولید": "production_volume"}
MONTH_NAMES = ("فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور", "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند")
CALCULATION_VERSION = "gross-outlier-twelve-quarter-margin-v10"
WARNING_MESSAGES = {
    **MARGIN_WARNINGS,
    "missing_previous_month": "مبلغ فروش ماه قبل موجود نیست.",
    "invalid_previous_month_base": "فروش ماه قبل صفر یا منفی است؛ رشد ماهیانه قابل محاسبه نیست.",
    "unknown_fiscal_year": "اطلاعات سال مالی شرکت دریافت نشده است.",
    "incomplete_fiscal_period": "فروش برخی ماه‌های سال مالی یا دوره مشابه سال قبل موجود نیست.",
    "invalid_fiscal_comparison_base": "فروش دوره مشابه سال قبل صفر یا منفی است؛ رشد تجمعی قابل محاسبه نیست.",
    "no_report": "گزارش فروش معتبر دریافت نشده است.",
    "negative_monthly_difference": "در برخی ماه‌ها مبلغ تجمعی از ماه قبل کمتر است و تفاضل فروش ماهانه منفی می‌شود؛ دادهٔ تجمعی این ماه‌ها نیاز به بررسی دارد.",
    "missing_forecast_history": "تاریخچهٔ فروش مستقل لازم برای رشد دلاری ماه مشابه سال قبل یا میانگین رشد ۱۲ماهه کامل نیست.",
    "missing_dollar_rate": "قیمت دلار یکی از ماه‌های لازم در فایل Dollar.xlsx خالی، نامعتبر یا ناموجود است.",
    "missing_forecast_anchor": "فروش مستقل آخرین ماه برای شروع برآورد سالیانه قابل محاسبه نیست.",
    "invalid_forecast_base": "فروش ماه مبنای سال قبل صفر یا منفی است یا فروش ماه بعد منفی است؛ نسبت برآورد معتبر نیست.",
    "invalid_forecast_value": "مقدار برآورد سالیانه معتبر نیست.",
    "zero_expected_profit": "سود خالص انتظاری صفر است؛ P/E انتظاری قابل محاسبه نیست.",
    "invalid_expected_profit": "حاصل محاسبهٔ سود خالص انتظاری معتبر نیست.",
    "invalid_expected_pe_market_value": "ارزش بازار معتبر برای محاسبهٔ P/E انتظاری موجود نیست.",
    "invalid_expected_pe": "حاصل محاسبهٔ P/E انتظاری معتبر نیست.",
    "zero_expected_sales": "فروش سالیانه انتظاری صفر است؛ P/S انتظاری قابل محاسبه نیست.",
    "invalid_expected_ps_market_value": "ارزش بازار معتبر برای محاسبهٔ P/S انتظاری موجود نیست.",
    "invalid_expected_ps": "حاصل محاسبهٔ P/S انتظاری معتبر نیست.",
    "incomplete_fiscal_comparison": "تاریخچهٔ فروش ماهانه برای دورهٔ مشابه با طول یکسان پس از تغییر سال مالی کامل نیست.",
}


def normalize_symbol(value):
    return re.sub(r"[\s\u200c\u200f]+", "", str(value or "").translate(str.maketrans("يك", "یک")))


def normalize_report_industry(value):
    text = normalize_symbol(value).translate(str.maketrans({"أ": "ا", "إ": "ا", "ؤ": "و", "ئ": "ی"}))
    key = re.sub(r"[\W_]+", "", text).lower()
    aliases = {
        "بیمهوصندوقبازنشستگی": "بیمهوصندوقبازنشستگیبهجزتامیناجتماعی",
        "شرکتهایسرمایهگذاری": "سرمایهگذاریها",
        "شرکتسرمایهگذاری": "سرمایهگذاریها",
        "هلدینگها": "شرکتهایچندرشتهایصنعتی",
        "هلدینگ": "شرکتهایچندرشتهایصنعتی",
    }
    return aliases.get(key, key)


def latin_digits(value):
    return str(value or "").translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))


def parse_jalali_timestamp(value):
    try:
        text = latin_digits(value).strip()
        date_text, _, clock = text.partition(" ")
        year, month, day = map(int, date_text.replace("-", "/").split("/"))
        date = jdatetime.date(year, month, day).togregorian()
        hour, minute, second = map(int, (clock or "00:00:00").split(":"))
        return datetime(date.year, date.month, date.day, hour, minute, second, tzinfo=IRAN_TIMEZONE)
    except (ValueError, TypeError, OverflowError):
        return None


def parse_announcements(payload, symbol):
    rows = payload if isinstance(payload, list) else payload.get("Letters") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise SourceError("فهرست گزارش‌های کدال معتبر نیست.")
    result = []
    for row in rows:
        if not isinstance(row, dict) or normalize_symbol(row.get("Symbol") or row.get("tickerfa")) != normalize_symbol(symbol):
            continue
        title = latin_digits(row.get("Title") or row.get("title"))
        if "گزارش فعالیت ماهانه" not in title or not re.search(r"دوره\s+1\s+ماهه", title):
            continue
        period = re.search(r"منتهی\s+به\s+(\d{4}/\d{2}/\d{2})", title)
        published = parse_jalali_timestamp(row.get("PublishDateTime") or f"{row.get('date', '')} {row.get('publish_time') or '00:00:00'}")
        tracing_no = row.get("TracingNo") or row.get("no")
        if not period or not published or not tracing_no:
            continue
        if parse_jalali_timestamp(period[1]) is None:
            continue
        year, month, _ = map(int, period[1].split("/"))
        result.append({"tracing_no": str(tracing_no), "year": year, "month": month,
                       "period_end": period[1], "published_at": published.isoformat(), "raw": row})
    return result


def number(value):
    if value is None or isinstance(value, bool) or value == "":
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (ValueError, TypeError, OverflowError):
        return None


def parse_income_announcements(payload, symbol):
    rows = payload if isinstance(payload, list) else payload.get("Letters") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise SourceError("فهرست اطلاعیه‌های مالی معتبر نیست.")
    result = []
    for row in rows:
        if not isinstance(row, dict) or normalize_symbol(row.get("Symbol") or row.get("tickerfa")) != normalize_symbol(symbol):
            continue
        title = normalize_symbol(row.get("Title") or row.get("title"))
        url = str(row.get("Url") or row.get("url") or "")
        is_income = bool(re.search(r"[?&]let=6(?:&|$)", url)) or "اطلاعاتوصورت" in title or "صورتسودوزیان" in title
        if not is_income or "صورت" not in title or ("مالی" not in title and "سودوزیان" not in title):
            continue
        published = parse_jalali_timestamp(row.get("PublishDateTime") or f"{row.get('date', '')} {row.get('publish_time') or '00:00:00'}")
        if published:
            result.append({"kind": "income", "published_at": published.isoformat(), "raw": row})
    return result


def announcement_fingerprints(reports):
    """Stable filing identities include corrections and income-statement releases."""
    identities = set()
    for report in reports:
        raw = report.get("raw") or {}
        identity = {"kind": report.get("kind", "monthly"),
                    "id": report.get("tracing_no") or raw.get("TracingNo") or raw.get("no"),
                    "published_at": report.get("published_at"), "period_end": report.get("period_end"),
                    "title": latin_digits(raw.get("Title") or raw.get("title")).strip(),
                    "url": raw.get("Url") or raw.get("url")}
        identities.add(hashlib.sha256(json.dumps(identity, sort_keys=True, ensure_ascii=False).encode()).hexdigest())
    return identities


def now_iso():
    return datetime.now(IRAN_TIMEZONE).isoformat()


def month_index(year, month):
    return int(year) * 12 + int(month) - 1


def month_key(index):
    year, month = divmod(index, 12)
    return year, month + 1


def last_day(year, month):
    next_year, next_month = month_key(month_index(year, month) + 1)
    return (jdatetime.date(next_year, next_month, 1) - timedelta(days=1)).day


def fiscal_year_details(payload):
    overall = payload.get("overall") or {}
    text = str(overall.get("fiscalYearShamsi") or "").translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789"))
    match = re.fullmatch(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2})", text)
    try:
        if match:
            year, month, day = map(int, match.groups())
        else:
            gregorian = datetime.strptime(str(overall["fiscalYear"]), "%Y%m%d").date()
            converted = jdatetime.date.fromgregorian(date=gregorian)
            year, month, day = converted.year, converted.month, converted.day
        jdatetime.date(year, month, day)
        return {"month": month, "day": day, "month_end": day == last_day(year, month)}
    except (KeyError, ValueError, TypeError, OverflowError):
        return None


def parse_periods(payload):
    """Keep the source's year/month and its explicit same-month prior-year value."""
    if not isinstance(payload, dict):
        raise ValueError("Invalid monthly report response")
    result = []
    for label, metric in METRICS.items():
        rows = payload.get(label, [])
        if not isinstance(rows, list):
            raise ValueError("Invalid monthly report periods")
        seen = set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            year, month = number(row.get("yearNum")), number(row.get("monthNum"))
            if year is None or month is None or not year.is_integer() or not month.is_integer():
                continue
            year, month = int(year), int(month)
            if not 1300 <= year <= 1600 or not 1 <= month <= 12 or (year, month) in seen:
                continue
            seen.add((year, month))
            result.append({"metric": metric, "year": year, "month": month,
                           "value": number(row.get("currentValue")), "prior_value": number(row.get("prevValue")),
                           "raw": row})
    return result


def growth(current, previous):
    if current is None or previous is None or previous <= 0:
        return None
    result = (current / previous - 1) * 100
    return result if math.isfinite(result) else None


def parse_report_cumulative_sales(payload):
    """Read the report's explicit grand-total sales, never the monthly chart."""
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise SourceError("پاسخ گزارش تفصیلی تولید و فروش معتبر نیست.")
    periods = {}
    for item in payload["items"]:
        if not isinstance(item, dict) or item.get("statementType") != "MonthlyProduction" or item.get("scenario") != "Actual":
            continue
        try:
            date = datetime.strptime(str(item["periodEndingDate"]), "%Y%m%d").date()
            jalali = jdatetime.date.fromgregorian(date=date)
        except (KeyError, ValueError, TypeError):
            continue
        rows = [row for row in item.get("productionItems", []) if row.get("productionItemKey") == 4002]
        totals = [row for row in rows if row.get("productKey") == 999999]
        if len(totals) != 1:
            continue
        total = totals[0]
        unit = total.get("unitKey")
        if unit is None:
            units = {row["unitKey"] for row in rows if row.get("unitKey") is not None}
            unit = next(iter(units)) if len(units) == 1 else None
        if unit != 4:
            raise SourceError("واحد جمع فروش گزارش مشخص نیست؛ برای جلوگیری از محاسبهٔ نادرست، مبلغ ثبت نشد.")
        value = number(total.get("valueOrigin"))
        key = (jalali.year, jalali.month)
        rank = (str(item.get("publishTime") or ""), number(item.get("statementKey")) or 0)
        if key in periods and rank <= periods[key][0]:
            continue
        periods[key] = (rank, {"metric": "report_cumulative_sales", "year": jalali.year, "month": jalali.month,
                              "value": value * 1_000_000 if value is not None else None,
                              "prior_value": None, "raw": item})
    return [point for _, point in periods.values()]


def calculate_growth(periods, fiscal, dollar_rates=None):
    sales = {(int(row["year"]), int(row["month"])): row for row in periods
             if row["metric"] == "report_cumulative_sales"}
    available = [key for key, row in sales.items() if number(row["value"]) is not None]
    result = {"report_year": None, "report_month": None, "fiscal_year": None,
              "fiscal_start": None, "sales_amount": None, "previous_month_sales": None,
              "fiscal_ytd_sales": None, "previous_fiscal_ytd_sales": None,
              "cumulative_growth": None, "monthly_growth": None,
              "expected_months": 0, "current_months": 0, "comparison_months": 0, "warnings": [],
              "calculation_version": CALCULATION_VERSION, "monthly_sales": [],
              "annual_expected_sales": None, "forecast_sales_total": None,
              "remaining_months": None, "sales_forecast": [], "forecast_issue_period": None}
    if not available:
        result["warnings"].append("no_report")
        return result
    year, month = max(available)
    result.update(report_year=year, report_month=month)
    if not fiscal:
        result["warnings"].append("unknown_fiscal_year")
        return result
    end_month = fiscal["month"]
    end_year = year if month <= end_month else year + 1
    start = (end_year, 1) if end_month == 12 else (end_year - 1, end_month + 1)
    end_day = last_day(end_year, end_month) if fiscal.get("month_end") else min(fiscal["day"], last_day(end_year, end_month))
    result["fiscal_year"] = f"{end_year:04d}/{end_month:02d}/{end_day:02d}"
    result["fiscal_start"] = f"{start[0]:04d}/{start[1]:02d}"
    first_month = end_month % 12 + 1
    fiscal_month_cache = {}

    def source_fiscal_month(period_year, period_month, prior=False):
        row = sales.get((period_year, period_month), {})
        if prior:
            if number(row.get("prior_value")) is not None:
                return None
            row = sales.get((period_year - 1, period_month), {})
        cache_key = (period_year, period_month, prior)
        if cache_key not in fiscal_month_cache:
            raw = row.get("raw")
            if raw is None and row.get("raw_json"):
                raw = json.loads(row["raw_json"])
            value = number((raw or {}).get("fiscalMonth"))
            fiscal_month_cache[cache_key] = int(value) if value is not None and value.is_integer() and 1 <= value <= 12 else None
        return fiscal_month_cache[cache_key]

    def cumulative_at(period_year, period_month, prior=False):
        row = sales.get((period_year, period_month), {})
        value = number(row.get("prior_value" if prior else "value"))
        if prior and value is None:
            value = number(sales.get((period_year - 1, period_month), {}).get("value"))
        return value

    def monthly_at(period_year, period_month, prior=False):
        cumulative = cumulative_at(period_year, period_month, prior)
        reported_month = source_fiscal_month(period_year, period_month, prior)
        is_first = reported_month == 1 if reported_month is not None else period_month == first_month
        if cumulative is None or is_first:
            return cumulative
        previous_fiscal_month = source_fiscal_month(*month_key(month_index(period_year, period_month) - 1), prior=prior)
        if reported_month is not None and previous_fiscal_month is not None and previous_fiscal_month != reported_month - 1:
            return None
        previous = cumulative_at(*month_key(month_index(period_year, period_month) - 1), prior=prior)
        return cumulative - previous if previous is not None else None

    latest = monthly_at(year, month)
    previous = monthly_at(*month_key(month_index(year, month) - 1))
    result.update(sales_amount=latest, previous_month_sales=previous,
                  monthly_growth=growth(latest, previous))
    if latest is None or previous is None:
        result["warnings"].append("missing_previous_month")
    elif previous <= 0:
        result["warnings"].append("invalid_previous_month_base")
    current_values, prior_values = [], []
    expected = month_index(year, month) - month_index(*start) + 1
    for index in range(month_index(*start), month_index(year, month) + 1):
        period_year, period_month = month_key(index)
        value = monthly_at(period_year, period_month)
        prior = monthly_at(period_year, period_month, prior=True)
        result["monthly_sales"].append({
            "year": period_year, "month": period_month,
            "cumulative_sales": cumulative_at(period_year, period_month),
            "previous_year_cumulative_sales": cumulative_at(period_year, period_month, prior=True),
            "sales_amount": value, "previous_year_sales_amount": prior,
        })
        if value is not None:
            current_values.append(value)
        if prior is not None:
            prior_values.append(prior)
    result.update(expected_months=expected, current_months=len(current_values), comparison_months=len(prior_values))
    # Monthly differences telescope to the last cumulative amount. The YTD
    # comparison is therefore still exact when an intermediate month is absent.
    result["fiscal_ytd_sales"] = cumulative_at(year, month)
    previous_reported_month = source_fiscal_month(year, month, prior=True)
    if len(prior_values) == expected:
        result["previous_fiscal_ytd_sales"] = math.fsum(prior_values)
    elif previous_reported_month is None or previous_reported_month == expected:
        result["previous_fiscal_ytd_sales"] = cumulative_at(year, month, prior=True)
    else:
        result["warnings"].append("incomplete_fiscal_comparison")
    result["cumulative_growth"] = growth(result["fiscal_ytd_sales"], result["previous_fiscal_ytd_sales"])
    if len(current_values) != expected or len(prior_values) != expected:
        result["warnings"].append("incomplete_fiscal_period")
    if result["previous_fiscal_ytd_sales"] is not None and result["previous_fiscal_ytd_sales"] <= 0:
        result["warnings"].append("invalid_fiscal_comparison_base")
    if any(value < 0 for value in current_values + prior_values):
        result["warnings"].append("negative_monthly_difference")
    last_index = month_index(year, month)
    end_index = month_index(end_year, end_month)
    def historical_monthly_sales(period_year, period_month):
        value = monthly_at(period_year, period_month)
        return value if value is not None else monthly_at(period_year + 1, period_month, prior=True)

    forecast = forecast_dollar_sales(last_index, end_index, latest, result["fiscal_ytd_sales"],
                                     historical_monthly_sales, dollar_rates or {})
    result["warnings"].extend(forecast.pop("warnings"))
    result.update(forecast)
    return result


def calculate_expected_earnings(annual_sales, net_margin_percent, market_value):
    result = {"expected_net_profit": None, "expected_pe": None, "expected_ps": None, "warnings": []}
    sales, margin, market = number(annual_sales), number(net_margin_percent), number(market_value)
    if sales is not None:
        if sales == 0:
            result["warnings"].append("zero_expected_sales")
        elif market is None or market <= 0:
            result["warnings"].append("invalid_expected_ps_market_value")
        else:
            ps = market / sales
            if math.isfinite(ps):
                result["expected_ps"] = ps
            else:
                result["warnings"].append("invalid_expected_ps")
    if sales is None or margin is None:
        return result
    profit = sales * (margin / 100)
    if not math.isfinite(profit):
        result["warnings"].append("invalid_expected_profit")
        return result
    result["expected_net_profit"] = profit
    if profit == 0:
        result["warnings"].append("zero_expected_profit")
    elif market is None or market <= 0:
        result["warnings"].append("invalid_expected_pe_market_value")
    else:
        pe = market / profit
        if math.isfinite(pe):
            result["expected_pe"] = pe
        else:
            result["warnings"].append("invalid_expected_pe")
    return result


def calculate_report_summary(periods, fiscal, income_records, market_value=None, dollar_rates=None):
    result = calculate_growth(periods, fiscal, dollar_rates=dollar_rates)
    margin = calculate_expected_net_margin(income_records, fiscal)
    result["warnings"].extend(margin.pop("warnings"))
    result.update(margin)
    earnings = calculate_expected_earnings(result["annual_expected_sales"], result["expected_net_margin"], market_value)
    result["warnings"].extend(earnings.pop("warnings"))
    result.update(earnings)
    return result


class SourceError(RuntimeError):
    def __init__(self, message, stop_batch=False):
        super().__init__(message)
        self.stop_batch = stop_batch


class BourseViewMonthlyClient:
    """Public metadata plus authenticated, as-reported cumulative sales."""
    def __init__(self):
        self.local = threading.local()
        self.auth = BourseViewAuth()

    def get(self, endpoint, params=None):
        session = getattr(self.local, "session", None)
        if session is None:
            session = requests.Session()
            self.local.session = session
        for attempt in range(2):
            try:
                if endpoint in AUTHENTICATED_ENDPOINTS:
                    self.auth.ensure(session)
                # This is the timestamp header generated by the public web client.
                info = format(float(int(time.time() * 1000) * 4564567), ".0f") + ".3094776426"
                is_codal = endpoint == "/codal/monthly-announcements"
                headers = {"Accept": "application/json", "User-Agent": "StockMonthlyReports/1.0"}
                if not is_codal:
                    headers.update({"X-Language": "FA", "accept-info": info})
                response = session.get(CODAL_SEARCH_URL if is_codal else API_ROOT + endpoint, params=params,
                                       headers=headers,
                                       timeout=(5, 20))
                if response.status_code == 429:
                    raise SourceError("منبع دریافت گزارش‌ها را موقتاً محدود کرد؛ دوباره تلاش کنید.", stop_batch=True)
                if response.status_code in (401, 403):
                    if endpoint in AUTHENTICATED_ENDPOINTS and response.status_code == 401 and attempt == 0:
                        self.auth.ensure(session, force=True)
                        continue
                    raise SourceError("دسترسی به منبع گزارش‌ها برقرار نیست.", stop_batch=True)
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, (dict, list)):
                    raise ValueError("Invalid source JSON")
                return payload
            except SourceError:
                raise
            except BourseViewAuthError as error:
                raise SourceError(str(error), stop_batch=True) from None
            except (requests.RequestException, ValueError):
                if attempt:
                    raise SourceError("دریافت اطلاعات این نماد ناموفق بود.") from None
                time.sleep(0.5)


class MonthlyReportsService:
    def __init__(self, database_file, client=None, instruments=None, dollar_file=DEFAULT_DOLLAR_FILE,
                 catalog_provider=None, excluded_symbols_file=None, excluded_industries_file=None):
        self.database_file = Path(database_file)
        self.client = client or BourseViewMonthlyClient()
        self.instruments = tuple(dict(row) for row in (MONTHLY_REPORT_INSTRUMENTS if instruments is None else instruments))
        self.symbols = tuple(normalize_symbol(row["symbol"]) for row in self.instruments)
        self.lock = threading.Lock()
        self.db_lock = threading.RLock()
        self.dollar_source = MonthlyDollarRateSource(dollar_file)
        self.catalog_provider = catalog_provider
        self.catalog_rows = ()
        self.catalog_checked_at = None
        self.catalog_error = None
        self.excluded_symbols_file = Path(excluded_symbols_file) if excluded_symbols_file else None
        self.excluded_symbols = set()
        self.exclusions_error = None
        self.excluded_industries_file = Path(excluded_industries_file) if excluded_industries_file else None
        self.excluded_industries = set()
        self.industry_exclusions_error = None
        self.ready = False
        self.state = {"running": False, "total": 0, "completed": 0, "errors": 0, "error": None,
                      "updated": 0, "skipped": 0, "days": 0, "fatal_error": None}

    def initialize(self):
        with self.db_lock:
            if self.ready:
                return
            self.database_file.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self.database_file, timeout=30)) as connection, connection:
                connection.execute("PRAGMA journal_mode=WAL")
                connection.executescript("""
                    CREATE TABLE IF NOT EXISTS instruments (
                        symbol TEXT PRIMARY KEY, display_symbol TEXT NOT NULL, company TEXT,
                        isin TEXT, kind TEXT, market_value REAL, fiscal_json TEXT,
                        summary_json TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL DEFAULT 'pending',
                        error TEXT, checked_at TEXT
                    );
                    CREATE TABLE IF NOT EXISTS monthly_values (
                        symbol TEXT NOT NULL, metric TEXT NOT NULL, year INTEGER NOT NULL, month INTEGER NOT NULL,
                        value REAL, prior_value REAL, raw_json TEXT NOT NULL, captured_at TEXT NOT NULL,
                        PRIMARY KEY(symbol, metric, year, month)
                    );
                    CREATE TABLE IF NOT EXISTS raw_responses (
                        symbol TEXT NOT NULL, endpoint TEXT NOT NULL, fingerprint TEXT NOT NULL,
                        payload_json TEXT NOT NULL, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL,
                        PRIMARY KEY(symbol, endpoint, fingerprint)
                    );
                    CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                    CREATE TABLE IF NOT EXISTS report_download_checkpoints (
                        symbol TEXT PRIMARY KEY, fingerprints_json TEXT NOT NULL,
                        downloaded_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS income_history_checks (
                        symbol TEXT PRIMARY KEY, latest_period TEXT NOT NULL,
                        calculation_version TEXT NOT NULL, checked_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS monthly_dollar_rates (
                        year INTEGER NOT NULL, month INTEGER NOT NULL, price REAL NOT NULL,
                        source_file TEXT NOT NULL, sheet TEXT NOT NULL, cell TEXT NOT NULL,
                        fingerprint TEXT NOT NULL, imported_at TEXT NOT NULL,
                        PRIMARY KEY(year,month)
                    );
                    CREATE TABLE IF NOT EXISTS report_announcements (
                        symbol TEXT NOT NULL, tracing_no TEXT NOT NULL, year INTEGER NOT NULL,
                        month INTEGER NOT NULL, period_end TEXT NOT NULL, published_at TEXT NOT NULL,
                        raw_json TEXT NOT NULL, PRIMARY KEY(symbol,tracing_no)
                    );
                    CREATE TABLE IF NOT EXISTS quarterly_income (
                        symbol TEXT NOT NULL, year INTEGER NOT NULL, month INTEGER NOT NULL,
                        period_end TEXT NOT NULL, fiscal_month INTEGER, fiscal_year_changed INTEGER NOT NULL,
                        sales_ytd REAL, net_profit_ytd REAL, published_at TEXT, statement_key TEXT,
                        raw_json TEXT NOT NULL, captured_at TEXT NOT NULL, PRIMARY KEY(symbol,year,month)
                    );
                """)
                columns = {row[1] for row in connection.execute("PRAGMA table_info(instruments)")}
                if "updated_at" not in columns:
                    connection.execute("ALTER TABLE instruments ADD COLUMN updated_at TEXT")
                    connection.execute("UPDATE instruments SET updated_at=checked_at WHERE status='ready'")
                    connection.execute("""UPDATE instruments SET updated_at=(
                        SELECT value FROM metadata WHERE key='last_successful_update')
                        WHERE symbol='فولاد' AND updated_at IS NULL AND summary_json!='{}'""")
                if "enabled" not in columns:
                    connection.execute("ALTER TABLE instruments ADD COLUMN enabled INTEGER NOT NULL DEFAULT 1")
                if "industry" not in columns:
                    connection.execute("ALTER TABLE instruments ADD COLUMN industry TEXT")
                income_columns = {row[1] for row in connection.execute("PRAGMA table_info(quarterly_income)")}
                if "gross_profit_ytd" not in income_columns:
                    connection.execute("ALTER TABLE quarterly_income ADD COLUMN gross_profit_ytd REAL")
                connection.row_factory = sqlite3.Row
                gross_version = connection.execute("SELECT value FROM metadata WHERE key='gross_profit_columns_version'").fetchone()
                if not gross_version:
                    for row in connection.execute("SELECT symbol,year,month,raw_json FROM quarterly_income").fetchall():
                        try:
                            points = parse_income_statements({"items": [json.loads(row["raw_json"])]})
                        except (ValueError, TypeError):
                            continue
                        if points:
                            connection.execute("UPDATE quarterly_income SET gross_profit_ytd=? WHERE symbol=? AND year=? AND month=?",
                                               (points[0]["gross_profit_ytd"], row["symbol"], row["year"], row["month"]))
                    self.set_meta(connection, "gross_profit_columns_version", "1")
                self._sync_dollar_data(connection)
                saved_refresh = connection.execute("SELECT value FROM metadata WHERE key='last_refresh_result'").fetchone()
                if saved_refresh and not self.state["running"]:
                    try:
                        saved = json.loads(saved_refresh[0])
                        counters = ("total", "completed", "errors", "updated", "skipped", "days")
                        if isinstance(saved, dict) and all(type(saved.get(key)) is int and saved[key] >= 0 for key in counters):
                            self.state.update({key: saved[key] for key in counters})
                            self.state.update(error=saved.get("error"), fatal_error=saved.get("fatal_error"), running=False)
                    except (TypeError, ValueError):
                        pass
            self.ready = True

    @contextmanager
    def connect(self):
        self.initialize()
        with closing(sqlite3.connect(self.database_file, timeout=30)) as connection, connection:
            connection.row_factory = sqlite3.Row
            yield connection

    @staticmethod
    def set_meta(connection, key, value):
        connection.execute("INSERT OR REPLACE INTO metadata(key,value) VALUES (?,?)", (key, str(value)))

    def _sync_dollar_data(self, connection):
        """Import edited inputs and recompute cached valuations without refetching reports."""
        metadata = dict(connection.execute("SELECT key,value FROM metadata").fetchall())
        try:
            snapshot = self.dollar_source.read()
            fingerprint, error = snapshot.fingerprint, ""
        except DollarRateError as problem:
            snapshot, error = None, str(problem)
            fingerprint = "error:" + error
        if metadata.get("dollar_input_signature") == fingerprint and metadata.get("calculation_version") == CALCULATION_VERSION:
            return
        imported_at = now_iso()
        if snapshot:
            connection.execute("DELETE FROM monthly_dollar_rates")
            connection.executemany("INSERT INTO monthly_dollar_rates VALUES (?,?,?,?,?,?,?,?)", [
                (year, month, price, snapshot.source_file, snapshot.source_cells[(year, month)]["sheet"],
                 snapshot.source_cells[(year, month)]["cell"], fingerprint, imported_at)
                for (year, month), price in snapshot.rates.items()
            ])
            self.set_meta(connection, "dollar_fingerprint", fingerprint)
            self.set_meta(connection, "dollar_imported_at", imported_at)
        for key, value in (("dollar_input_signature", fingerprint), ("dollar_file_error", error),
                           ("calculation_version", CALCULATION_VERSION)):
            self.set_meta(connection, key, value)
        for record in connection.execute("SELECT symbol,fiscal_json,market_value FROM instruments WHERE summary_json!='{}'").fetchall():
            periods = [dict(row) for row in connection.execute("SELECT * FROM monthly_values WHERE symbol=?", (record["symbol"],))]
            fiscal = json.loads(record["fiscal_json"]) if record["fiscal_json"] else None
            income = [dict(row) for row in connection.execute("SELECT * FROM quarterly_income WHERE symbol=?", (record["symbol"],))]
            summary = self._calculate_summary(connection, periods, fiscal, income, record["market_value"])
            connection.execute("UPDATE instruments SET summary_json=? WHERE symbol=?",
                               (json.dumps(summary, ensure_ascii=False, allow_nan=False), record["symbol"]))
        connection.execute("""INSERT INTO metadata VALUES ('revision','1')
            ON CONFLICT(key) DO UPDATE SET value=CAST(value AS INTEGER)+1""")

    def sync_dollar_data(self):
        with self.db_lock, self.connect() as connection:
            self._sync_dollar_data(connection)

    @staticmethod
    def _calculate_summary(connection, periods, fiscal, income, market_value):
        rates = {(row["year"], row["month"]): row["price"] for row in connection.execute("SELECT year,month,price FROM monthly_dollar_rates")}
        metadata = dict(connection.execute("SELECT key,value FROM metadata").fetchall())
        result = calculate_report_summary(periods, fiscal, income, market_value, dollar_rates=rates)
        result["dollar_fingerprint"] = metadata.get("dollar_fingerprint")
        result["dollar_file_error"] = metadata.get("dollar_file_error") or None
        result["dollar_source_file"] = "Dollar.xlsx"
        return result

    @staticmethod
    def save_raw(connection, symbol, endpoint, payload, captured_at):
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False)
        fingerprint = hashlib.sha256(text.encode("utf-8")).hexdigest()
        connection.execute("""INSERT INTO raw_responses VALUES (?,?,?,?,?,?)
            ON CONFLICT(symbol,endpoint,fingerprint) DO UPDATE SET last_seen=excluded.last_seen""",
                           (symbol, endpoint, fingerprint, text, captured_at, captured_at))

    def seed(self, refresh_catalog=False):
        if self.catalog_provider and (refresh_catalog or self.catalog_checked_at is None
                                      or time.monotonic() - self.catalog_checked_at >= 60):
            try:
                candidates = self.catalog_provider(refresh=refresh_catalog)
                if not isinstance(candidates, (list, tuple)):
                    raise ValueError("ساختار فهرست نمادها معتبر نیست.")
                valid = []
                for item in candidates:
                    if not isinstance(item, dict):
                        raise ValueError("مشخصات نماد معتبر نیست.")
                    symbol = normalize_symbol(item.get("symbol"))
                    isin = str(item.get("isin") or "").strip().upper()
                    if not symbol or not re.fullmatch(r"IR[A-Z0-9]{10}", isin):
                        continue
                    valid.append({**item, "isin": isin})
                if refresh_catalog and not valid:
                    raise ValueError("فهرست آنلاین نمادها خالی است.")
                self.catalog_rows = tuple(valid)
                if refresh_catalog:
                    self.catalog_error = None
            except Exception:
                self.catalog_error = "دریافت فهرست جدید نمادها ناموفق بود؛ فهرست ذخیره‌شده حفظ شد."
            self.catalog_checked_at = time.monotonic()
        if self.excluded_symbols_file:
            try:
                exclusions = json.loads(self.excluded_symbols_file.read_text(encoding="utf-8-sig"))
                if not isinstance(exclusions, list) or any(not isinstance(value, str) for value in exclusions):
                    raise ValueError("فهرست استثناها باید آرایه‌ای از نام نمادها باشد.")
                self.excluded_symbols = {normalize_symbol(value) for value in exclusions if normalize_symbol(value)}
                self.exclusions_error = None
            except (OSError, ValueError):
                self.exclusions_error = "فایل استثناهای گزارش ماهیانه معتبر نیست؛ آخرین فهرست معتبر حفظ شد."
        if self.excluded_industries_file:
            try:
                excluded = json.loads(self.excluded_industries_file.read_text(encoding="utf-8-sig"))
                if not isinstance(excluded, list) or any(not isinstance(value, str) for value in excluded):
                    raise ValueError("فهرست صنایع مستثنا معتبر نیست.")
                self.excluded_industries = {normalize_report_industry(value) for value in excluded if normalize_report_industry(value)}
                self.industry_exclusions_error = None
            except (OSError, ValueError):
                self.industry_exclusions_error = "فایل صنایع مستثنای گزارش ماهیانه معتبر نیست؛ آخرین فهرست معتبر حفظ شد."
        records = {normalize_symbol(row["symbol"]): row for row in (*self.instruments, *self.catalog_rows)}
        identity = [(symbol, row["symbol"], row.get("company"), row["isin"], row.get("industry")) for symbol, row in sorted(records.items())]
        with self.connect() as connection:
            if self.exclusions_error:
                saved = connection.execute("SELECT value FROM metadata WHERE key='report_excluded_symbols'").fetchone()
                if saved:
                    self.excluded_symbols = set(json.loads(saved[0]))
            else:
                self.set_meta(connection, "report_excluded_symbols", json.dumps(sorted(self.excluded_symbols), ensure_ascii=False))
            if self.industry_exclusions_error:
                saved = connection.execute("SELECT value FROM metadata WHERE key='report_excluded_industries'").fetchone()
                if saved:
                    self.excluded_industries = set(json.loads(saved[0]))
            else:
                self.set_meta(connection, "report_excluded_industries", json.dumps(sorted(self.excluded_industries), ensure_ascii=False))
            signature = hashlib.sha256(json.dumps([identity, sorted(self.excluded_symbols), sorted(self.excluded_industries)], ensure_ascii=False).encode()).hexdigest()
            old = connection.execute("SELECT value FROM metadata WHERE key='catalog_signature'").fetchone()
            if old and old[0] == signature:
                if refresh_catalog and self.catalog_provider and not self.catalog_error:
                    self._sync_catalog_market_values(connection, records)
                return
            for symbol, record in records.items():
                connection.execute("""INSERT INTO instruments
                    (symbol,display_symbol,company,isin,kind,market_value,industry) VALUES (?,?,?,?,?,?,?)
                    ON CONFLICT(symbol) DO UPDATE SET display_symbol=excluded.display_symbol,
                    company=COALESCE(instruments.company,excluded.company),isin=excluded.isin,
                    industry=COALESCE(NULLIF(excluded.industry,''),instruments.industry)""",
                                   (symbol, record["symbol"], record.get("company"), record["isin"], "CommonStock", number(record.get("market_value")), record.get("industry")))
            connection.execute("UPDATE instruments SET enabled=1")
            disabled = set(self.excluded_symbols)
            for row in connection.execute("SELECT symbol,industry FROM instruments"):
                industry = normalize_report_industry(row["industry"])
                if industry in self.excluded_industries or (self.catalog_provider and self.excluded_industries and not industry):
                    disabled.add(row["symbol"])
            connection.executemany("UPDATE instruments SET enabled=0 WHERE symbol=?", [(symbol,) for symbol in disabled])
            self.set_meta(connection, "catalog_signature", signature)
            if refresh_catalog and self.catalog_provider and not self.catalog_error:
                self._sync_catalog_market_values(connection, records)
            connection.execute("""INSERT INTO metadata VALUES ('revision','1')
                ON CONFLICT(key) DO UPDATE SET value=CAST(value AS INTEGER)+1""")

    @staticmethod
    def _sync_catalog_market_values(connection, records):
        """A bulk quote update keeps valuations current without refetching reports."""
        changed = False
        for symbol, source in records.items():
            value = number(source.get("market_value"))
            if value is None or value <= 0:
                continue
            row = connection.execute("SELECT market_value,summary_json FROM instruments WHERE symbol=?", (symbol,)).fetchone()
            if not row or row["market_value"] == value:
                continue
            summary = json.loads(row["summary_json"])
            if summary:
                earnings = calculate_expected_earnings(summary.get("annual_expected_sales"), summary.get("expected_net_margin"), value)
                warnings = earnings.pop("warnings")
                summary["warnings"] = [code for code in summary.get("warnings", [])
                                       if code not in {"zero_expected_profit", "invalid_expected_profit", "invalid_expected_pe_market_value",
                                                       "invalid_expected_pe", "zero_expected_sales", "invalid_expected_ps_market_value", "invalid_expected_ps"}]
                summary["warnings"].extend(warnings)
                summary.update(earnings)
            connection.execute("UPDATE instruments SET market_value=?,summary_json=? WHERE symbol=?",
                               (value, json.dumps(summary, ensure_ascii=False, allow_nan=False), symbol))
            changed = True
        if changed:
            connection.execute("""INSERT INTO metadata VALUES ('revision','1')
                ON CONFLICT(key) DO UPDATE SET value=CAST(value AS INTEGER)+1""")

    def read_instruments(self, connection):
        if self.catalog_provider:
            return [dict(row) for row in connection.execute("SELECT * FROM instruments WHERE enabled=1 ORDER BY market_value DESC,symbol")]
        placeholders = ",".join("?" for _ in self.symbols)
        return [dict(row) for row in connection.execute(
            f"SELECT * FROM instruments WHERE enabled=1 AND symbol IN ({placeholders}) ORDER BY market_value DESC,symbol", self.symbols)]

    def payload(self):
        self.seed()
        self.sync_dollar_data()
        # Snapshot running status first: if a worker finishes during the read,
        # the caller will poll once more rather than stopping on an older row.
        with self.lock:
            state = dict(self.state)
        with self.connect() as connection:
            metadata = dict(connection.execute("SELECT key,value FROM metadata").fetchall())
            records = self.read_instruments(connection)
            announcements = [dict(row) for row in connection.execute(
                "SELECT * FROM report_announcements ORDER BY published_at DESC")]
        rows = []
        for record in records:
            summary = json.loads(record["summary_json"])
            publication = next((item for item in announcements if item["symbol"] == record["symbol"]
                                and item["year"] == summary.get("report_year")
                                and item["month"] == summary.get("report_month")), {})
            row = {**summary, "symbol": record["display_symbol"], "company": record["company"],
                         "industry": record["industry"],
                         "market_value": record["market_value"], "isin": record["isin"],
                         "status": record["status"], "error": record["error"], "checked_at": record["checked_at"],
                         "updated_at": record["updated_at"], "report_date": publication.get("period_end"),
                         "report_published_at": publication.get("published_at")}
            year, month = row.get("report_year"), row.get("report_month")
            row["report_period"] = f"{year:04d}/{month:02d}" if year and month else None
            row["report_month_label"] = f"{MONTH_NAMES[month - 1]} {year}" if year and month else None
            rows.append(row)
        fields = {"company": "نام شرکت", "market_value": "ارزش بازار", "fiscal_year": "سال مالی",
                  "cumulative_growth": "رشد تجمعی مبلغ فروش", "monthly_growth": "رشد ماهیانه مبلغ فروش",
                  "annual_expected_sales": "مبلغ فروش سالیانه انتظاری",
                  "expected_net_margin": "حاشیه سود انتظاری",
                  "expected_net_profit": "سود خالص", "expected_pe": "P/E انتظاری", "expected_ps": "P/S انتظاری",
                  "report_period": "ماه آخرین گزارش",
                  "updated_at": "آخرین بروزرسانی نماد"}
        issues = []
        for row in rows:
            missing = [label for key, label in fields.items() if row.get(key) is None or row.get(key) == ""]
            reasons = [WARNING_MESSAGES[code] for code in row.get("warnings", []) if code in WARNING_MESSAGES]
            if row.get("forecast_issue_period"):
                reasons.append("نخستین ماه با دادهٔ نامعتبر برای برآورد: " + row["forecast_issue_period"])
            if row.get("forecast_input_period"):
                reasons.append("ماه دادهٔ ورودی ناقص یا نامعتبر: " + row["forecast_input_period"])
            if row.get("dollar_file_error"):
                reasons.append(row["dollar_file_error"])
            if row.get("net_margin_issue"):
                reasons.append(row["net_margin_issue"])
            if row["error"]:
                reasons.insert(0, row["error"])
            if missing:
                reasons.append("دادهٔ این ستون‌ها موجود نیست: " + "، ".join(missing))
            if reasons:
                issues.append({"symbol": row["symbol"], "missing_fields": missing,
                               "reasons": list(dict.fromkeys(reasons))})
        today = jdatetime.date.fromgregorian(date=datetime.now(IRAN_TIMEZONE).date())
        expected_year, expected_month = month_key(month_index(today.year, today.month) - 1)
        return {"stocks": rows, "count": len(rows), "last_updated": metadata.get("last_successful_update"),
                "last_attempt": metadata.get("last_attempt"), "initialized": metadata.get("initialized") == "1",
                "revision": metadata.get("revision", "0"), "refresh": state, "issues": issues,
                "catalog_error": self.exclusions_error or self.industry_exclusions_error or self.catalog_error,
                "current_report_period": f"{today.year:04d}/{today.month:02d}",
                "current_month_label": f"{MONTH_NAMES[today.month - 1]} {today.year}",
                "expected_report_period": f"{expected_year:04d}/{expected_month:02d}",
                "expected_report_month_label": f"{MONTH_NAMES[expected_month - 1]} {expected_year}"}

    def refresh_options(self, days=0, symbols=None):
        if isinstance(days, bool) or not isinstance(days, int) or not 0 <= days <= 3650:
            raise ValueError("بازهٔ بررسی باید یک عدد صحیح از صفر تا ۳۶۵۰ روز باشد.")
        if symbols is not None and (not isinstance(symbols, list) or any(not isinstance(item, str) for item in symbols)):
            raise ValueError("فهرست نمادهای انتخاب‌شده معتبر نیست.")
        selected = set(map(normalize_symbol, symbols or []))
        self.seed()
        with self.connect() as connection:
            records = self.read_instruments(connection)
        if selected - {row["symbol"] for row in records}:
            raise ValueError("نماد انتخاب‌شده در فهرست گزارش‌های فعال وجود ندارد.")
        return [row for row in records if not selected or row["symbol"] in selected]

    def start_refresh(self, days=0, symbols=None):
        records = self.refresh_options(days, symbols)
        with self.lock:
            if self.state["running"]:
                return False
            self.state.update(running=True, completed=0, total=len(records), errors=0, error=None,
                              days=days, updated=0, skipped=0, fatal_error=None)
        threading.Thread(target=self.refresh, kwargs={"days": days, "symbols": symbols},
                         name="monthly-reports-refresh", daemon=True).start()
        return True

    def store_announcements(self, symbol, reports):
        with self.connect() as connection:
            for report in reports:
                connection.execute("""INSERT INTO report_announcements VALUES (?,?,?,?,?,?,?)
                    ON CONFLICT(symbol,tracing_no) DO UPDATE SET
                    year=excluded.year,month=excluded.month,period_end=excluded.period_end,
                    published_at=excluded.published_at,raw_json=excluded.raw_json""",
                                   (symbol, report["tracing_no"], report["year"], report["month"],
                                    report["period_end"], report["published_at"], json.dumps(report["raw"], ensure_ascii=False)))

    def report_download_checkpoint(self, record):
        if record["status"] != "ready" or not record.get("updated_at"):
            return None  # New or previously incomplete data must still be retried.
        with self.connect() as connection:
            saved = connection.execute("SELECT fingerprints_json FROM report_download_checkpoints WHERE symbol=?", (record["symbol"],)).fetchone()
            if saved:
                return set(json.loads(saved[0]))
            # Bootstrap existing complete rows from filings captured before their
            # successful download; today's newly probed filings are not a baseline.
            candidates = connection.execute("""SELECT payload_json FROM raw_responses
                WHERE symbol=? AND endpoint='/stockFilings?count=50' AND first_seen<=?
                ORDER BY first_seen DESC""", (record["symbol"], record["updated_at"])).fetchall()
            for candidate in candidates:
                try:
                    payload = json.loads(candidate[0])
                    reports = parse_announcements(payload, record["symbol"]) + parse_income_announcements(payload, record["symbol"])
                except (ValueError, SourceError):
                    continue
                if reports:
                    fingerprints = announcement_fingerprints(reports)
                    connection.execute("INSERT INTO report_download_checkpoints VALUES (?,?,?)",
                                       (record["symbol"], json.dumps(sorted(fingerprints)), record["updated_at"]))
                    return fingerprints
        return None

    def save_report_download_checkpoint(self, symbol, reports):
        with self.connect() as connection:
            old = connection.execute("SELECT fingerprints_json FROM report_download_checkpoints WHERE symbol=?", (symbol,)).fetchone()
            fingerprints = announcement_fingerprints(reports) | (set(json.loads(old[0])) if old else set())
            connection.execute("INSERT OR REPLACE INTO report_download_checkpoints VALUES (?,?,?)",
                               (symbol, json.dumps(sorted(fingerprints)), now_iso()))

    def fetch_announcements(self, record, days, at):
        since = at - timedelta(days=days) if days else None
        primary_matches = []
        # BourseView republishes the official Codal tracking number and exact
        # publication date/time. Prefer that existing provider. Its response is
        # capped at 50 filings, so older lookbacks fall back to paginated Codal.
        try:
            filings = self.client.get("/stockFilings", {"isin": record["isin"], "count": 50})
            with self.connect() as connection:
                self.save_raw(connection, record["symbol"], "/stockFilings?count=50", filings, at.isoformat())
            reports = parse_announcements(filings, record["symbol"])
            self.store_announcements(record["symbol"], reports)
            financial_reports = parse_income_announcements(filings, record["symbol"])
            primary_matches = [report for report in reports + financial_reports if not since or since <= datetime.fromisoformat(report["published_at"]) <= at]
            filing_dates = [parse_jalali_timestamp(f"{row.get('date', '')} {row.get('publish_time') or '00:00:00'}")
                            for row in filings if isinstance(row, dict)] if isinstance(filings, list) else []
            filing_dates = [date for date in filing_dates if date is not None]
            covered = not since or (filing_dates and (len(filings) < 50 or min(filing_dates) <= since))
            if (reports or financial_reports) and covered:
                return primary_matches
        except SourceError as error:
            if error.stop_batch:
                raise
        from_date = jdatetime.date.fromgregorian(date=since.date()).strftime("%Y/%m/%d") if since else None
        page, found = 1, list(primary_matches)
        letter_type = 58
        while True:
            params = {"PageNumber": page, "Symbol": record["display_symbol"], "LetterType": letter_type, "search": "true"}
            if from_date:
                params["FromDate"] = from_date
            payload = self.client.get("/codal/monthly-announcements", params)
            with self.connect() as connection:
                endpoint = f"/codal/monthly-announcements?type={letter_type}&page={page}&from={from_date or ''}"
                self.save_raw(connection, record["symbol"], endpoint, payload, at.isoformat())
            if letter_type == 58:
                reports = parse_announcements(payload, record["symbol"])
                self.store_announcements(record["symbol"], reports)
            else:
                reports = parse_income_announcements(payload, record["symbol"])
            found.extend(report for report in reports if not since or since <= datetime.fromisoformat(report["published_at"]) <= at)
            pages = number(payload.get("Page")) or 1
            # Normal refresh only needs the latest page. A lookback scans all
            # result pages and includes revisions of older reporting periods.
            if not days or page >= pages or not payload["Letters"]:
                if letter_type == 58:
                    letter_type, page = 6, 1
                    continue
                break
            page += 1
        return found

    @staticmethod
    def _store_income_points(connection, symbol, points, captured_at):
        problems = []
        for point in points:
            previous = connection.execute("SELECT sales_ytd,net_profit_ytd FROM quarterly_income WHERE symbol=? AND year=? AND month=?",
                                          (symbol, point["year"], point["month"])).fetchone()
            if (previous and previous["sales_ytd"] is not None and previous["net_profit_ytd"] is not None
                    and (point["sales_ytd"] is None or point["net_profit_ytd"] is None)):
                problems.append("برخی ارقام صورت سود و زیان جدید ناقص‌اند؛ گزارش کامل قبلی حفظ شد.")
                continue
            connection.execute("""INSERT INTO quarterly_income
                (symbol,year,month,period_end,fiscal_month,fiscal_year_changed,sales_ytd,net_profit_ytd,
                 published_at,statement_key,raw_json,captured_at,gross_profit_ytd)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(symbol,year,month) DO UPDATE SET
                period_end=excluded.period_end,fiscal_month=excluded.fiscal_month,
                fiscal_year_changed=excluded.fiscal_year_changed,sales_ytd=excluded.sales_ytd,
                net_profit_ytd=excluded.net_profit_ytd,gross_profit_ytd=excluded.gross_profit_ytd,
                published_at=excluded.published_at,statement_key=excluded.statement_key,
                raw_json=excluded.raw_json,captured_at=excluded.captured_at""",
                               (symbol, point["year"], point["month"], point["period_end"], point["fiscal_month"],
                                int(point["fiscal_year_changed"]), point["sales_ytd"], point["net_profit_ytd"],
                                point["published_at"], point["statement_key"], json.dumps(point["raw"], ensure_ascii=False),
                                captured_at, point.get("gross_profit_ytd")))
        return problems

    @staticmethod
    def _mark_income_history_check(connection, symbol, summary):
        quarters = summary.get("net_margin_quarters") or []
        if quarters:
            connection.execute("INSERT OR REPLACE INTO income_history_checks VALUES (?,?,?,?)",
                               (symbol, quarters[-1]["period"], CALCULATION_VERSION, now_iso()))

    def needs_income_history(self, record):
        summary = json.loads(record["summary_json"])
        if not (summary.get("net_margin_history_missing") or summary.get("net_margin_gross_missing")):
            return False
        quarters = summary.get("net_margin_quarters") or []
        if not quarters:
            return False
        with self.connect() as connection:
            checked = connection.execute("SELECT latest_period,calculation_version FROM income_history_checks WHERE symbol=?",
                                         (record["symbol"],)).fetchone()
        return not checked or checked["latest_period"] != quarters[-1]["period"] or checked["calculation_version"] != CALCULATION_VERSION

    def refresh_margin_history(self, record):
        """Fetch only the missing income history, keeping monthly reports intact."""
        symbol, captured_at = record["symbol"], now_iso()
        with self.connect() as connection:
            cached = connection.execute("SELECT payload_json FROM raw_responses WHERE symbol=? AND endpoint='/stockInfo' ORDER BY last_seen DESC LIMIT 1",
                                        (symbol,)).fetchone()
        info = json.loads(cached[0]) if cached else self.client.get("/stockInfo", {"isin": record["isin"]})
        exchange = ((info or {}).get("exchange") or {}).get("isin")
        payload = self.client.get("/statements/income", {
            "isin": record["isin"], "exchange_isin": exchange, "periodicity": "q", "last_n": 16,
            "view_types": "origin", "scenarios": '["actual"]', "as_reported": "true", "currency": "IRR", "consolidated": "false"
        })
        points = parse_income_statements(payload)
        if not points:
            raise SourceError("تاریخچهٔ صورت سود و زیان برای بررسی حاشیه سود دریافت نشد.")
        with self.connect() as connection:
            self.save_raw(connection, symbol, "/statements/income?as_reported=true&consolidated=false", payload, captured_at)
            problems = self._store_income_points(connection, symbol, points, captured_at)
            if problems:
                raise SourceError(" ".join(dict.fromkeys(problems)))
            periods = [dict(row) for row in connection.execute("SELECT * FROM monthly_values WHERE symbol=?", (symbol,))]
            income = [dict(row) for row in connection.execute("SELECT * FROM quarterly_income WHERE symbol=?", (symbol,))]
            fiscal = json.loads(record["fiscal_json"]) if record["fiscal_json"] else None
            summary = self._calculate_summary(connection, periods, fiscal, income, record["market_value"])
            self._mark_income_history_check(connection, symbol, summary)
            connection.execute("UPDATE instruments SET summary_json=?,checked_at=? WHERE symbol=?",
                               (json.dumps(summary, ensure_ascii=False, allow_nan=False), captured_at, symbol))
            connection.execute("""INSERT INTO metadata VALUES ('revision','1')
                ON CONFLICT(key) DO UPDATE SET value=CAST(value AS INTEGER)+1""")

    def refresh_one(self, record, initial_problems=None):
        symbol, isin, captured_at = record["symbol"], record["isin"], now_iso()
        info, details, revenue, report, income, problems = None, None, None, None, None, list(initial_problems or [])
        report_params = {"tickers_identity": isin, "scenarios": "actual", "periodicity": "m", "last_n": 24,
                         "view_types": "origin", "sort_order": "asc", "as_reported": "true",
                         "export_domestic": "false", "report_history": "true", "currency": "IRR"}
        for endpoint, params in (("/stockInfo", {"isin": isin}), ("/stockMonthlyRevenue", {"isin": isin}),
                                 ("/productions/report", report_params)):
            try:
                data = self.client.get(endpoint, params)
                if not isinstance(data, dict):
                    raise SourceError("پاسخ گزارش نماد معتبر نیست.")
                with self.connect() as connection:
                    self.save_raw(connection, symbol, endpoint, data, captured_at)
                if endpoint == "/stockInfo":
                    info = data
                elif endpoint == "/stockMonthlyRevenue":
                    revenue = data
                else:
                    report = data
            except SourceError as error:
                if error.stop_batch:
                    raise
                problems.append(str(error))
        exchange = ((info or {}).get("exchange") or {}).get("isin")
        if exchange:
            try:
                details = self.client.get("/stockDetails", {"isin": isin, "exchange": exchange})
                with self.connect() as connection:
                    self.save_raw(connection, symbol, "/stockDetails", details, captured_at)
                if not isinstance(details, dict):
                    details = None
                    raise SourceError("اطلاعات سال مالی معتبر دریافت نشد.")
            except SourceError as error:
                if error.stop_batch:
                    raise
                problems.append(str(error))
        else:
            problems.append("اطلاعات شرکت از منبع دریافت نشد؛ اطلاعات قبلی حفظ شد.")
        income_points = []
        try:
            income_params = {"isin": isin, "exchange_isin": exchange, "periodicity": "q", "last_n": 16,
                             "view_types": "origin", "scenarios": '["actual"]', "as_reported": "true",
                             "currency": "IRR", "consolidated": "false"}
            income = self.client.get("/statements/income", income_params)
            with self.connect() as connection:
                self.save_raw(connection, symbol, "/statements/income?as_reported=true&consolidated=false", income, captured_at)
            income_points = parse_income_statements(income)
            if not income_points:
                problems.append("صورت سود و زیان فصلی معتبر دریافت نشد.")
        except (SourceError, ValueError) as error:
            if isinstance(error, SourceError) and error.stop_batch:
                raise
            problems.append(str(error) if isinstance(error, SourceError) else "پاسخ صورت سود و زیان معتبر نیست.")
        parsed = parse_periods(revenue) if revenue is not None else []
        if report is not None:
            parsed.extend(parse_report_cumulative_sales(report))
        if not any(p["metric"] == "report_cumulative_sales" and p["value"] is not None for p in parsed):
            problems.append("جمع فروش از ابتدای سال مالیِ گزارش تفصیلی دریافت نشد؛ نمودار ماهانه جایگزین آن نمی‌شود.")
        if details is not None and fiscal_year_details(details) is None:
            problems.append("سال مالی معتبر دریافت نشد.")
        with self.connect() as connection:
            for endpoint, data in (("/stockInfo", info), ("/stockDetails", details),
                                   ("/stockMonthlyRevenue", revenue), ("/productions/report", report)):
                if data is not None:
                    self.save_raw(connection, symbol, endpoint, data, captured_at)
            for point in parsed:
                connection.execute("""INSERT INTO monthly_values VALUES (?,?,?,?,?,?,?,?)
                    ON CONFLICT(symbol,metric,year,month) DO UPDATE SET
                    value=COALESCE(excluded.value,monthly_values.value),
                    prior_value=COALESCE(excluded.prior_value,monthly_values.prior_value),
                    raw_json=excluded.raw_json,captured_at=excluded.captured_at""",
                                   (symbol, point["metric"], point["year"], point["month"], point["value"], point["prior_value"],
                                    json.dumps(point["raw"], ensure_ascii=False, allow_nan=False), captured_at))
            problems.extend(self._store_income_points(connection, symbol, income_points, captured_at))
            periods = [dict(row) for row in connection.execute("SELECT * FROM monthly_values WHERE symbol=?", (symbol,))]
            fiscal = fiscal_year_details(details) if details else None
            if fiscal is None and record["fiscal_json"]:
                fiscal = json.loads(record["fiscal_json"])
            income_records = [dict(row) for row in connection.execute("SELECT * FROM quarterly_income WHERE symbol=?", (symbol,))]
            market_value = number((info or {}).get("marketCap"))
            effective_market_value = market_value if market_value is not None and market_value > 0 else record["market_value"]
            summary = self._calculate_summary(connection, periods, fiscal, income_records, effective_market_value)
            if income_points and not problems:
                self._mark_income_history_check(connection, symbol, summary)
            newest_announcement = connection.execute("""SELECT year,month FROM report_announcements
                WHERE symbol=? ORDER BY year DESC,month DESC LIMIT 1""", (symbol,)).fetchone()
            if newest_announcement and (not summary["report_year"] or
                    (newest_announcement["year"], newest_announcement["month"]) > (summary["report_year"], summary["report_month"])):
                problems.append("گزارش جدیدتر در کدال منتشر شده اما ارقام فروش آن هنوز از منبع دریافت نشده است.")
            if summary["report_year"] and not any(p["metric"] == "report_cumulative_sales" and p["value"] is not None for p in parsed):
                problems.append("آخرین گزارش ذخیره‌شده نمایش داده می‌شود.")
            status = "stale" if problems else "ready" if summary["report_year"] else "no_report"
            connection.execute("""UPDATE instruments SET company=COALESCE(?,company),
                market_value=COALESCE(?,market_value),fiscal_json=?,summary_json=?,status=?,error=?,checked_at=?,
                updated_at=COALESCE(?,updated_at) WHERE symbol=?""",
                               ((info or {}).get("namePouyaFa"), market_value if market_value and market_value > 0 else None,
                                json.dumps(fiscal) if fiscal else None, json.dumps(summary, ensure_ascii=False), status,
                                " ".join(dict.fromkeys(problems)) or None, captured_at,
                                now_iso() if not problems else None, symbol))
            connection.execute("""INSERT INTO metadata VALUES ('revision','1')
                ON CONFLICT(key) DO UPDATE SET value=CAST(value AS INTEGER)+1""")
        if problems:
            raise SourceError(" ".join(dict.fromkeys(problems)))
        return True

    def refresh(self, days=0, symbols=None):
        with self.lock:
            self.state.update(running=True, completed=0, updated=0, skipped=0, errors=0,
                              error=None, fatal_error=None, days=days)
        try:
            self.sync_dollar_data()
            self.seed(refresh_catalog=True)
            records = self.refresh_options(days, symbols)
            with self.lock:
                self.state.update(total=len(records), completed=0, updated=0, skipped=0, errors=0, error=None, days=days, fatal_error=None)
            with self.connect() as connection:
                self.set_meta(connection, "last_attempt", now_iso())
                self.set_meta(connection, "initialized", 1)
            for record in records:
                try:
                    with self.connect() as connection:
                        enabled = connection.execute("SELECT enabled FROM instruments WHERE symbol=?", (record["symbol"],)).fetchone()
                    if not enabled or not enabled[0]:
                        with self.lock:
                            self.state["skipped"] += 1
                        continue
                    at = datetime.now(IRAN_TIMEZONE)
                    problems = []
                    checkpoint = self.report_download_checkpoint(record)
                    try:
                        reports = self.fetch_announcements(record, days, at)
                    except (SourceError, requests.RequestException) as error:
                        if isinstance(error, SourceError) and error.stop_batch:
                            raise
                        if days:
                            raise SourceError("بررسی تاریخ انتشار گزارش‌ها ناموفق بود؛ پوشش کامل بازهٔ انتخابی قابل تأیید نیست.") from error
                        reports = []
                        problems.append("تاریخ انتشار گزارش از منبع اطلاعیه‌ها دریافت نشد.")
                    unchanged = not problems and checkpoint is not None and not (announcement_fingerprints(reports) - checkpoint)
                    if unchanged and self.needs_income_history(record):
                        self.refresh_margin_history(record)
                        with self.lock:
                            self.state["updated"] += 1
                    elif (days and not reports) or unchanged:
                        with self.connect() as connection:
                            connection.execute("UPDATE instruments SET checked_at=? WHERE symbol=?", (at.isoformat(), record["symbol"]))
                        with self.lock:
                            self.state["skipped"] += 1
                    else:
                        self.refresh_one(record, problems)
                        if not problems:
                            self.save_report_download_checkpoint(record["symbol"], reports)
                        with self.connect() as connection:
                            self.set_meta(connection, "last_successful_update", now_iso())
                        with self.lock:
                            self.state["updated"] += 1
                except Exception as error:
                    message = str(error) if isinstance(error, SourceError) else "بروزرسانی گزارش نماد ناموفق بود."
                    with self.connect() as connection:
                        connection.execute("UPDATE instruments SET status='stale',error=?,checked_at=? WHERE symbol=?",
                                           (message, now_iso(), record["symbol"]))
                    with self.lock:
                        self.state["errors"] += 1
                        self.state["error"] = message
                        if isinstance(error, SourceError) and error.stop_batch:
                            self.state["fatal_error"] = message
                    if isinstance(error, SourceError) and error.stop_batch:
                        break
                finally:
                    with self.lock:
                        self.state["completed"] += 1
        except Exception as error:
            message = str(error) if isinstance(error, SourceError) else "بروزرسانی گزارش‌ها ناموفق بود."
            with self.lock:
                self.state.update(errors=self.state["errors"] + 1, error=message, fatal_error=message)
        finally:
            with self.lock:
                self.state.update(running=False)
                finished = dict(self.state)
            if self.ready:
                try:
                    with self.connect() as connection:
                        self.set_meta(connection, "last_refresh_result", json.dumps(finished, ensure_ascii=False))
                except (OSError, sqlite3.Error):
                    logging.getLogger(__name__).exception("Could not persist monthly refresh counters")
