import copy
import unittest

import jdatetime

from income_statement_metrics import calculate_expected_net_margin, parse_income_statements


def statement(year, month, fiscal_month, sales, profit, key=1):
    return {
        "statementType": "InterimIncomeStatement", "scenario": "Actual", "fiscalMonth": fiscal_month,
        "periodEndingDate": int(jdatetime.date(year, month, 28).togregorian().strftime("%Y%m%d")),
        "isFiscalYearChanged": False, "statementKey": key, "publishDate": "2026-10-22 14:37:13",
        "statementItems": [{"statementItemKey": 44, "valueOrigin": sales},
                           {"statementItemKey": 66, "valueOrigin": profit},
                           {"statementItemKey": 52, "valueOrigin": 999999999},
                           {"statementItemKey": 64, "valueOrigin": 888888888}],
    }


class IncomeStatementMarginTests(unittest.TestCase):
    fiscal = {"month": 12, "day": 29}

    def folad(self):
        values = [
            (1404, 6, 6, 1608734238000000, 253913965000000),
            (1404, 9, 9, 2488064414000000, 442844831000000),
            (1404, 12, 12, 3668860246000000, 1003001014000000),
            (1405, 3, 3, 834166799000000, 120356493000000),
            (1405, 6, 6, 2509422184000000, 591629286000000),
        ]
        return {"items": [statement(*row, key=index) for index, row in enumerate(values, 1)]}

    def test_folad_four_standalone_quarters_and_next_season_of_previous_year(self):
        records = parse_income_statements(self.folad())
        result = calculate_expected_net_margin(records, self.fiscal)
        expected = [188930866 / 879330176 * 100, 560156183 / 1180795832 * 100,
                    120356493 / 834166799 * 100, 471272793 / 1675255385 * 100]
        self.assertEqual([row["period"] for row in result["net_margin_quarters"]], ["1404/09", "1404/12", "1405/03", "1405/06"])
        self.assertEqual(result["net_margin_next_period"], "1405/09")
        self.assertEqual(result["net_margin_seasonal_period"], "1404/09")
        self.assertAlmostEqual(result["net_margin_seasonal"], expected[0])
        for row, value in zip(result["net_margin_quarters"], expected):
            self.assertAlmostEqual(row["margin"], value)
        self.assertEqual(result["net_margin_quarters"][-1]["sales"], 1675255385000000)
        self.assertEqual(result["net_margin_quarters"][-1]["net_profit"], 471272793000000)
        self.assertAlmostEqual(result["expected_net_margin"], .5 * expected[-1] + .3 * sum(expected) / 4 + .2 * expected[0])
        self.assertEqual(result["warnings"], [])

    def test_first_fiscal_quarter_does_not_subtract_previous_year_annual_total(self):
        result = calculate_expected_net_margin(parse_income_statements(self.folad()), self.fiscal)
        spring = result["net_margin_quarters"][2]
        self.assertEqual(spring["net_profit"], 120356493000000)
        self.assertEqual(spring["sales"], 834166799000000)

    def test_non_calendar_fiscal_year_and_next_first_quarter(self):
        rows = [statement(1404, 9, 3, 100, 10), statement(1404, 12, 6, 300, 50),
                statement(1405, 3, 9, 400, 80), statement(1405, 6, 12, 600, 160)]
        result = calculate_expected_net_margin(parse_income_statements({"items": rows}), {"month": 6})
        self.assertEqual(result["net_margin_next_period"], "1405/09")
        self.assertEqual(result["net_margin_seasonal_period"], "1404/09")
        self.assertAlmostEqual(result["expected_net_margin"], 29.5)

    def test_kachad_history_keeps_old_report_calendar_after_year_end_changed(self):
        values = [(1404, 6, 6, 421109391e6, 123728425e6),
                  (1404, 9, 9, 656759065e6, 152166955e6),
                  (1404, 12, 3, 249211279e6, 75257854e6),
                  (1405, 3, 6, 530972391e6, 130120449e6),
                  (1405, 6, 9, 939149116e6, 208468727e6)]
        records = parse_income_statements({"items": [statement(*value) for value in values]})
        result = calculate_expected_net_margin(records, {"month": 9})
        self.assertEqual(result["net_margin_quarters"][0]["sales"], 235649674e6)
        self.assertEqual(result["net_margin_quarters"][1]["sales"], 249211279e6)
        self.assertAlmostEqual(result["expected_net_margin"], 18.080917623914505)
        self.assertEqual(result["warnings"], [])

    def test_mean_is_arithmetic_mean_of_margins_not_aggregate_profit_over_sales(self):
        rows = [statement(1405, 3, 3, 100, 10), statement(1405, 6, 6, 1100, 510),
                statement(1405, 9, 9, 1200, 550), statement(1405, 12, 12, 1300, 570)]
        result = calculate_expected_net_margin(parse_income_statements({"items": rows}), self.fiscal)
        self.assertEqual(result["net_margin_four_quarter_average"], 30)
        self.assertEqual(result["expected_net_margin"], 21)

    def test_losses_and_zero_profit_are_valid(self):
        rows = [statement(1405, 3, 3, 100, -40), statement(1405, 6, 6, 200, -60),
                statement(1405, 9, 9, 300, -70), statement(1405, 12, 12, 400, -70)]
        result = calculate_expected_net_margin(parse_income_statements({"items": rows}), self.fiscal)
        self.assertEqual(result["net_margin_latest"], 0)
        self.assertEqual(result["expected_net_margin"], -13.25)
        self.assertEqual(result["warnings"], [])

    def test_missing_middle_quarter_cannot_be_replaced_by_older_quarter(self):
        payload = self.folad()
        del payload["items"][2]
        result = calculate_expected_net_margin(parse_income_statements(payload), self.fiscal)
        self.assertIsNone(result["expected_net_margin"])
        self.assertIn("1404/12", result["net_margin_issue"])

    def test_missing_predecessor_cumulative_statement_does_not_become_a_single_quarter(self):
        payload = self.folad()
        del payload["items"][0]
        result = calculate_expected_net_margin(parse_income_statements(payload), self.fiscal)
        self.assertIsNone(result["net_margin_seasonal"])
        self.assertIsNone(result["expected_net_margin"])

    def test_missing_net_profit_in_latest_report_does_not_fall_back_to_an_older_latest(self):
        payload = self.folad()
        payload["items"][-1]["statementItems"] = [row for row in payload["items"][-1]["statementItems"] if row["statementItemKey"] != 66]
        result = calculate_expected_net_margin(parse_income_statements(payload), self.fiscal)
        self.assertIsNone(result["net_margin_latest"])
        self.assertIsNone(result["expected_net_margin"])
        self.assertEqual(result["net_margin_quarters"][-1]["period"], "1405/06")

    def test_zero_quarterly_sales_and_fiscal_year_change_are_reported(self):
        for changed in (False, True):
            payload = self.folad()
            if changed:
                payload["items"][-1]["isFiscalYearChanged"] = True
            else:
                payload["items"][-1]["statementItems"][0]["valueOrigin"] = 834166799000000
            result = calculate_expected_net_margin(parse_income_statements(payload), self.fiscal)
            self.assertIsNone(result["expected_net_margin"])
            self.assertIn("incomplete_margin_quarters", result["warnings"])

    def test_latest_revision_wins_and_forecasts_are_excluded(self):
        payload = self.folad()
        revised = copy.deepcopy(payload["items"][-1])
        revised["publishDate"] = "2026-11-01 10:00:00"
        revised["statementKey"] = 99
        revised["statementItems"][1]["valueOrigin"] = 600000000000000
        forecast = copy.deepcopy(revised)
        forecast.update(scenario="Budget", periodEndingDate=20261221)
        payload["items"].extend([revised, forecast])
        records = parse_income_statements(payload)
        self.assertEqual(len(records), 5)
        latest = next(row for row in records if (row["year"], row["month"]) == (1405, 6))
        self.assertEqual(latest["statement_key"], "99")
        self.assertEqual(latest["net_profit_ytd"], 600000000000000)

    def test_currency_mismatch_is_not_silently_combined(self):
        payload = self.folad()
        payload["items"][0]["currency"] = "USD"
        with self.assertRaises(ValueError):
            parse_income_statements(payload)


if __name__ == "__main__":
    unittest.main()
