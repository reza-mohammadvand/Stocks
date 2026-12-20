import copy
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

import jdatetime

from monthly_reports import (
    BourseViewMonthlyClient, MonthlyReportsService, SourceError,
    IRAN_TIMEZONE, calculate_growth, fiscal_year_details, parse_periods, parse_announcements,
    parse_report_cumulative_sales,
    calculate_expected_earnings,
    MONTHLY_REPORT_INSTRUMENTS,
)


def report(values):
    return {"مبلغ فروش": [
        {"yearNum": year, "monthNum": month, "currentValue": value, "prevValue": prior}
        for year, month, value, prior in values
    ]}


def reported_periods(values):
    return [{"metric": "report_cumulative_sales", "year": year, "month": month,
             "value": value, "prior_value": prior} for year, month, value, prior in values]


def detailed_report(values, fill_previous_year=False):
    points = {}
    for year, month, value, prior in values:
        points[(year, month)] = value
        if prior is not None:
            points[(year - 1, month)] = prior
    if fill_previous_year and values:
        prior_year = max(row[0] for row in values) - 1
        previous = sorted((month, value) for (year, month), value in points.items() if year == prior_year and value is not None)
        if previous:
            last_month, last_value = previous[-1]
            step = last_value - previous[-2][1] if len(previous) > 1 else last_value
            for month in range(last_month + 1, 13):
                points[(prior_year, month)] = last_value + (month - last_month) * step
    items = []
    for (year, month), value in points.items():
        ending = jdatetime.date(year, month, 20).togregorian().strftime("%Y%m%d")
        items.append({"statementType": "MonthlyProduction", "scenario": "Actual", "periodEndingDate": int(ending),
                      "statementKey": year * 12 + month, "publishTime": "2026-01-01 10:00:00",
                      "productionItems": [{"productionItemKey": 4002, "productKey": 999999, "unitKey": 4,
                                           "valueOrigin": value / 1000000 if value is not None else None}]})
    return {"items": items, "price_item": []}


class GrowthTests(unittest.TestCase):
    def test_folad_ytd_and_monthly_use_different_comparison_periods(self):
        current = [49048553, 271401732, 816689257, 1325732097, 1870004026, 2509422184, 3172061674, 3934013896]
        prior = [240568919, 567876870, 804688699, 1054947302, 1274443025, 1608734238, 1798278417, 2097020559]
        periods = reported_periods([(1405, month, value * 1000000, prior[month - 1] * 1000000) for month, value in enumerate(current, 1)])
        periods.extend(reported_periods([(1404, month, value * 1000000, None) for month, value in (
            (9, 2362294472), (10, 2816296379), (11, 3257588020), (12, 3668860246))]))
        result = calculate_growth(periods, {"month": 12, "day": 29, "month_end": True})
        self.assertAlmostEqual(result["cumulative_growth"], 87.60015866873529)
        self.assertAlmostEqual(result["monthly_growth"], 14.98744543582815)
        self.assertEqual(result["sales_amount"], 761952222000000)
        self.assertEqual(result["previous_month_sales"], 662639490000000)
        self.assertEqual(result["fiscal_ytd_sales"], 3934013896000000)
        self.assertEqual(result["previous_fiscal_ytd_sales"], 2097020559000000)
        self.assertEqual(sum(row["sales_amount"] for row in result["monthly_sales"]), result["fiscal_ytd_sales"])
        self.assertEqual(result["fiscal_year"], "1405/12/29")
        self.assertEqual(result["expected_months"], 8)
        self.assertEqual(result["warnings"], [])
        self.assertEqual(result["remaining_months"], 4)
        expected_annual_million_rials = 3934013896 + 761952222 / 298742142 * (3668860246 - 2097020559)
        self.assertAlmostEqual(result["annual_expected_sales"] / 1000000, expected_annual_million_rials, places=4)

    def test_fiscal_year_begins_after_actual_end_month(self):
        periods = reported_periods([(1405, 6, 1000, 100), (1405, 7, 120, 100), (1405, 8, 300, 200)])
        result = calculate_growth(periods, {"month": 6, "day": 31, "month_end": True})
        self.assertEqual(result["fiscal_year"], "1406/06/31")
        self.assertEqual(result["expected_months"], 2)
        self.assertEqual(result["cumulative_growth"], 50)
        self.assertEqual(result["monthly_growth"], 50)
        self.assertEqual(result["monthly_sales"][0]["sales_amount"], 120)
        self.assertEqual(result["sales_amount"], 180)

    def test_monthly_growth_crosses_calendar_year(self):
        periods = reported_periods([(1404, 11, 0, 0), (1404, 12, 100, 50), (1405, 1, 150, 100)])
        result = calculate_growth(periods, {"month": 12, "day": 29, "month_end": True})
        self.assertEqual(result["monthly_growth"], 50)
        self.assertEqual(result["cumulative_growth"], 50)
        self.assertEqual(result["sales_amount"], 150)

    def test_missing_intermediate_month_does_not_invent_monthly_sales(self):
        result = calculate_growth(reported_periods([(1405, 1, 100, 50), (1405, 3, 150, 100)]),
                                  {"month": 12, "day": 29, "month_end": True})
        self.assertEqual(result["cumulative_growth"], 50)
        self.assertIsNone(result["sales_amount"])
        self.assertIsNone(result["monthly_growth"])
        self.assertIn("incomplete_fiscal_period", result["warnings"])

    def test_zero_current_sales_are_valid_and_zero_base_is_undefined(self):
        periods = reported_periods([(1404, 11, 80, 40), (1404, 12, 100, 50), (1405, 1, 0, 100)])
        result = calculate_growth(periods, {"month": 12, "day": 29})
        self.assertEqual(result["monthly_growth"], -100)
        self.assertEqual(result["cumulative_growth"], -100)
        periods[-1]["prior_value"] = 0
        self.assertIsNone(calculate_growth(periods, {"month": 12, "day": 29})["cumulative_growth"])

    def test_fiscal_metadata_fallback_and_no_fabricated_year(self):
        self.assertEqual(fiscal_year_details({"overall": {"fiscalYear": 20270320}})["month"], 12)
        self.assertIsNone(fiscal_year_details({"overall": {}}))
        self.assertIsNone(calculate_growth(reported_periods([(1405, 1, 100, 50)]), None)["cumulative_growth"])

    def test_chart_monthly_amounts_never_substitute_for_report_totals(self):
        result = calculate_growth(parse_periods(report([(1405, 8, 696291462000000, 298742142000000)])), {"month": 12, "day": 29})
        self.assertIsNone(result["cumulative_growth"])
        self.assertIsNone(result["monthly_growth"])

    def test_report_parser_reads_grand_total_once_and_converts_million_rials(self):
        payload = detailed_report([(1405, 8, 3934013896000000, 2097020559000000)])
        payload["items"][0]["productionItems"].append({"productionItemKey": 4002, "productKey": 260, "unitKey": 4, "valueOrigin": 1356463939})
        result = parse_report_cumulative_sales(payload)
        self.assertEqual(result[0]["value"], 3934013896000000)
        self.assertEqual(result[0]["metric"], "report_cumulative_sales")
        payload["items"][0]["productionItems"][0]["unitKey"] = 999
        with self.assertRaises(SourceError):
            parse_report_cumulative_sales(payload)


