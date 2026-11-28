import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app as stock_app


class CommodityTests(unittest.TestCase):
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
            copper = {
                row["key"]: row["name"] for row in original["commodities"]
                if row["key"] in {"commodity-19", "copper-cathode-certificate"}
            }
            self.assertEqual(copper, {
                "commodity-19": "کاتد مس بورس کالا (فیزیکی)",
                "copper-cathode-certificate": stock_app.RAHAVARD_COPPER_CERTIFICATE["name"],
            })
            source_only = [
                row for row in original["commodities"]
                if row["reference_url"].startswith("https://commodityscope.com/embed/")
            ]
            self.assertEqual(len(source_only), 10)
            self.assertTrue(all(row["price"] is None for row in source_only))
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
