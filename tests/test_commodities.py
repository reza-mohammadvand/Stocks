import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app as stock_app


class CommodityTests(unittest.TestCase):
    def test_cold_and_galvanized_ratios_compare_to_hot_sheet_with_daily_changes(self):
        def quote(price, day):
            return {"price": price, "market_time": day, "unit": "تومان/کیلوگرم"}

        saved = {
            "commodity-07": quote(150, "2026-11-28"),
            "commodity-08": quote(180, "2026-11-28"),
            "commodity-09": quote(210, "2026-11-28"),
            "commodity-12": quote(100, "2026-11-28"),
        }
        history = {
            "commodity-07": {"2026-11-25": quote(100, "2026-11-25")},
            "commodity-08": {"2026-11-25": quote(150, "2026-11-25")},
            "commodity-09": {"2026-11-25": quote(200, "2026-11-25")},
        }
        rows = {row["key"]: row for row in stock_app.build_commodity_payload(saved, history=history)["commodities"]}
        for key, expected_ratio, expected_change in (("commodity-08", 120, -20), ("commodity-09", 140, -30)):
            self.assertEqual(rows[key]["comparison_name"], "ورق گرم بورس کالا")
            self.assertEqual(rows[key]["comparison_key"], "commodity-07")
            self.assertEqual(rows[key]["relative_price_percent"], expected_ratio)
            self.assertAlmostEqual(rows[key]["ratio_change"]["percent"], expected_change)
            self.assertEqual(rows[key]["ratio_change"]["days"], 3)
        self.assertEqual(rows["commodity-07"]["relative_price_percent"], 150)

    def test_daily_comparison_keeps_previous_day_close_during_intraday_updates(self):
        with tempfile.TemporaryDirectory() as directory, patch.multiple(
            stock_app, STOCK_DATABASE_FILE=str(Path(directory) / "stocks.db"),
            stock_database_ready=False,
        ):
            def save(price, day, benchmark_price):
                stock_app.save_commodity_latest_quotes([
                    {"key": "commodity-07", "price": price, "market_time": day, "unit": "تومان/کیلوگرم"},
                    {"key": "commodity-12", "price": benchmark_price, "market_time": day, "unit": "تومان/کیلوگرم"},
                ])

            def read():
                result = stock_app.build_commodity_payload(
                    stock_app.read_commodity_latest_quotes(), history=stock_app.read_commodity_daily_quotes()
                )
                return next(row for row in result["commodities"] if row["key"] == "commodity-07")

            save(3, "2026-11-25", 100)
            save(4, "2026-11-25", 100)
            self.assertIsNone(read()["price_change"])
            save(6, "2026-11-28", 150)
            save(7, "2026-11-28", 200)
            row = read()
            self.assertEqual(row["price_change"]["previous_value"], 4)
            self.assertEqual(row["price_change"]["value"], 3)
            self.assertEqual(row["price_change"]["percent"], 75)
            self.assertEqual(row["price_change"]["days"], 3)
            self.assertEqual(row["ratio_change"]["previous_value"], 4)
            self.assertAlmostEqual(row["relative_price_percent"], 3.5)
            self.assertAlmostEqual(row["ratio_change"]["value"], -0.5)
            self.assertAlmostEqual(row["ratio_change"]["percent"], -12.5)
            self.assertEqual(row["ratio_change"]["from_date"], "2026-11-25")
            history = stock_app.read_commodity_daily_quotes()
            self.assertEqual(len(history["commodity-07"]), 2)

    def test_daily_comparison_migrates_existing_latest_and_handles_benchmark_only_update(self):
        with tempfile.TemporaryDirectory() as directory, patch.multiple(
            stock_app, STOCK_DATABASE_FILE=str(Path(directory) / "stocks.db"),
            stock_database_ready=False,
        ):
            import json
            stock_app.initialize_stock_database()
            with stock_app.stock_database_connection() as connection:
                for key, price in (("commodity-07", 5), ("commodity-12", 100)):
                    quote = {"key": key, "price": price, "market_time": "2026-11-25", "unit": "تومان/کیلوگرم"}
                    connection.execute("INSERT INTO commodity_latest_quotes VALUES (?, ?, ?)",
                                       (key, "2026-11-25T18:00:00+03:30", json.dumps(quote)))
            stock_app.save_commodity_latest_quotes([
                {"key": "commodity-12", "price": 200, "market_time": "2026-11-28", "unit": "تومان/کیلوگرم"},
            ])
            rows = stock_app.build_commodity_payload(
                stock_app.read_commodity_latest_quotes(), history=stock_app.read_commodity_daily_quotes()
            )["commodities"]
            row = next(row for row in rows if row["key"] == "commodity-07")
            self.assertIsNone(row["price_change"])
            self.assertEqual(row["relative_price_percent"], 2.5)
            self.assertEqual(row["ratio_change"]["percent"], -50)
            self.assertEqual(row["ratio_change"]["days"], 3)

    def test_lme_official_uses_cash_ask_and_publication_date(self):
        html = '''<p>Data valid for <span>27 Nov 2026</span></p>
            <table><tr><th></th><th colspan="2">Cash</th><th>3 month</th></tr>
            <tr><th></th><th>Bid</th><th>Ask</th><th>Bid</th></tr>
            <tr><td>Copper</td><td>12311</td><td>12311.50</td><td>12329</td></tr>
            <tr><td>Zinc</td><td>3675</td><td>3677</td><td>3563</td></tr></table>'''
        quotes = stock_app.parse_lme_official_quotes(html)
        self.assertEqual(quotes["روی LME"]["price"], 3677)
        copper = quotes["کاتد مس بورس فلزات لندن LME"]
        self.assertEqual(copper["price"], 12311.5)
        self.assertEqual(copper["market_time"], "2026-11-27")
        self.assertEqual(copper["source_url"], stock_app.LME_OFFICIAL_PRICES_URL)
        with self.assertRaises(ValueError):
            stock_app.parse_lme_official_quotes('<table><tr><td>12311</td></tr></table>')

    def test_steel_ratios_use_billet_price_and_require_matching_units(self):
        quotes = {
            "commodity-12": {"price": 100, "unit": "تومان/کیلوگرم"},
            "commodity-07": {"price": 150, "unit": "تومان/کیلوگرم"},
            "commodity-16": {"price": 10, "unit": "تومان/کیلوگرم"},
            "commodity-08": {"price": 200, "unit": "ریال/کیلوگرم"},
        }
        rows = {
            row["key"]: row for row in stock_app.build_commodity_payload(quotes)["commodities"]
        }
        compared = [row for row in rows.values() if row["comparison_key"]]
        self.assertEqual(len(compared), 10)
        self.assertEqual(rows["commodity-07"]["relative_price_percent"], 150)
        self.assertEqual(rows["commodity-16"]["relative_price_percent"], 10)
        self.assertEqual(rows["commodity-12"]["relative_price_percent"], 100)
        self.assertIsNone(rows["commodity-08"]["relative_price_percent"])
        self.assertIsNone(rows["commodity-09"]["relative_price_percent"])
        for invalid_price in (None, 0, -10):
            quotes["commodity-12"]["price"] = invalid_price
            result = stock_app.build_commodity_payload(quotes)["commodities"]
            self.assertTrue(all(row["relative_price_percent"] is None for row in result))

    def test_ime_uses_only_latest_matching_trades_and_weights_by_quantity(self):
        catalog_item = {"name": "سیمان بورس کالا (تیپ 2 فله)"}
        trade = {
            "GoodsName": "سیمان پرتلند نوع ۲ رده 42/5-فله",
            "date": "1405/09/03",
            "Currency": "ریال",
            "Unit": "تن",
            "Price": 10000,
            "Quantity": 10,
        }
        rows = [
            trade,
            {**trade, "Price": 20000, "Quantity": 30},
            {**trade, "Price": 1, "date": "1405/09/02"},
            {**trade, "Price": 1, "Quantity": 0},
            {**trade, "Price": 1, "Currency": "دلار"},
            {**trade, "Price": 1, "GoodsName": "سیمان پرتلند نوع 5 رده 42/5-فله"},
        ]
        quote = stock_app.build_ime_commodity_quote(catalog_item, rows)
        self.assertEqual(quote["price"], 1750)
        self.assertEqual(quote["market_time"], "2026-11-24")
        self.assertEqual(quote["unit"], "تومان/کیلوگرم")

    def test_automatic_refresh_waits_an_hour_and_manual_refresh_bypasses_it(self):
        with patch.multiple(
            stock_app,
            commodity_cache={"data": None, "fetched_at": 0},
        ), patch.object(
            stock_app, "read_commodity_latest_quotes", return_value={}
        ), patch.object(
            stock_app, "fetch_commodity_price_feeds", return_value={}
        ) as feeds, patch.object(stock_app.time, "monotonic") as time_now:
            client = stock_app.app.test_client()
            time_now.return_value = 100
            first = client.get("/commodities?refresh=auto").get_json()
            self.assertEqual(first["next_refresh_in_seconds"], 3600)

            time_now.return_value = 3699
            cached = client.get("/commodities?refresh=auto").get_json()
            self.assertEqual(cached["next_refresh_in_seconds"], 1)
            self.assertEqual(feeds.call_count, 1)

            time_now.return_value = 3700
            client.get("/commodities?refresh=auto")
            self.assertEqual(feeds.call_count, 2)

            time_now.return_value = 3701
            manual = client.get("/commodities?refresh=1").get_json()
            self.assertEqual(manual["next_refresh_in_seconds"], 3600)
            self.assertEqual(feeds.call_count, 3)

    def test_copper_certificate_uses_last_trade_and_not_daily_average(self):
        config = {
            **stock_app.RAHAVARD_COPPER_CERTIFICATE,
            "require_last_trade_price": True,
        }
        latest = {
            "real_close_price": 30799970,
            "close_price": 30857474,
            "end_date_time": "2026-11-24T17:59:48+03:30",
        }
        quote = stock_app.parse_rahavard_quote({"last_trade": latest}, config)
        self.assertEqual(quote["price"], 3079997)
        self.assertEqual(stock_app.commodity_market_date(quote["market_time"]), "2026-11-24")
        with self.assertRaises(ValueError):
            stock_app.parse_rahavard_quote(
                {"last_trade": {**latest, "real_close_price": None}},
                config,
            )

    def test_commodity_fallback_can_win_when_trade_date_is_newer(self):
        name = stock_app.RAHAVARD_COPPER_CERTIFICATE["name"]
        fallback = {"price": 3079997, "market_time": "2026-11-24"}
        old_primary = {"price": 3060000, "market_time": "2026-11-23T17:59:59+03:30"}
        newest = stock_app.merge_commodity_feed_quotes(({name: fallback}, {name: old_primary}))
        self.assertEqual(newest[name], fallback)

        current_primary = {**old_primary, "market_time": "2026-11-24T17:59:48+03:30"}
        newest = stock_app.merge_commodity_feed_quotes(({name: fallback}, {name: current_primary}))
        self.assertEqual(newest[name], current_primary)

    def test_route_serves_full_catalog_and_retains_last_price_on_refresh_failure(self):
        item = stock_app.load_commodity_catalog()[0]
        quote = {
            "price": 450.5,
            "unit": "تومان/کیلووات‌ساعت",
            "market_time": "1405/09/03",
        }
        with tempfile.TemporaryDirectory() as directory, patch.multiple(
            stock_app,
            STOCK_DATABASE_FILE=str(Path(directory) / "stocks.db"),
            stock_database_ready=False,
            commodity_cache={"data": None, "fetched_at": 0},
        ), patch.object(stock_app, "fetch_commodity_price_feeds") as feeds:
            client = stock_app.app.test_client()
            original = client.get("/commodities").get_json()
            self.assertEqual(len(original["commodities"]), 64)
            rows = {row["key"]: row for row in original["commodities"]}
            self.assertEqual(rows["commodity-05"]["symbol_relations"]["فایرا"], "inverse")
            self.assertEqual(rows["commodity-06"]["symbol_relations"]["فایرا"], "direct")
            self.assertEqual(rows["copper-cathode-certificate"]["symbol_relations"], {})
            copper = {
                row["key"]: row["name"] for row in original["commodities"]
                if row["key"] in {"commodity-19", "copper-cathode-certificate"}
            }
            self.assertEqual(copper, {
                "commodity-19": "کاتد مس بورس کالا (فیزیکی)",
                "copper-cathode-certificate": stock_app.RAHAVARD_COPPER_CERTIFICATE["name"],
            })
            self.assertTrue(all(
                "commodityscope.com" not in row["reference_url"]
                for row in original["commodities"]
            ))
            self.assertIn("fastmarkets.com", rows["commodity-26"]["reference_url"])
            self.assertIn("argusmedia.com", rows["commodity-05"]["reference_url"])
            self.assertIsNone(rows["commodity-26"]["price"])
            self.assertIn("بمپنا", original["commodities"][0]["symbols"])
            self.assertIsNone(original["commodities"][0]["price"])
            feeds.assert_not_called()

            feeds.return_value = {item["name"]: quote}
            refreshed = client.get("/commodities?refresh=1").get_json()
            self.assertEqual(refreshed["priced_count"], 1)
            self.assertFalse(refreshed["commodities"][0]["is_stale"])

            feeds.return_value = {
                item["name"]: {**quote, "price": 100, "market_time": "1405/09/02"}
            }
            saved = client.get("/commodities?refresh=1").get_json()["commodities"][0]
            self.assertEqual(saved["price"], 450.5)
            self.assertTrue(saved["is_stale"])

            stock_app.commodity_cache["data"] = None
            feeds.return_value = {}
            retained = client.get("/commodities?refresh=1").get_json()["commodities"][0]
            self.assertEqual(retained["price"], 450.5)
            self.assertTrue(retained["is_stale"])
