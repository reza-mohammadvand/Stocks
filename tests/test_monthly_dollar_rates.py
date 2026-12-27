import tempfile
import unittest
from io import BytesIO
from pathlib import Path

from openpyxl import Workbook

from monthly_dollar_rates import DollarRateError, MonthlyDollarRateSource, parse_monthly_dollar_workbook


def matrix_bytes(rows=None):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Dollar"
    for row in rows or [["ماه", 1404, "۱۴۰۵"], ["آذر", 100, 200], ["دی ", 110, 220], ["av", 999, 999]]:
        sheet.append(row)
    output = BytesIO()
    workbook.save(output)
    workbook.close()
    return output.getvalue()


class MonthlyDollarRateTests(unittest.TestCase):
    def test_reads_jalali_matrix_ignores_annual_average_and_tracks_cells(self):
        rates = parse_monthly_dollar_workbook(matrix_bytes())
        self.assertEqual(rates.rates, {(1404, 9): 100, (1405, 9): 200, (1404, 10): 110, (1405, 10): 220})
        self.assertEqual(rates.source_cells[(1405, 10)], {"sheet": "Dollar", "cell": "C3"})
        self.assertEqual(rates.invalid_periods, {})

    def test_missing_and_invalid_prices_do_not_become_zero(self):
        rates = parse_monthly_dollar_workbook(matrix_bytes([
            ["ماه", 1404, 1405], ["آذر", 100, None], ["دی", 0, -1], ["بهمن", True, "NaN"]
        ]))
        self.assertEqual(rates.rates, {(1404, 9): 100})
        self.assertEqual(len(rates.invalid_periods), 5)

    def test_duplicate_periods_and_unreadable_workbook_are_rejected(self):
        for content in (matrix_bytes([["ماه", 1405, 1405], ["دی", 100, 200]]),
                        matrix_bytes([["ماه", 1405], ["دی", 100], ["دی ", 110]]), b"not an xlsx"):
            with self.subTest(content_length=len(content)), self.assertRaises(DollarRateError):
                parse_monthly_dollar_workbook(content)

    def test_file_edits_reload_rates_without_modifying_the_workbook(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "Dollar.xlsx"
            original = matrix_bytes()
            path.write_bytes(original)
            source = MonthlyDollarRateSource(path)
            first = source.read()
            self.assertIs(source.read(), first)
            self.assertEqual(path.read_bytes(), original)
            path.write_bytes(matrix_bytes([["ماه", 1405], ["دی", 300]]))
            second = source.read()
            self.assertNotEqual(first.fingerprint, second.fingerprint)
            self.assertEqual(second.rates[(1405, 10)], 300)
            path.unlink()
            with self.assertRaises(DollarRateError):
                source.read()


if __name__ == "__main__":
    unittest.main()
