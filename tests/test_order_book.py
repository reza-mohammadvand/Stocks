import unittest
from unittest.mock import patch

import app as stock_app


class LiveOrderBookTests(unittest.TestCase):
    def setUp(self):
        self.client = stock_app.app.test_client()
        self.level = {
            "number": 1, "zOrdMeDem": 2, "qTitMeDem": 300, "pMeDem": 100,
            "pMeOf": 110, "qTitMeOf": 400, "zOrdMeOf": 3,
        }

    def test_live_levels_sorted_and_limited_without_cache(self):
        rows = [{**self.level, "number": n} for n in [6, 5, 3, 1, 4, 2]]
        with patch.object(stock_app, "fetch_tsetmc_json", return_value={"bestLimits": rows}) as fetch:
            response = self.client.get("/order-book?ins_code=123")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        payload = response.get_json()
        self.assertEqual([row["level"] for row in payload["levels"]], [1, 2, 3, 4, 5])
        self.assertEqual(payload["levels"][0]["buy_volume"], 300)
        self.assertEqual(payload["levels"][0]["sell_price"], 110)
        self.assertIn("received_at", payload)
        fetch.assert_called_once_with("https://cdn.tsetmc.com/api/BestLimits/123", attempts=1)

    def test_symbol_resolution_and_empty_book(self):
        with patch.object(stock_app, "find_stock_instrument", return_value={"insCode": "123"}) as find, patch.object(
            stock_app, "fetch_tsetmc_json", return_value={"bestLimits": []}
        ):
            response = self.client.get("/order-book", query_string={"symbol": "فملی"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["ins_code"], "123")
        self.assertEqual(response.get_json()["levels"], [])
        find.assert_called_once_with("فملی")

    def test_invalid_identifier_and_missing_symbol(self):
        with patch.object(stock_app, "fetch_tsetmc_json") as fetch:
            for query in ["", "?ins_code=12/34", "?ins_code=" + "1" * 26]:
                self.assertEqual(self.client.get("/order-book" + query).status_code, 400)
            fetch.assert_not_called()
        with patch.object(stock_app, "find_stock_instrument", return_value=None):
            self.assertEqual(self.client.get("/order-book?symbol=unknown").status_code, 404)

    def test_bad_upstream_data_is_not_an_empty_success(self):
        for data in [{}, {"bestLimits": {}}, {"bestLimits": [None]},
                     {"bestLimits": [{**self.level, "pMeDem": "NaN"}]}]:
            with self.subTest(data=data), patch.object(stock_app, "fetch_tsetmc_json", return_value=data):
                self.assertEqual(self.client.get("/order-book?ins_code=123").status_code, 502)


if __name__ == "__main__":
    unittest.main()
