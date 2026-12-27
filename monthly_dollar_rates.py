"""Read the user-maintained Jalali monthly dollar matrix without editing it."""

import hashlib
import math
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from threading import Lock
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter


DEFAULT_DOLLAR_FILE = Path(__file__).with_name("Dollar.xlsx")
MONTH_NAMES = ("فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
               "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند")
DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩يك", "01234567890123456789یک")


class DollarRateError(ValueError):
    pass


def _text(value):
    return str(value or "").translate(DIGITS).replace("\u200c", "").strip()


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        result = float(_text(value).replace(",", "").replace("٬", ""))
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class MonthlyDollarRates:
    rates: dict
    source_cells: dict
    invalid_periods: dict
    fingerprint: str
    source_file: str


def parse_monthly_dollar_workbook(content, source_file="Dollar.xlsx"):
    """Years are column headings; Persian month names identify the twelve rows."""
    try:
        workbook = load_workbook(BytesIO(content), data_only=True, read_only=True)
    except (OSError, ValueError, BadZipFile, KeyError) as error:
        raise DollarRateError("فایل Dollar.xlsx قابل خواندن نیست؛ ذخیرهٔ فایل اکسل را کامل کنید.") from error
    rates, cells, invalid = {}, {}, {}
    found = False
    try:
        for sheet in workbook:
            rows = sheet.iter_rows(values_only=True)
            header = next(rows, ())
            years = {}
            for column, value in enumerate(header, 1):
                year = _number(value)
                if year is None or not year.is_integer() or not 1200 <= year <= 1600:
                    continue
                if int(year) in years.values():
                    raise DollarRateError(f"ستون سال {int(year)} در فایل دلار تکراری است.")
                years[column] = int(year)
            if not years:
                continue
            month_rows = set()
            for row_number, row in enumerate(rows, 2):
                label = _text(row[0]) if row else ""
                if label not in MONTH_NAMES:
                    continue  # Ignore the workbook's annual-average row and notes.
                found = True
                month = MONTH_NAMES.index(label) + 1
                if month in month_rows:
                    raise DollarRateError(f"ردیف ماه {label} در فایل دلار تکراری است.")
                month_rows.add(month)
                for column, year in years.items():
                    key = (year, month)
                    if key in cells:
                        raise DollarRateError(f"قیمت دلار {year}/{month:02d} در چند شیت تکرار شده است.")
                    cells[key] = {"sheet": sheet.title, "cell": f"{get_column_letter(column)}{row_number}"}
                    value = _number(row[column - 1] if column <= len(row) else None)
                    if value is not None and value > 0:
                        rates[key] = value
                    else:
                        invalid[key] = "قیمت دلار خالی، نامعتبر یا غیرمثبت است."
    finally:
        workbook.close()
    if not found or not rates:
        raise DollarRateError("در فایل Dollar.xlsx جدول سال‌ها و ماه‌های فارسی با قیمت معتبر پیدا نشد.")
    return MonthlyDollarRates(rates, cells, invalid, hashlib.sha256(content).hexdigest(), str(source_file))


class MonthlyDollarRateSource:
    """Re-read changed file contents, even if an editor preserves its mtime."""

    def __init__(self, path=DEFAULT_DOLLAR_FILE):
        self.path = Path(path)
        self.lock = Lock()
        self.snapshot = None

    def read(self):
        try:
            content = self.path.read_bytes()
        except OSError as error:
            raise DollarRateError("فایل Dollar.xlsx در پوشهٔ پروژه موجود نیست یا در دسترس نیست.") from error
        fingerprint = hashlib.sha256(content).hexdigest()
        with self.lock:
            if self.snapshot is None or self.snapshot.fingerprint != fingerprint:
                self.snapshot = parse_monthly_dollar_workbook(content, self.path.name)
            return self.snapshot
