"""Sequential dollar-normalized sales forecast with capped monthly growth."""

import math


def _period(index):
    year, month = divmod(index, 12)
    return year, month + 1


class _MissingInput(ValueError):
    def __init__(self, code, index):
        self.code, self.index = code, index


def forecast_dollar_sales(last_index, end_index, latest_sales, actual_ytd, monthly_sales, dollar_rates):
    result = {"annual_expected_sales": None, "forecast_sales_total": None,
              "remaining_months": end_index - last_index, "sales_forecast": [],
              "forecast_issue_period": None, "forecast_input_period": None, "warnings": [],
              "forecast_method": "dollar_weighted_50_50", "growth_cap_percent": 50,
              "rolling_growth_months": 12}
    if end_index == last_index:
        result.update(annual_expected_sales=actual_ytd, forecast_sales_total=0)
        return result
    if latest_sales is None or latest_sales < 0:
        result["warnings"].append("missing_forecast_anchor" if latest_sales is None else "invalid_forecast_base")
        return result

    def dollar(index):
        value = dollar_rates.get(_period(index))
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise _MissingInput("missing_dollar_rate", index)
        return value

    historical_growth, estimated_growth = {}, {}

    def actual_growth(index):
        if index not in historical_growth:
            current, previous = monthly_sales(*_period(index)), monthly_sales(*_period(index - 1))
            if current is None or previous is None:
                raise _MissingInput("missing_forecast_history", index if current is None else index - 1)
            if current < 0 or previous <= 0:
                raise _MissingInput("invalid_forecast_base", index if current < 0 else index - 1)
            try:
                rate = (current / dollar(index)) / (previous / dollar(index - 1)) - 1
            except (OverflowError, ZeroDivisionError):
                raise _MissingInput("invalid_forecast_value", index) from None
            if not math.isfinite(rate):
                raise _MissingInput("invalid_forecast_value", index)
            historical_growth[index] = rate
        return historical_growth[index]

    estimate = latest_sales
    for index in range(last_index + 1, end_index + 1):
        year, month = _period(index)
        try:
            previous_dollar, current_dollar = dollar(index - 1), dollar(index)
            seasonal_growth = actual_growth(index - 12)
            inputs = []
            for previous_index in range(index - 12, index):
                predicted = previous_index in estimated_growth
                rate = estimated_growth[previous_index] if predicted else actual_growth(previous_index)
                previous_year, previous_month = _period(previous_index)
                inputs.append({"year": previous_year, "month": previous_month,
                               "growth_percent": rate * 100, "applied_growth_percent": min(rate, .5) * 100,
                               "is_forecast": predicted})
            rolling_growth = math.fsum(point["applied_growth_percent"] / 100 for point in inputs) / 12
            applied_seasonal_growth = min(seasonal_growth, .5)
            weighted_growth = .5 * applied_seasonal_growth + .5 * rolling_growth
            previous_usd_sales = estimate / previous_dollar
            usd_sales = previous_usd_sales * (1 + weighted_growth)
            next_sales = usd_sales * current_dollar
            if not all(math.isfinite(value) for value in (previous_usd_sales, usd_sales, next_sales)):
                raise _MissingInput("invalid_forecast_value", index)
        except _MissingInput as error:
            input_year, input_month = _period(error.index)
            result["warnings"].append(error.code)
            result["forecast_issue_period"] = f"{year:04d}/{month:02d}"
            result["forecast_input_period"] = f"{input_year:04d}/{input_month:02d}"
            break
        result["sales_forecast"].append({
            "year": year, "month": month,
            "previous_month_sales": estimate, "previous_month_dollar_price": previous_dollar,
            "previous_month_sales_usd": previous_usd_sales, "dollar_price": current_dollar,
            "seasonal_growth_percent": seasonal_growth * 100,
            "applied_seasonal_growth_percent": applied_seasonal_growth * 100,
            "rolling_growth_percent": rolling_growth * 100, "weighted_growth_percent": weighted_growth * 100,
            "rolling_growth_inputs": inputs, "growth_factor": 1 + weighted_growth,
            "sales_usd": usd_sales, "sales_amount": next_sales,
        })
        estimated_growth[index], estimate = weighted_growth, next_sales
    if len(result["sales_forecast"]) == result["remaining_months"]:
        try:
            forecast_total = math.fsum(point["sales_amount"] for point in result["sales_forecast"])
            annual_total = actual_ytd + forecast_total
        except OverflowError:
            annual_total = math.inf
        if math.isfinite(annual_total):
            result.update(annual_expected_sales=annual_total, forecast_sales_total=forecast_total)
        else:
            result["warnings"].append("invalid_forecast_value")
    return result