class AnnualSalesForecastTests(unittest.TestCase):
    def example(self):
        previous = [(1404, month, 100 * month, None) for month in range(1, 11)]
        previous.extend([(1404, 11, 1200, None), (1404, 12, 1250, None)])
        current = [(1405, month, 75 * month, None) for month in range(1, 9)]
        current.extend([(1405, 9, 700, None), (1405, 10, 1000, None)])
        return reported_periods(previous + current)

    def test_sequential_forecast_uses_prior_year_monthly_factors_and_includes_declines(self):
        result = calculate_growth(self.example(), {"month": 12, "day": 29})
        self.assertEqual([row["growth_factor"] for row in result["sales_forecast"]], [2, .25])
        self.assertEqual([row["sales_amount"] for row in result["sales_forecast"]], [600, 150])
        self.assertEqual(result["forecast_sales_total"], 750)
        self.assertEqual(result["annual_expected_sales"], 1750)
        self.assertEqual(result["warnings"], [])

    def test_new_actual_month_replaces_forecast_and_updates_next_month_anchor(self):
        periods = self.example() + reported_periods([(1405, 11, 1800, None)])
        result = calculate_growth(periods, {"month": 12, "day": 29})
        self.assertEqual(result["remaining_months"], 1)
        self.assertEqual(result["sales_forecast"][0]["sales_amount"], 200)
        self.assertEqual(result["annual_expected_sales"], 2000)

    def test_missing_last_month_prevents_partial_annual_total(self):
        periods = [row for row in self.example() if (row["year"], row["month"]) != (1404, 12)]
        result = calculate_growth(periods, {"month": 12, "day": 29})
        self.assertEqual(len(result["sales_forecast"]), 1)
        self.assertIsNone(result["annual_expected_sales"])
        self.assertIsNone(result["forecast_sales_total"])
        self.assertEqual(result["forecast_issue_period"], "1405/12")
        self.assertIn("missing_forecast_history", result["warnings"])

    def test_zero_prior_year_monthly_denominator_is_not_ignored(self):
        periods = self.example()
        next(row for row in periods if (row["year"], row["month"]) == (1404, 10))["value"] = 900
        result = calculate_growth(periods, {"month": 12, "day": 29})
        self.assertIsNone(result["annual_expected_sales"])
        self.assertIn("invalid_forecast_base", result["warnings"])

    def test_completed_fiscal_year_uses_actual_even_without_forecast_history(self):
        result = calculate_growth(reported_periods([(1405, 12, 1234, None)]), {"month": 12, "day": 29})
        self.assertEqual(result["annual_expected_sales"], 1234)
        self.assertEqual(result["remaining_months"], 0)
        self.assertEqual(result["forecast_sales_total"], 0)

    def test_first_fiscal_month_does_not_subtract_prior_year_final_total(self):
        periods = reported_periods([(1404, month, month * 100, None) for month in range(1, 13)]
                                   + [(1405, 1, 50, None)])
        result = calculate_growth(periods, {"month": 12, "day": 29})
        self.assertEqual(result["remaining_months"], 11)
        self.assertEqual(result["annual_expected_sales"], 600)

    def test_non_calendar_fiscal_year_forecasts_across_farvardin_until_shahrivar(self):
        previous = [(1404, month, (month - 6) * 50, None) for month in range(7, 13)]
        previous += [(1405, month, (month + 6) * 50, None) for month in range(1, 7)]
        current = [(1405, month, (month - 6) * 150, None) for month in range(7, 13)]
        result = calculate_growth(reported_periods(previous + current), {"month": 6, "day": 31})
        self.assertEqual(result["fiscal_year"], "1406/06/31")
        self.assertEqual(result["annual_expected_sales"], 1800)
        self.assertEqual([(row["year"], row["month"]) for row in result["sales_forecast"]], [(1406, month) for month in range(1, 7)])


