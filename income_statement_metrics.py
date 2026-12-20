"""Standalone fiscal-quarter margins from as-reported income statements."""

import math
from datetime import datetime

import jdatetime


MARGIN_WARNINGS = {
    "missing_income_statements": "صورت‌های سود و زیان فصلی برای حاشیه سود انتظاری دریافت نشده‌اند.",
    "incomplete_margin_quarters": "چهار فصل متوالی با سود خالص و فروش معتبر برای حاشیه سود انتظاری موجود نیست.",
}


def finite_number(value):
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError, OverflowError):
        return None


def parse_income_statements(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise ValueError("Invalid quarterly income-statement response")
    records = {}
    for item in payload["items"]:
        if not isinstance(item, dict) or item.get("scenario") != "Actual" or item.get("isArchived") or item.get("isEmpty"):
            continue
        if item.get("statementType") not in {"IncomeStatement", "InterimIncomeStatement", "AnnualIncomeStatement"}:
            continue
        try:
            ending = datetime.strptime(str(item["periodEndingDate"]), "%Y%m%d").date()
            period = jdatetime.date.fromgregorian(date=ending)
        except (KeyError, ValueError, TypeError):
            continue
        if item.get("currency") not in (None, "IRR"):
            raise ValueError("Income statement currency must be IRR")
        rows = [row for row in item.get("statementItems", []) if isinstance(row, dict)]

        def amount(key):
            matches = [row for row in rows if row.get("statementItemKey") == key]
            return finite_number(matches[0].get("valueOrigin")) if len(matches) == 1 else None

        record = {
            "year": period.year, "month": period.month, "period_end": period.strftime("%Y/%m/%d"),
            "fiscal_month": finite_number(item.get("fiscalMonth")),
            "fiscal_year_changed": bool(item.get("isFiscalYearChanged")),
            "sales_ytd": amount(44), "net_profit_ytd": amount(66),
            "published_at": str(item.get("publishDate") or ""),
            "statement_key": str(item.get("statementKey") or ""), "raw": item,
        }
        key = (period.year, period.month)
        rank = (record["published_at"], finite_number(item.get("statementKey")) or 0)
        if key not in records or rank > records[key][0]:
            records[key] = (rank, record)
    return [record for _, record in records.values()]


def calculate_expected_net_margin(records, fiscal):
    result = {
        "expected_net_margin": None, "net_margin_latest": None,
        "net_margin_four_quarter_average": None, "net_margin_seasonal": None,
        "net_margin_quarters": [], "net_margin_next_period": None,
        "net_margin_seasonal_period": None, "net_margin_issue": None,
        "net_margin_weights": {"latest": .5, "four_quarter_average": .3, "seasonal": .2},
        "warnings": [],
    }
    if not records or not fiscal:
        result["warnings"].append("missing_income_statements")
        return result
    indexed = {int(row["year"]) * 12 + int(row["month"]) - 1: row for row in records}
    latest = max(indexed)

    def period_name(index):
        year, month = divmod(index, 12)
        return f"{year:04d}/{month + 1:02d}"

    def quarter(index):
        row = indexed.get(index)
        item = {"period": period_name(index), "sales": None, "net_profit": None, "margin": None, "issue": None}
        if row is None:
            item["issue"] = "صورت سود و زیان این فصل موجود نیست."
            return item
        item.update(period_end=row["period_end"], statement_key=row["statement_key"], published_at=row["published_at"])
        # A historical statement retains its own fiscal counter after a
        # company changes year-end. Do not reinterpret it with today's end.
        fiscal_month = row["fiscal_month"]
        if row["fiscal_year_changed"] or fiscal_month not in (3, 6, 9, 12):
            item["issue"] = "طول دورهٔ گزارش سه‌ماهه نیست یا تغییر دورهٔ مالی، تفکیک فصل را نامشخص کرده است."
            return item
        sales, profit = finite_number(row["sales_ytd"]), finite_number(row["net_profit_ytd"])
        if sales is None or profit is None:
            item["issue"] = "مبلغ فروش یا سود خالص گزارش موجود نیست."
            return item
        if fiscal_month != 3:
            previous = indexed.get(index - 3)
            if (previous is None or previous["fiscal_year_changed"]
                    or previous["fiscal_month"] != fiscal_month - 3
                    or finite_number(previous["sales_ytd"]) is None or finite_number(previous["net_profit_ytd"]) is None):
                item["issue"] = "گزارش تجمعی فصل قبل برای محاسبهٔ سود خالص و فروش مستقل این فصل موجود نیست."
                return item
            sales -= finite_number(previous["sales_ytd"])
            profit -= finite_number(previous["net_profit_ytd"])
        item.update(sales=sales, net_profit=profit, fiscal_quarter=fiscal_month // 3)
        if sales <= 0:
            item["issue"] = "فروش مستقل فصل صفر یا منفی است؛ حاشیه سود قابل محاسبه نیست."
            return item
        margin = profit / sales * 100
        if not math.isfinite(margin):
            item["issue"] = "حاشیه سود فصل معتبر نیست."
            return item
        item["margin"] = margin
        return item

    quarters = [quarter(index) for index in range(latest - 9, latest + 1, 3)]
    result.update(net_margin_quarters=quarters, net_margin_next_period=period_name(latest + 3),
                  net_margin_seasonal_period=period_name(latest + 3 - 12),
                  net_margin_latest=quarters[-1]["margin"], net_margin_seasonal=quarters[0]["margin"])
    invalid = [item for item in quarters if item["margin"] is None]
    if invalid:
        result["warnings"].append("incomplete_margin_quarters")
        result["net_margin_issue"] = "؛ ".join(item["period"] + ": " + item["issue"] for item in invalid)
        return result
    average = math.fsum(item["margin"] for item in quarters) / 4
    result.update(net_margin_four_quarter_average=average,
                  expected_net_margin=.5 * quarters[-1]["margin"] + .3 * average + .2 * quarters[0]["margin"])
    return result
