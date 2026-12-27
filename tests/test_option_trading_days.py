import unittest
from datetime import date, datetime
from unittest.mock import patch

import app as stock_app


class OptionTradingDaysTests(unittest.TestCase):
    def test_option_spread_uses_first_ask_over_first_bid(self):
        self.assertAlmostEqual(
            stock_app.calculate_option_spread_percent(100, 110),
            10,
        )
        self.assertIsNone(stock_app.calculate_option_spread_percent(0, 110))

    def test_put_breakeven_is_strike_minus_premium(self):
        metrics = stock_app.calculate_put_option_metrics(100, 120, 5)

        self.assertEqual(metrics["breakeven_price"], 115)
        self.assertAlmostEqual(metrics["breakeven_distance"], 15)
        self.assertAlmostEqual(metrics["leverage"], 20)
        self.assertEqual(metrics["status"], "ITM")

    def test_market_watch_init_parser_returns_first_order_book_level(self):
        market_fields = [""] * 26
        market_fields[0] = "12345678901234567"
        market_fields[1] = "IRO1TEST0001"
        market_fields[2] = "آزمون"
        market_fields[3] = "شرکت آزمون"
        market_row = ",".join(market_fields)
        response = (
            f"irrelevant@{market_row}@"
            "12345678901234567,1,2,3,100,110,400,500;"
            "12345678901234567,2,1,1,90,120,300,200"
        )

        rows, limits = stock_app.parse_market_watch_init(response)

        self.assertEqual(rows, [market_row])
        self.assertEqual(limits["12345678901234567"]["best_buy_price"], 100)
        self.assertEqual(limits["12345678901234567"]["best_sell_price"], 110)

    def test_excludes_thursday_friday_and_official_holiday(self):
        # 2026-10-27 is Tuesday. The following five calendar days include
        # Wednesday (declared holiday here), Thursday and Friday.
        result = stock_app.calculate_trading_days_remaining(
            "1405/08/10",
            today=date(2026, 10, 27),
            official_holidays={date(2026, 10, 28)},
        )

        self.assertEqual(result, 2)

    def test_expired_contract_has_no_remaining_trading_day(self):
        result = stock_app.calculate_trading_days_remaining(
            "1405/08/04",
            today=date(2026, 10, 27),
            official_holidays=set(),
        )

        self.assertEqual(result, 0)

    def test_option_burning_returns_twenty_rows_with_best_buy_price(self):
        options = []
        for index in range(25):
            options.append({
                "ins_code": str(index),
                "symbol": f"اختیار{index}",
                "option_last_price": 100 + index,
                "breakeven_distance": index + 1,
                "status": "OTM",
            })

        bases = [{
            "base_symbol": "فولاد",
            "groups": [{
                "days_remaining": 10,
                "trading_days_remaining": 5,
                "options": [option],
            } for option in options],
        }]

        rows = stock_app.build_option_burning_summary(
            bases,
            limit=20,
            best_buy_fetcher=lambda ins_code: int(ins_code) + 1_000,
        )

        self.assertEqual(len(rows), 20)
        self.assertEqual(rows[0]["symbol"], "اختیار24")
        self.assertEqual(rows[0]["best_buy_price"], 1_024)
        self.assertNotIn("_ins_code", rows[0])
        all_rows = stock_app.build_option_burning_summary(
            bases, limit=None,
            best_buy_fetcher=lambda ins_code: int(ins_code) + 1_000,
        )
        self.assertEqual(len(all_rows), 25)
        self.assertEqual(all_rows[:20], rows)
        self.assertEqual(all_rows[-1]["symbol"], "اختیار0")
        self.assertEqual(all_rows[-1]["base_symbol"], "فولاد")

    def test_option_burning_excludes_best_bid_below_ten(self):
        bases = [{
            "base_symbol": "فولاد",
            "groups": [{
                "days_remaining": 10,
                "trading_days_remaining": 5,
                "options": [
                    {
                        "ins_code": "high",
                        "symbol": "اختیار با خرید نامعتبر",
                        "option_last_price": 100,
                        "breakeven_distance": 30,
                        "status": "OTM",
                    },
                    {
                        "ins_code": "valid",
                        "symbol": "اختیار معتبر",
                        "option_last_price": 90,
                        "breakeven_distance": 20,
                        "status": "OTM",
                    },
                ],
            }],
        }]
        best_bids = {"high": 9, "valid": 10}

        rows = stock_app.build_option_burning_summary(
            bases,
            best_buy_fetcher=best_bids.get,
        )

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["symbol"], "اختیار معتبر")
        self.assertEqual(rows[0]["best_buy_price"], 10)

    def test_option_burning_uses_eight_percent_for_all_leveraged_funds(self):
        leveraged_symbols = (
            "اهرم",
            "بیدار",
            "پیشران",
            "توان",
            "جهش",
            "دوایکس",
            "شتاب",
            "موج",
            "نارنج",
            "نارنج اهرم",
        )

        for base_symbol in leveraged_symbols:
            with self.subTest(base_symbol=base_symbol):
                rows = stock_app.build_option_burning_summary(
                    [{
                        "base_symbol": base_symbol,
                        "groups": [{
                            "trading_days_remaining": 2,
                            "options": [{
                                "symbol": "اختیار آزمون",
                                "option_last_price": 10,
                                "best_buy_price": 10,
                                "breakeven_distance": 12,
                                "status": "OTM",
                            }],
                        }],
                    }],
                    as_of=date(2026, 12, 26),
                )

                self.assertEqual(
                    rows[0]["option_burning_percentage"],
                    75,
                )

        ordinary_rows = stock_app.build_option_burning_summary(
            [{
                "base_symbol": "فولاد",
                "groups": [{
                    "trading_days_remaining": 2,
                    "options": [{
                        "symbol": "اختیار عادی",
                        "option_last_price": 10,
                        "best_buy_price": 10,
                        "breakeven_distance": 12,
                        "status": "OTM",
                    }],
                }],
            }],
            as_of=date(2026, 12, 26),
        )
        self.assertEqual(
            ordinary_rows[0]["option_burning_percentage"],
            120,
        )

    def test_daily_ranges_preserve_boards_negotiated_limits_and_history(self):
        new_day = date(2026, 12, 26)
        old_day = date(2026, 12, 25)
        for symbol, old, new in (("فولاد", 3, 5), ("اهرم", 6, 8)):
            self.assertEqual(stock_app.option_base_daily_range_percent({"base_symbol": symbol}, old_day), old)
            self.assertEqual(stock_app.option_base_daily_range_percent({"base_symbol": symbol}, new_day), new)
        for board, percentage in (("زرد", 3), ("نارنجی", 2), ("قرمز", 1)):
            with self.subTest(board=board):
                self.assertEqual(stock_app.option_base_daily_range_percent(
                    {"base_symbol": "آزمون", "market_board": board}, new_day), percentage)
                self.assertEqual(stock_app.option_base_daily_range_percent({
                    "base_symbol": "آزمون", "yesterday_price": 1000,
                    "daily_upper_price": 1000 + percentage * 10,
                    "daily_lower_price": 1000 - percentage * 10,
                }, new_day), percentage)
        negotiated = {"base_symbol": "آزمون", "market_type": "بازار توافقی"}
        self.assertIsNone(stock_app.option_base_daily_range_percent(negotiated, new_day))
        self.assertEqual(stock_app.option_base_daily_range_percent({
            **negotiated, "yesterday_price": 1000, "daily_upper_price": 1100, "daily_lower_price": 900,
        }, new_day), 10)
        self.assertEqual(stock_app.option_base_daily_range_percent({
            "base_symbol": "آزمون", "yesterday_price": 10003,
            "daily_upper_price": 10503, "daily_lower_price": 9503,
        }, new_day), 5)

    def test_burning_scores_use_each_underlying_actual_exchange_limits(self):
        bases = []
        for index, percentage in enumerate((5, 8, 3, 2, 1, 10)):
            bases.append({
                "base_symbol": f"آزمون{index}", "yesterday_price": 1000,
                "daily_upper_price": 1000 + percentage * 10,
                "daily_lower_price": 1000 - percentage * 10,
                "groups": [{"trading_days_remaining": 2, "options": [{
                    "symbol": f"اختیار{index}", "option_last_price": 10,
                    "best_buy_price": 10, "breakeven_distance": 20,
                }]}],
            })
        results = stock_app.build_option_burning_summary(bases, limit=None, as_of=date(2026, 12, 26))
        scores = {row["symbol"]: row["option_burning_percentage"] for row in results}
        for index, percentage in enumerate((5, 8, 3, 2, 1, 10)):
            self.assertEqual(scores[f"اختیار{index}"], round(20 / (2 * percentage) * 100, 2))

    def test_shared_response_carries_the_underlying_actual_daily_range(self):
        def market_row(code, symbol, description, last):
            fields = [""] * 26
            fields[0], fields[1], fields[2], fields[3] = code, "IRO1TEST0001", symbol, description
            fields[7], fields[10], fields[24] = str(last), "1000000", "1000"
            return fields
        base = market_row("10000000000001", "فولاد", "فولاد مبارکه", 1000)
        base[13], base[19], base[20] = "1000", "1030", "970"
        option = market_row("10000000000002", "ضفلا1200", "اختیارخ فولاد-1100-1405/12/01", 100)
        with patch.object(stock_app, "fetch_market_watch_snapshot", return_value=(
            [",".join(base), ",".join(option)],
            {option[0]: {"best_buy_price": 100, "best_sell_price": 110}},
        )), patch.object(stock_app, "get_iran_now", return_value=datetime(2026, 12, 26, 10, tzinfo=stock_app.IRAN_TIMEZONE)), patch.object(
            stock_app, "save_trade_value_snapshot"
        ):
            payload = stock_app.generate_market_expectations()
        self.assertEqual(payload["bases"][0]["daily_range_percent"], 3)
        self.assertEqual(payload["bases"][0]["daily_upper_price"], 1030)
        self.assertEqual(payload["bases"][0]["daily_lower_price"], 970)
        row = payload["option_burning_all"][0]
        self.assertEqual(row["option_burning_percentage"], round(20 / (row["days_remaining"] * 3) * 100, 2))


if __name__ == "__main__":
    unittest.main()
