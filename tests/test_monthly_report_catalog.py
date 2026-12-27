import unittest
from unittest.mock import patch

import app as stock_app


class MonthlyReportCatalogTests(unittest.TestCase):
    def test_catalog_uses_verified_equity_identifiers_and_skips_other_instruments(self):
        rows = [
            {"symbol": "فولاد", "company": "شرکت فولاد", "industry": "فلزات اساسی", "instrument_id": "IRO1FOLD0001", "price": 100, "share_count": 1000},
            {"symbol": "عرضه", "company": "شرکت جدید", "industry": "محصولات شیمیایی", "instrument_id": "IRO3TEST0001", "market_value": 2000},
            {"symbol": "فولادح", "instrument_id": "IRR1FOLD0001"},
            {"symbol": "اهرم", "company": "صندوق اهرمی", "instrument_id": "IRT1AHRM0001", "category": "5A"},
            {"symbol": "فولاد2", "instrument_id": "IRO1FOLD0002"},
            {"symbol": "ضفلا1200", "instrument_id": "IRO9FOLD0001"},
            {"symbol": "بدون شناسه", "instrument_id": "12345678901234567"},
        ]
        with patch.object(stock_app, "read_all_stock_database", return_value=(rows, {})), patch.object(
            stock_app, "fetch_all_stock_market_watch"
        ) as online:
            catalog = stock_app.monthly_report_catalog()
        online.assert_not_called()
        self.assertEqual([row["symbol"] for row in catalog], ["فولاد", "عرضه"])
        self.assertEqual(catalog[0]["market_value"], 100000)
        self.assertEqual(catalog[1]["isin"], "IRO3TEST0001")
        self.assertEqual(catalog[0]["industry"], "فلزات اساسی")
        with patch.object(stock_app, "fetch_all_stock_market_watch", return_value=rows) as online:
            self.assertEqual(stock_app.monthly_report_catalog(refresh=True), catalog)
            online.assert_called_once()

    def test_empty_online_catalog_is_not_treated_as_a_success(self):
        with patch.object(stock_app, "fetch_all_stock_market_watch", return_value=[]), self.assertRaises(ValueError):
            stock_app.monthly_report_catalog(refresh=True)

    def test_new_ipo_industry_is_resolved_once_from_official_instrument_info(self):
        row = {"symbol": "عرضه", "company": "بانک جدید", "instrument_id": "IRO1TEST0001", "ins_code": "12345678901234567"}
        with patch.object(stock_app, "fetch_all_stock_market_watch", return_value=[row]), patch.object(
            stock_app, "read_all_stock_database", return_value=([], {})
        ), patch.object(stock_app, "fetch_tsetmc_json", return_value={"instrumentInfo": {"sector": {"lSecVal": "بانکها و موسسات اعتباری"}}}) as official:
            records = stock_app.monthly_report_catalog(refresh=True)
        official.assert_called_once()
        self.assertEqual(records[0]["industry"], "بانکها و موسسات اعتباری")

    def test_cached_load_never_fetches_unknown_industry_online(self):
        row = {"symbol": "عرضه", "company": "جدید", "instrument_id": "IRO1TEST0001"}
        with patch.object(stock_app, "read_all_stock_database", return_value=([row], {})), patch.object(
            stock_app, "fetch_tsetmc_json"
        ) as official:
            records = stock_app.monthly_report_catalog(refresh=False)
        official.assert_not_called()
        self.assertIsNone(records[0]["industry"])


if __name__ == "__main__":
    unittest.main()
