import json
import unittest
from datetime import timedelta
from unittest.mock import patch

import app as stock_app


class StockQueueSourceTests(unittest.TestCase):
    def setUp(self):
        today = stock_app.datetime.now(stock_app.IRAN_TIMEZONE).date()
        self.today = today.isoformat()
        self.yesterday = (today - timedelta(days=1)).isoformat()
        self.earlier = (today - timedelta(days=2)).isoformat()
        self.current = [
            {"symbol": name, "ins_code": str(index), "market_date": self.today,
             "last_price": 100, "closing_price": 100, "daily_upper_price": 110,
             "daily_lower_price": 90, "trade_value": 0,
             "order_book_buy_value": 0, "order_book_sell_value": 0}
            for index, name in enumerate(("BUY", "SELL", "OLD", "MISSING"), 1)
        ]
        self.buy = {**self.current[0], "trade_date": self.yesterday,
                    "last_price": 110, "closing_price": 109,
                    "trade_value": 4000, "order_book_buy_value": 1000}
        self.sell = {**self.current[1], "trade_date": self.yesterday,
                     "last_price": 90, "closing_price": 91,
                     "trade_value": 6000, "order_book_sell_value": 2000}
        self.history = {
            "BUY": [self.buy, {**self.buy, "trade_date": self.earlier}],
            "SELL": [self.sell],
            # A newer non-queue snapshot must exclude this old queue.
            "OLD": [{**self.current[2], "trade_date": self.yesterday},
                    {**self.buy, "symbol": "OLD", "trade_date": self.earlier}],
        }

    def test_latest_saved_mode_uses_one_complete_snapshot_and_never_fetches_live(self):
        for side, getter in (("buy", stock_app.get_stock_buy_queue_summary),
                             ("sell", stock_app.get_stock_sell_queue_summary)):
            for source, reader in (("featured", "read_stock_database"), ("all", "read_all_stock_database")):
                with self.subTest(side=side, source=source), patch.object(
                    stock_app, reader, return_value=(self.current, {})
                ), patch.object(stock_app, "read_stock_strategy_history", return_value=self.history) as history, patch.object(
                    stock_app, "fetch_live_stock_buy_queue_rows"
                ) as live:
                    result = getter(source=source, live=True, use_saved_data=True)
                    live.assert_not_called()
                    self.assertTrue(history.call_args.kwargs["snapshots_only"])
                self.assertEqual(result["matched_count"], 1)
                self.assertEqual(result["data_mode"], "latest_saved")
                self.assertEqual(result["data_source"], "daily_snapshot")
                row = result["stocks"][0]
                self.assertEqual(row["market_date"], self.yesterday)
                self.assertEqual(row["symbol"], "BUY" if side == "buy" else "SELL")
                self.assertEqual(row[f"{side}_queue_value"], 1000 if side == "buy" else 2000)
                self.assertEqual(row["trade_value"], 4000 if side == "buy" else 6000)
                self.assertEqual(row["traded_value_percent"], 80 if side == "buy" else 75)
                self.assertEqual(row["consecutive_queue_days"], 2 if side == "buy" else 1)

    def test_previous_day_excludes_today_even_when_latest_saved_is_enabled(self):
        history = {**self.history, "BUY": [
            {**self.buy, "trade_date": self.today, "order_book_buy_value": 9000}, *self.history["BUY"]
        ]}
        with patch.object(stock_app, "read_stock_database", return_value=(self.current, {})), patch.object(
            stock_app, "read_stock_strategy_history", return_value=history
        ), patch.object(stock_app, "fetch_live_stock_buy_queue_rows") as live:
            latest = stock_app.get_stock_buy_queue_summary(source="featured", use_saved_data=True, live=True)
            previous = stock_app.get_stock_buy_queue_summary(source="featured", use_saved_data=True, use_previous_day=True, live=True)
        live.assert_not_called()
        self.assertEqual(latest["stocks"][0]["market_date"], self.today)
        self.assertEqual(latest["stocks"][0]["buy_queue_value"], 9000)
        self.assertEqual(previous["data_mode"], "previous_day")
        self.assertEqual(previous["stocks"][0]["market_date"], self.yesterday)
        self.assertEqual(previous["stocks"][0]["buy_queue_value"], 1000)

    def test_queue_history_does_not_overlay_indicator_or_adjusted_price_backfills(self):
        with patch.object(stock_app, "initialize_stock_database"), patch.object(
            stock_app, "stock_database_connection"
        ) as database, patch.object(stock_app, "refresh_stock_snapshot_derived_fields", side_effect=lambda row: row), patch.object(
            stock_app, "read_stock_strategy_metric_history"
        ) as metrics, patch.object(stock_app, "read_stock_price_history") as prices:
            database.return_value.__enter__.return_value.execute.return_value.fetchall.return_value = [
                {"trade_date": self.yesterday, "symbol": "BUY", "data_json": json.dumps(self.buy)}
            ]
            history = stock_app.read_stock_strategy_history(snapshots_only=True)
        metrics.assert_not_called()
        prices.assert_not_called()
        self.assertEqual(history["BUY"][0]["trade_value"], 4000)
        self.assertEqual(history["BUY"][0]["order_book_buy_value"], 1000)

    def test_both_endpoints_forward_saved_mode_and_disable_live(self):
        client = stock_app.app.test_client()
        for side in ("buy", "sell"):
            with self.subTest(side=side), patch.object(
                stock_app, f"get_stock_{side}_queue_summary", return_value={"stocks": []}
            ) as getter:
                result = client.get(f"/stock-{side}-queues?use_saved_data=1&live=1")
                self.assertEqual(result.status_code, 200)
                self.assertTrue(getter.call_args.kwargs["use_saved_data"])
                self.assertFalse(getter.call_args.kwargs["live"])
                client.get(f"/stock-{side}-queues?use_saved_data=0")
                self.assertFalse(getter.call_args.kwargs["use_saved_data"])
                self.assertTrue(getter.call_args.kwargs["live"])


if __name__ == "__main__":
    unittest.main()
