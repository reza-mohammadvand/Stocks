import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app as stock_app


class SavedOptionStrategyTests(unittest.TestCase):
    def test_create_read_persist_delete_and_validate(self):
        with tempfile.TemporaryDirectory() as directory, patch.multiple(
            stock_app, STOCK_DATABASE_FILE=str(Path(directory) / "stocks.db"), stock_database_ready=False
        ), patch.object(stock_app, "fetch_tsetmc_json", return_value={
            "instrumentInfo": {"lVal18AFC": "ضآزمون", "contractSize": 1000}
        }) as source:
            client = stock_app.app.test_client()
            payload = {
                "option_symbol": "ضآزمون", "base_symbol": "آزمون", "ins_code": "123456",
                "base_purchase_price": 1000, "option_sale_price": 100,
                "base_quantity": 2000, "option_quantity": 2, "strike": 1100, "expiry_date": "1405/12/01"
            }
            response = client.post("/saved-option-strategies", json=payload)
            self.assertEqual(response.status_code, 201)
            record = response.get_json()["strategy"]
            self.assertEqual(record["contract_size"], 1000)
            self.assertEqual(record["option_quantity"], 2)
            self.assertEqual(client.get("/saved-option-strategies").get_json()["strategies"], [record])
            stock_app.stock_database_ready = False
            self.assertEqual(client.get("/saved-option-strategies").get_json()["strategies"], [record])
            for field, value in (("base_purchase_price", 0), ("option_sale_price", -1),
                                 ("option_quantity", 1.5), ("base_quantity", True), ("strike", "NaN")):
                with self.subTest(field=field):
                    result = client.post("/saved-option-strategies", json={**payload, field: value})
                    self.assertEqual(result.status_code, 400)
            source.return_value = {"instrumentInfo": {"lVal18AFC": "ضآزمون", "contractSize": 0}}
            self.assertEqual(client.post("/saved-option-strategies", json=payload).status_code, 400)
            self.assertEqual(len(client.get("/saved-option-strategies").get_json()["strategies"]), 1)
            self.assertEqual(client.delete(f"/saved-option-strategies/{record['id']}").status_code, 200)
            self.assertEqual(client.get("/saved-option-strategies").get_json()["strategies"], [])
            self.assertEqual(client.delete(f"/saved-option-strategies/{record['id']}").status_code, 404)


if __name__ == "__main__":
    unittest.main()