class FiscalYearTransitionTests(unittest.TestCase):
    def history(self):
        periods = []
        values = [(1403, month, month * 100, month) for month in range(9, 13)]
        values += [(1404, month, month * 100, month) for month in range(1, 10)]
        values += [(1404, month, (month - 9) * 200, month - 9) for month in range(10, 13)]
        values += [(1405, month, (month + 3) * 200, month + 3) for month in range(1, 9)]
        for year, month, cumulative, fiscal_month in values:
            point = reported_periods([(year, month, cumulative, None)])[0]
            point["raw"] = {"fiscalMonth": fiscal_month}
            periods.append(point)
        return periods

    def test_historical_resets_use_each_report_calendar_and_equal_comparison_window(self):
        result = calculate_growth(self.history(), {"month": 9, "day": 30})
        self.assertEqual(result["fiscal_start"], "1404/10")
        self.assertEqual(result["expected_months"], 11)
        self.assertEqual(result["fiscal_ytd_sales"], 2200)
        self.assertEqual(result["previous_fiscal_ytd_sales"], 1100)
        self.assertEqual(result["cumulative_growth"], 100)
        self.assertEqual(result["annual_expected_sales"], 2400)
        self.assertEqual(result["warnings"], [])

    def test_incomplete_changed_year_window_does_not_use_shorter_old_cumulative_period(self):
        periods = [point for point in self.history() if (point["year"], point["month"]) != (1404, 1)]
        result = calculate_growth(periods, {"month": 9, "day": 30})
        self.assertIsNone(result["previous_fiscal_ytd_sales"])
        self.assertIsNone(result["cumulative_growth"])
        self.assertIn("incomplete_fiscal_comparison", result["warnings"])


class ExpectedEarningsTests(unittest.TestCase):
    def test_percentage_conversion_and_same_currency_valuation(self):
        result = calculate_expected_earnings(1000e13, 25.5, 2000e13)
        self.assertEqual(result["expected_net_profit"], 255e13)
        self.assertAlmostEqual(result["expected_pe"], 2000 / 255)
        self.assertEqual(result["warnings"], [])

    def test_pe_uses_unrounded_profit(self):
        result = calculate_expected_earnings(1234.56, 12.345, 9000)
        self.assertAlmostEqual(result["expected_net_profit"], 152.406432)
        self.assertAlmostEqual(result["expected_pe"], 59.05262581043824)

    def test_zero_margin_is_zero_profit_with_undefined_pe(self):
        result = calculate_expected_earnings(1000, 0, 2000)
        self.assertEqual(result["expected_net_profit"], 0)
        self.assertIsNone(result["expected_pe"])
        self.assertIn("zero_expected_profit", result["warnings"])

    def test_negative_margin_retains_loss_and_negative_ratio(self):
        result = calculate_expected_earnings(1000, -10, 2000)
        self.assertEqual(result["expected_net_profit"], -100)
        self.assertEqual(result["expected_pe"], -20)
        self.assertEqual(result["warnings"], [])

    def test_missing_inputs_are_not_replaced_by_zero(self):
        for annual, margin in ((None, 20), (100, None)):
            result = calculate_expected_earnings(annual, margin, 1000)
            self.assertIsNone(result["expected_net_profit"])
            self.assertIsNone(result["expected_pe"])
        result = calculate_expected_earnings(1000, 10, None)
        self.assertEqual(result["expected_net_profit"], 100)
        self.assertIsNone(result["expected_pe"])

    def test_nonfinite_calculation_is_reported(self):
        result = calculate_expected_earnings(1e308, 1e308, 2000)
        self.assertIsNone(result["expected_net_profit"])
        self.assertIn("invalid_expected_profit", result["warnings"])


