"""Standalone fiscal-quarter margins from as-reported income statements."""

import math
from datetime import datetime

import jdatetime


MARGIN_WARNINGS = {
    "missing_income_statements": "صورت‌های سود و زیان فصلی برای حاشیه سود انتظاری دریافت نشده‌اند.",
    "incomplete_margin_quarters": "چهار فصل متوالی با سود خالص و فروش معتبر برای حاشیه سود انتظاری موجود نیست.",
    "incomplete_outlier_margin_history": "یکی از اجزای حاشیه سود غیرعادی است، اما ۱۲ فصل معتبر برای بررسی آن موجود نیست؛ اصلاح هنوز اعمال نشده است.",
    "invalid_outlier_margin_reference": "میانگین حاشیه سود ۱۲ فصل صفر یا منفی است؛ مقایسهٔ درصدی برای اصلاح مقدار غیرعادی معتبر نیست.",
    "missing_outlier_gross_margin": "مقدار غیرعادی حاشیه سود شناسایی شد، اما سود ناخالص همان فصل‌ها برای جایگزینی موجود نیست.",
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
            "sales_ytd": amount(44), "net_profit_ytd": amount(66), "gross_profit_ytd": amount(52),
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
        "net_margin_original_components": {}, "net_margin_adjustments": [],
        "net_margin_twelve_quarter_average": None, "net_margin_reference_quarters": [],
        "net_margin_history_missing": False, "net_margin_gross_missing": False,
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
        item = {"period": period_name(index), "sales": None, "net_profit": None, "margin": None,
                "gross_profit": None, "gross_margin": None, "issue": None}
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
        gross = finite_number(row.get("gross_profit_ytd"))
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
            previous_gross = finite_number(previous.get("gross_profit_ytd"))
            gross = gross - previous_gross if gross is not None and previous_gross is not None else None
        item.update(sales=sales, net_profit=profit, gross_profit=gross, fiscal_quarter=fiscal_month // 3)
        if sales <= 0:
            item["issue"] = "فروش مستقل فصل صفر یا منفی است؛ حاشیه سود قابل محاسبه نیست."
            return item
        margin = profit / sales * 100
        if not math.isfinite(margin):
            item["issue"] = "حاشیه سود فصل معتبر نیست."
            return item
        item["margin"] = margin
        if gross is not None:
            gross_margin = gross / sales * 100
            item["gross_margin"] = gross_margin if math.isfinite(gross_margin) else None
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
    original = {"latest": quarters[-1]["margin"], "four_quarter_average": average, "seasonal": quarters[0]["margin"]}
    applied = dict(original)
    result["net_margin_original_components"] = dict(original)
    candidates = [key for key, value in original.items() if value > 0
                  and all(value >= 2 * other for name, other in original.items() if name != key)]
    if candidates:
        history = [quarter(index) for index in range(latest - 33, latest + 1, 3)]
        result["net_margin_reference_quarters"] = history
        if any(point["margin"] is None for point in history):
            result["net_margin_history_missing"] = True
            result["warnings"].append("incomplete_outlier_margin_history")
        else:
            reference = math.fsum(point["margin"] for point in history) / 12
            result["net_margin_twelve_quarter_average"] = reference
            if reference <= 0:
                result["warnings"].append("invalid_outlier_margin_reference")
            else:
                gross_components = {"latest": quarters[-1]["gross_margin"], "seasonal": quarters[0]["gross_margin"],
                                    "four_quarter_average": math.fsum(point["gross_margin"] for point in quarters) / 4
                                    if all(point["gross_margin"] is not None for point in quarters) else None}
                for key in candidates:
                    if original[key] <= 1.5 * reference:
                        continue
                    replacement = gross_components[key]
                    if replacement is None:
                        result["net_margin_gross_missing"] = True
                        result["warnings"].append("missing_outlier_gross_margin")
                        continue
                    applied[key] = replacement
                    periods = [point["period"] for point in quarters] if key == "four_quarter_average" else [
                        quarters[-1 if key == "latest" else 0]["period"]]
                    result["net_margin_adjustments"].append({"component": key, "periods": periods,
                        "original": original[key], "replacement": replacement, "replacement_type": "gross",
                        "reference_average": reference})
    result.update(net_margin_latest=applied["latest"], net_margin_seasonal=applied["seasonal"],
                  net_margin_four_quarter_average=applied["four_quarter_average"],
                  expected_net_margin=math.fsum(result["net_margin_weights"][key] * value for key, value in applied.items()))
    return result
