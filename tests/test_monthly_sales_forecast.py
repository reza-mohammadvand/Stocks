import math
import unittest

from monthly_reports import month_index, month_key
from monthly_sales_forecast import forecast_dollar_sales


class DollarSalesForecastTests(unittest.TestCase):
    def setUp(self):
        self.last = month_index(1405, 9)
        self.end = month_index(1405, 12)
        self.dollars = {month_key(index): 100 for index in range(self.last - 20, self.end + 1)}
        self.sales = {month_key(index): 10000 for index in range(self.last - 20, self.last + 1)}

    def run_forecast(self, end=None, latest=None, ytd=90000):
        return forecast_dollar_sales(self.last, self.end if end is None else end,
                                     self.sales[month_key(self.last)] if latest is None else latest,
                                     ytd, lambda year, month: self.sales.get((year, month)), self.dollars)

    def test_forecast_uses_previous_month_dollar_and_target_month_dollar(self):
        self.dollars[month_key(self.last)] = 200
        self.sales[month_key(self.last)] = 20000
        for offset, price in enumerate((300, 400, 500), 1):
            self.dollars[month_key(self.last + offset)] = price
        result = self.run_forecast(ytd=100000)
        self.assertEqual([row["sales_amount"] for row in result["sales_forecast"]], [30000, 40000, 50000])
        self.assertEqual([row["weighted_growth_percent"] for row in result["sales_forecast"]], [0, 0, 0])
        self.assertEqual(result["annual_expected_sales"], 220000)

    def test_growth_cap_applies_to_seasonal_and_each_rolling_input(self):
        self.sales[month_key(self.last - 11)] = 20000
        result = self.run_forecast()
        first = result["sales_forecast"][0]
        self.assertEqual(first["seasonal_growth_percent"], 100)
        self.assertEqual(first["applied_seasonal_growth_percent"], 50)
        self.assertEqual(first["rolling_growth_percent"], 0)
        self.assertEqual(first["weighted_growth_percent"], 25)
        self.assertEqual(first["sales_amount"], 12500)
        self.assertEqual(first["rolling_growth_inputs"][0]["applied_growth_percent"], 50)
        second = result["sales_forecast"][1]
        self.assertTrue(second["rolling_growth_inputs"][-1]["is_forecast"])
        self.assertEqual(second["rolling_growth_inputs"][-1]["growth_percent"], 25)
        # The old +100% month leaves the rolling window; the new +25% enters it.
        self.assertAlmostEqual(second["rolling_growth_percent"], (-50 + 25) / 12)

    def test_negative_growth_is_not_floored_at_minus_fifty(self):
        self.sales[month_key(self.last - 11)] = 2500
        first = self.run_forecast()["sales_forecast"][0]
        self.assertEqual(first["seasonal_growth_percent"], -75)
        self.assertEqual(first["applied_seasonal_growth_percent"], -75)
        self.assertEqual(first["rolling_growth_inputs"][0]["applied_growth_percent"], -75)
        self.assertAlmostEqual(first["weighted_growth_percent"], (-75 + (-75 + 50) / 12) / 2)

    def test_missing_future_dollar_never_returns_a_partial_annual_total(self):
        self.dollars.pop(month_key(self.end))
        result = self.run_forecast()
        self.assertEqual(len(result["sales_forecast"]), 2)
        self.assertIsNone(result["annual_expected_sales"])
        self.assertIsNone(result["forecast_sales_total"])
        self.assertEqual(result["forecast_issue_period"], "1405/12")
        self.assertEqual(result["forecast_input_period"], "1405/12")
        self.assertIn("missing_dollar_rate", result["warnings"])

    def test_missing_rolling_history_is_not_averaged_over_fewer_months(self):
        self.sales.pop(month_key(self.last - 12))
        result = self.run_forecast()
        self.assertIsNone(result["annual_expected_sales"])
        self.assertEqual(result["sales_forecast"], [])
        self.assertIn("missing_forecast_history", result["warnings"])

    def test_invalid_dollars_or_zero_history_base_do_not_become_valid_rates(self):
        for value in (0, -1, True, math.nan, math.inf):
            with self.subTest(dollar=value):
                self.dollars[month_key(self.last)] = value
                self.assertIn("missing_dollar_rate", self.run_forecast()["warnings"])
        self.dollars[month_key(self.last)] = 100
        self.sales[month_key(self.last - 12)] = 0
        self.assertIn("invalid_forecast_base", self.run_forecast()["warnings"])

    def test_completed_fiscal_year_uses_actuals_without_dollar_inputs(self):
        self.dollars.clear()
        result = self.run_forecast(end=self.last)
        self.assertEqual(result["annual_expected_sales"], 90000)
        self.assertEqual(result["forecast_sales_total"], 0)
        self.assertEqual(result["warnings"], [])


if __name__ == "__main__":
    unittest.main()