class FakeClient:
    def __init__(self):
        self.fail = False
        self.calls = []
        self.market_value = 123000000000000
        self.fail_filings = False
        self.extra_filings = []
        self.income = {"items": []}
        for year in (1404, 1405):
            for month in (3, 6, 9, 12) if year == 1404 else (3, 6):
                self.income["items"].append({
                    "statementType": "InterimIncomeStatement", "scenario": "Actual", "fiscalMonth": month,
                    "periodEndingDate": int(jdatetime.date(year, month, 28).togregorian().strftime("%Y%m%d")),
                    "statementKey": year * 12 + month, "publishDate": "2026-10-22 14:37:13",
                    "statementItems": [{"statementItemKey": 44, "valueOrigin": month / 3 * 1000},
                                       {"statementItemKey": 66, "valueOrigin": month / 3 * 200}],
                })
        self.announcements = {"Page": 1, "Letters": [{
            "TracingNo": 42, "Symbol": "فولاد",
            "Title": "گزارش فعالیت ماهانه دوره ۱ ماهه منتهی به ۱۴۰۵/۰۲/۳۱",
            "PublishDateTime": "۱۴۰۵/۰۳/۰۶ ۱۶:۰۰:۰۰",
        }]}
        self.revenue = report([(1405, 1, 100, 50), (1405, 2, 200, 100)])
        self.revenue["مقدار فروش"] = [{"yearNum": 1405, "monthNum": 2, "currentValue": 12, "prevValue": 10}]
        self.revenue["مقدار تولید"] = [{"yearNum": 1405, "monthNum": 2, "currentValue": 20, "prevValue": 15}]

    def get(self, endpoint, params=None):
        self.calls.append((endpoint, params))
        if self.fail:
            raise SourceError("source unavailable")
        if endpoint == "/stockFilings":
            if self.fail_filings:
                raise SourceError("filings unavailable")
            return [{"no": row["TracingNo"], "tickerfa": row["Symbol"], "title": row["Title"],
                     "date": row["PublishDateTime"].split()[0], "publish_time": row["PublishDateTime"].split()[1]}
                    for row in self.announcements["Letters"]] + copy.deepcopy(self.extra_filings)
        if endpoint == "/productions/report":
            return detailed_report([(row["yearNum"], row["monthNum"], row["currentValue"], row["prevValue"])
                                    for row in self.revenue.get("مبلغ فروش", [])], fill_previous_year=True)
        return copy.deepcopy({
            "/codal/monthly-announcements": self.announcements,
            "/stockInfo": {"namePouyaFa": "فولاد مبارکه اصفهان", "marketCap": self.market_value,
                           "exchange": {"isin": "IRTSENO"}},
            "/stockMonthlyRevenue": self.revenue,
            "/statements/income": self.income,
            "/stockDetails": {"overall": {"fiscalYearShamsi": "1405/12/29"}},
        }[endpoint])


class MonthlyDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.database = Path(self.directory.name) / "monthly_reports.db"
        self.client = FakeClient()
        self.service = MonthlyReportsService(self.database, client=self.client, instruments=MONTHLY_REPORT_INSTRUMENTS[:1])

    def tearDown(self):
        self.directory.cleanup()

    def test_isolated_folad_scope_is_persistent_and_stores_all_source_metrics(self):
        self.service.refresh()
        payload = MonthlyReportsService(self.database, client=self.client, instruments=MONTHLY_REPORT_INSTRUMENTS[:1]).payload()
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["stocks"][0]["symbol"], "فولاد")
        self.assertEqual(payload["stocks"][0]["cumulative_growth"], 100)
        self.assertTrue(payload["last_updated"])
        self.assertEqual(len(self.client.calls), 6)
        self.assertTrue(all(params.get("isin") == "IRO1FOLD0001" or params.get("tickers_identity") == "IRO1FOLD0001"
                            for endpoint, params in self.client.calls if not endpoint.startswith("/codal/")))
        self.assertEqual(payload["stocks"][0]["report_month_label"], "اردیبهشت 1405")
        self.assertEqual(payload["stocks"][0]["report_date"], "1405/02/31")
        self.assertTrue(payload["stocks"][0]["updated_at"])
        self.assertTrue(payload["stocks"][0]["report_published_at"].endswith("+03:30"))
        self.assertEqual(payload["issues"], [])
        self.assertEqual(payload["stocks"][0]["expected_net_margin"], 20)
        with self.service.connect() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM raw_responses").fetchone()[0], 6)
            self.assertEqual(connection.execute("SELECT count(*) FROM monthly_values").fetchone()[0], 18)
            self.assertEqual(connection.execute("SELECT count(*) FROM quarterly_income").fetchone()[0], 6)
        calls = len(self.client.calls)
        self.service.payload()
        self.assertEqual(calls, len(self.client.calls))

    def test_new_and_revised_reports_upsert_without_losing_older_months(self):
        self.service.refresh()
        self.client.revenue = report([(1405, 2, 300, 150), (1405, 3, 400, 200)])
        self.service.refresh()
        row = self.service.payload()["stocks"][0]
        self.assertEqual(row["report_month"], 3)
        self.assertEqual(row["monthly_growth"], -50)
        self.assertEqual(row["fiscal_ytd_sales"], 400)
        self.assertEqual(row["previous_fiscal_ytd_sales"], 200)
        self.assertEqual(row["sales_amount"], 100)
        with self.service.connect() as connection:
            count = connection.execute("SELECT count(*) FROM raw_responses").fetchone()[0]
            self.assertEqual(count, 8)
        self.service.refresh()
        with self.service.connect() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM raw_responses").fetchone()[0], count)

    def test_failed_or_empty_refresh_keeps_last_good_report_and_timestamp(self):
        self.service.refresh()
        saved = self.service.payload()
        for fail in (True, False):
            self.client.fail = fail
            self.client.revenue = {}
            self.service.refresh()
            payload = self.service.payload()
            self.assertEqual(payload["last_updated"], saved["last_updated"])
            self.assertEqual(payload["stocks"][0]["sales_amount"], saved["stocks"][0]["sales_amount"])
            self.assertEqual(payload["stocks"][0]["market_value"], saved["stocks"][0]["market_value"])
            self.assertEqual(payload["stocks"][0]["status"], "stale")
            self.assertTrue(payload["refresh"]["error"])
            self.assertEqual(payload["stocks"][0]["updated_at"], saved["stocks"][0]["updated_at"])
            self.assertTrue(payload["issues"][0]["reasons"])

    def test_refresh_guard_does_not_spawn_duplicate_workers(self):
        with patch("monthly_reports.threading.Thread") as thread:
            self.assertTrue(self.service.start_refresh())
            self.assertFalse(self.service.start_refresh())
            thread.assert_called_once()

    def test_http_route_reads_cache_and_refresh_is_explicit(self):
        import app as stock_app
        self.service.refresh()
        with patch.object(stock_app, "monthly_reports_service", self.service), patch.object(self.service, "start_refresh") as start:
            response = stock_app.app.test_client().get("/monthly-reports")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.get_json()["count"], 1)
            start.assert_not_called()
            stock_app.app.test_client().get("/monthly-reports?refresh=1")
            start.assert_called_once()

    def test_selected_symbols_and_days_are_passed_to_worker(self):
        import app as stock_app
        self.service.refresh()
        with patch.object(stock_app, "monthly_reports_service", self.service), patch("monthly_reports.threading.Thread") as thread:
            response = stock_app.app.test_client().post("/monthly-reports/refresh", json={"days": 7, "symbols": ["فولاد"]})
            self.assertEqual(response.status_code, 202)
            self.assertEqual(thread.call_args.kwargs["kwargs"], {"days": 7, "symbols": ["فولاد"]})

    def test_invalid_selection_never_falls_back_to_all_symbols(self):
        import app as stock_app
        with patch.object(stock_app, "monthly_reports_service", self.service), patch("monthly_reports.threading.Thread") as thread:
            for body in ({"days": -1}, {"days": 1.5}, {"days": True}, {"days": "7"},
                         {"symbols": "فولاد"}, {"symbols": [None]}, {"symbols": ["فملی"]}):
                with self.subTest(body=body):
                    response = stock_app.app.test_client().post("/monthly-reports/refresh", json=body)
                    self.assertEqual(response.status_code, 400)
            thread.assert_not_called()

    def test_lookback_uses_publication_date_not_period_or_fetch_time(self):
        self.service.refresh()
        saved = self.service.payload()
        self.client.calls.clear()
        self.service.refresh(days=7, symbols=["فولاد"])
        payload = self.service.payload()
        self.assertEqual([path for path, _ in self.client.calls], ["/stockFilings"])
        self.assertEqual(payload["refresh"]["skipped"], 1)
        self.assertEqual(payload["last_updated"], saved["last_updated"])
        self.assertEqual(payload["stocks"][0]["updated_at"], saved["stocks"][0]["updated_at"])

    def test_income_only_announcement_triggers_lookback_refresh_without_relabeling_monthly_report(self):
        self.service.refresh()
        saved = self.service.payload()["stocks"][0]["report_published_at"]
        at = datetime(2026, 12, 19, 13, tzinfo=IRAN_TIMEZONE)
        publication = jdatetime.datetime.fromgregorian(datetime=(at - timedelta(days=2)).replace(tzinfo=None))
        self.client.extra_filings = [{"tickerfa": "فولاد", "title": "اطلاعات و صورت‌های مالی میاندوره‌ای دوره ۶ ماهه",
                                      "date": publication.strftime("%Y/%m/%d"), "publish_time": publication.strftime("%H:%M:%S")}]
        self.client.calls.clear()
        with patch("monthly_reports.datetime", wraps=datetime) as clock:
            clock.now.return_value = at
            self.service.refresh(days=7)
        payload = self.service.payload()
        self.assertEqual(payload["refresh"]["updated"], 1)
        self.assertTrue(any(endpoint == "/statements/income" for endpoint, _ in self.client.calls))
        self.assertEqual(payload["stocks"][0]["report_published_at"], saved)

    def test_income_revisions_upsert_and_recompute_weighted_margin(self):
        self.service.refresh()
        self.client.income["items"][-1]["statementItems"][1]["valueOrigin"] = 600
        self.service.refresh()
        row = self.service.payload()["stocks"][0]
        self.assertEqual(row["net_margin_latest"], 40)
        self.assertEqual(row["expected_net_margin"], 31.5)
        with self.service.connect() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM quarterly_income").fetchone()[0], 6)
            self.assertEqual(connection.execute("SELECT net_profit_ytd FROM quarterly_income WHERE year=1405 AND month=6").fetchone()[0], 600)

    def test_pe_matches_new_market_cap_and_preserves_cached_cap_when_source_has_zero(self):
        self.service.refresh()
        before = self.service.payload()["stocks"][0]
        self.assertAlmostEqual(before["expected_net_profit"], before["annual_expected_sales"] * .2)
        self.client.market_value *= 2
        self.service.refresh()
        after = self.service.payload()["stocks"][0]
        self.assertEqual(after["market_value"], before["market_value"] * 2)
        self.assertAlmostEqual(after["expected_pe"], before["expected_pe"] * 2)
        self.client.market_value = 0
        self.service.refresh()
        cached = self.service.payload()["stocks"][0]
        self.assertEqual(cached["market_value"], after["market_value"])
        self.assertEqual(cached["expected_pe"], after["expected_pe"])

    def test_partial_income_response_preserves_previous_complete_statement(self):
        self.service.refresh()
        self.client.income["items"][-1]["statementItems"].pop()
        self.service.refresh()
        payload = self.service.payload()
        self.assertEqual(payload["stocks"][0]["expected_net_margin"], 20)
        self.assertEqual(payload["stocks"][0]["status"], "stale")
        self.assertTrue(any("قبلی حفظ شد" in reason for reason in payload["issues"][0]["reasons"]))

    def test_recent_revision_of_old_period_is_refreshed_and_paginated(self):
        at = datetime(2026, 12, 19, 13, 0, tzinfo=IRAN_TIMEZONE)
        published = jdatetime.datetime.fromgregorian(datetime=(at - timedelta(days=2)).replace(tzinfo=None)).strftime("%Y/%m/%d %H:%M:%S")
        revision = {**self.client.announcements["Letters"][0], "TracingNo": 43,
                    "Title": "گزارش فعالیت ماهانه دوره ۱ ماهه منتهی به ۱۴۰۵/۰۲/۳۱ (اصلاحیه)",
                    "PublishDateTime": published}
        self.client.announcements = {"Page": 2, "Letters": [revision]}
        self.client.fail_filings = True
        with patch("monthly_reports.datetime", wraps=datetime) as clock:
            clock.now.return_value = at
            self.service.refresh(days=7)
        payload = self.service.payload()
        self.assertEqual(payload["refresh"]["updated"], 1)
        self.assertEqual(payload["refresh"]["errors"], 0)
        self.assertEqual(len(self.client.calls), 10)
        self.assertEqual(payload["stocks"][0]["report_published_at"], (at - timedelta(days=2)).isoformat())
        self.assertEqual(self.client.calls[2][1]["PageNumber"], 2)
        self.assertIn("FromDate", self.client.calls[1][1])

    def test_issues_list_names_missing_cells_and_reasons_but_accepts_zero_growth(self):
        self.client.revenue = report([(1405, 1, 100, 100), (1405, 2, 200, 200)])
        self.service.refresh()
        self.assertEqual(self.service.payload()["issues"], [])
        self.client.revenue = report([(1405, 4, 100, None)])
        self.service.refresh()
        issue = self.service.payload()["issues"][0]
        self.assertEqual(issue["symbol"], "فولاد")
        self.assertIn("رشد ماهیانه مبلغ فروش", issue["missing_fields"])
        self.assertIn("مبلغ فروش سالیانه انتظاری", issue["missing_fields"])
        self.assertTrue(any("دوره مشابه" in text for text in issue["reasons"]))

    def test_latest_revision_wins_for_same_month_and_other_symbols_are_ignored(self):
        self.client.announcements["Letters"].extend([
            {**self.client.announcements["Letters"][0], "TracingNo": 43, "PublishDateTime": "۱۴۰۵/۰۳/۰۷ ۱۰:۰۰:۰۰"},
            {**self.client.announcements["Letters"][0], "TracingNo": 44, "Symbol": "فملی"},
        ])
        self.service.refresh()
        self.assertTrue(self.service.payload()["stocks"][0]["report_published_at"].startswith("2026-05-28"))
        self.assertEqual(len(parse_announcements(self.client.announcements, "فولاد")), 2)

    def test_new_announcement_without_sales_is_reported_as_source_lag(self):
        self.client.announcements["Letters"][0]["Title"] = "گزارش فعالیت ماهانه دوره ۱ ماهه منتهی به ۱۴۰۵/۰۳/۳۱"
        self.service.refresh()
        payload = self.service.payload()
        self.assertEqual(payload["stocks"][0]["report_month"], 2)
        self.assertEqual(payload["refresh"]["updated"], 0)
        self.assertTrue(any("گزارش جدیدتر" in reason for reason in payload["issues"][0]["reasons"]))

    def test_capped_filings_require_complete_lookback_coverage(self):
        at = datetime(2026, 12, 19, 13, 0, tzinfo=IRAN_TIMEZONE)
        original_get = self.client.get
        published = jdatetime.datetime.fromgregorian(datetime=(at - timedelta(days=1)).replace(tzinfo=None)).strftime("%Y/%m/%d %H:%M:%S")
        self.client.announcements["Letters"][0]["PublishDateTime"] = published

        def capped_get(endpoint, params=None):
            result = original_get(endpoint, params)
            return result * 50 if endpoint == "/stockFilings" else result

        self.client.get = capped_get
        with patch("monthly_reports.datetime", wraps=datetime) as clock:
            clock.now.return_value = at
            self.service.refresh(days=7)
        self.assertEqual(self.service.payload()["refresh"]["updated"], 1)
        self.assertTrue(any(path == "/codal/monthly-announcements" for path, _ in self.client.calls))

    def test_latest_reporting_month_is_previous_persian_month_including_year_boundary(self):
        for at, current, expected in (
            (datetime(2026, 12, 22, 8, tzinfo=IRAN_TIMEZONE), "1405/10", "1405/09"),
            (datetime(2027, 3, 21, 8, tzinfo=IRAN_TIMEZONE), "1406/01", "1405/12"),
        ):
            with self.subTest(at=at), patch("monthly_reports.datetime", wraps=datetime) as clock:
                clock.now.return_value = at
                payload = self.service.payload()
                self.assertEqual(payload["current_report_period"], current)
                self.assertEqual(payload["expected_report_period"], expected)

    def test_calculation_migration_recomputes_cached_summary_without_changing_raw_data_or_update_time(self):
        self.service.refresh()
        before = self.service.payload()
        with self.service.connect() as connection:
            raw_before = [tuple(row) for row in connection.execute("SELECT * FROM monthly_values ORDER BY metric,year,month")]
            old_summary = {**before["stocks"][0], "cumulative_growth": 9999, "monthly_growth": 8888}
            connection.execute("UPDATE instruments SET summary_json=?", (json.dumps(old_summary),))
            connection.execute("DELETE FROM metadata WHERE key='calculation_version'")
        self.client.calls.clear()
        migrated = MonthlyReportsService(self.database, client=self.client, instruments=MONTHLY_REPORT_INSTRUMENTS[:1])
        after = migrated.payload()
        self.assertEqual(after["stocks"][0]["cumulative_growth"], 100)
        self.assertEqual(after["stocks"][0]["monthly_growth"], 0)
        self.assertEqual(after["stocks"][0]["updated_at"], before["stocks"][0]["updated_at"])
        self.assertEqual(self.client.calls, [])
        with migrated.connect() as connection:
            self.assertEqual([tuple(row) for row in connection.execute("SELECT * FROM monthly_values ORDER BY metric,year,month")], raw_before)


class MultiSymbolClient:
    def __init__(self):
        self.clients = {row["isin"]: FakeClient() for row in MONTHLY_REPORT_INSTRUMENTS}
        self.calls = []
        self.clients["IRO1CHML0001"].market_value = 456000000000000
        for item in self.clients["IRO1CHML0001"].income["items"]:
            item["statementItems"][1]["valueOrigin"] *= 2

    def get(self, endpoint, params=None):
        self.calls.append((endpoint, params))
        isin = params.get("isin") or params.get("tickers_identity")
        if not isin:
            isin = next(row["isin"] for row in MONTHLY_REPORT_INSTRUMENTS if row["symbol"] == params["Symbol"])
        instrument = next(row for row in MONTHLY_REPORT_INSTRUMENTS if row["isin"] == isin)
        data = self.clients[isin].get(endpoint, params)
        if endpoint == "/stockInfo":
            data["namePouyaFa"] = instrument["company"]
        elif endpoint == "/stockFilings":
            for item in data:
                item["tickerfa"] = instrument["symbol"]
        elif endpoint == "/codal/monthly-announcements":
            for item in data["Letters"]:
                item["Symbol"] = instrument["symbol"]
        return data


class MultiSymbolReportTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.client = MultiSymbolClient()
        self.service = MonthlyReportsService(Path(self.directory.name) / "reports.db", client=self.client)

    def tearDown(self):
        self.directory.cleanup()

    def test_default_scope_includes_both_and_values_stay_symbol_specific(self):
        self.assertEqual(self.service.payload()["count"], 2)
        self.service.refresh()
        payload = self.service.payload()
        rows = {row["symbol"]: row for row in payload["stocks"]}
        self.assertEqual(rows["فولاد"]["expected_net_margin"], 20)
        self.assertEqual(rows["کچاد"]["expected_net_margin"], 40)
        self.assertEqual(rows["کچاد"]["isin"], "IRO1CHML0001")
        self.assertEqual(rows["کچاد"]["market_value"], 456000000000000)
        self.assertEqual(rows["کچاد"]["expected_net_profit"], rows["فولاد"]["expected_net_profit"] * 2)
        self.assertEqual(payload["refresh"]["updated"], 2)
        self.assertEqual(payload["issues"], [])

    def test_selected_kachad_only_refresh_preserves_folad_values_and_update_time(self):
        self.service.refresh()
        before = next(row for row in self.service.payload()["stocks"] if row["symbol"] == "فولاد")
        self.client.calls.clear()
        self.service.refresh(symbols=["کچاد"])
        after = next(row for row in self.service.payload()["stocks"] if row["symbol"] == "فولاد")
        self.assertEqual(before, after)
        self.assertEqual(len(self.client.calls), 6)
        self.assertTrue(all(params.get("isin") == "IRO1CHML0001" or params.get("tickers_identity") == "IRO1CHML0001"
                            for _, params in self.client.calls))

    def test_one_symbol_failure_does_not_clear_other_symbol_or_cached_values(self):
        self.service.refresh()
        before = next(row for row in self.service.payload()["stocks"] if row["symbol"] == "کچاد")
        self.client.clients["IRO1CHML0001"].fail = True
        self.service.refresh()
        payload = self.service.payload()
        after = next(row for row in payload["stocks"] if row["symbol"] == "کچاد")
        self.assertEqual(after["expected_net_profit"], before["expected_net_profit"])
        self.assertEqual(after["status"], "stale")
        self.assertEqual(payload["refresh"]["updated"], 1)
        self.assertEqual(payload["refresh"]["errors"], 1)


class PublicClientTests(unittest.TestCase):
    def test_request_has_no_credentials_or_session_cookie(self):
        response = Mock(status_code=200)
        response.json.return_value = {}
        session = Mock()
        session.get.return_value = response
        with patch("monthly_reports.requests.Session", return_value=session):
            BourseViewMonthlyClient().get("/stockMonthlyRevenue", {"isin": "IRO1FOLD0001"})
        kwargs = session.get.call_args.kwargs
        self.assertNotIn("auth", kwargs)
        self.assertNotIn("cookies", kwargs)
        self.assertNotIn("Authorization", kwargs["headers"])
        self.assertNotIn("Cookie", kwargs["headers"])
        self.assertIn("accept-info", kwargs["headers"])


if __name__ == "__main__":
    unittest.main()
