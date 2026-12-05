from __future__ import annotations

import csv
import os
import re
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pdfplumber
import pytest
from openpyxl import load_workbook

from ingest.spreadsheet.read import read


ROOT = Path(__file__).resolve().parents[2]
PACK = Path(os.environ.get("KK_PACK", ROOT / "data" / "pack"))
pytestmark = pytest.mark.skipif(
    not (PACK / "schema").exists(),
    reason="pack not in data/pack (set KK_PACK)",
)

WORKBOOK = PACK / "clients/larkhall/spreadsheet/Larkhall accounts 2026-27.xlsx"


def _parse_date(value):
    for format_string in ("%d/%m/%Y", "%d-%b-%y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value.strip(), format_string).date()
        except ValueError:
            continue
    raise ValueError(f"Unsupported date {value!r}")


def _invoice_kg_by_month():
    quantities = defaultdict(Decimal)
    for path in sorted((PACK / "clients/larkhall/sales-invoices").glob("LCR-*.pdf")):
        with pdfplumber.open(path) as pdf:
            text = "\n".join(page.extract_text() or "" for page in pdf.pages)
        date_match = re.search(r"Date\s+(\d{2}/\d{2}/\d{4})", text)
        if not date_match:
            raise AssertionError(f"No invoice date found in {path.name}")
        month = _parse_date(date_match.group(1)).strftime("%Y-%m")
        for line in text.splitlines():
            quantity_match = re.search(r"(?<![\w.])(\d+(?:\.\d+)?)\s+kg\s+£", line)
            if quantity_match:
                quantities[month] += Decimal(quantity_match.group(1))
    return quantities


def _bank_csv_closes():
    closes = {}
    for path in sorted((PACK / "clients/larkhall/bank").glob("*.csv")):
        with path.open(encoding="cp1252", newline="") as stream:
            rows = list(csv.DictReader(stream))
        if rows:
            last = {key.strip().lower(): value for key, value in rows[-1].items()}
            closes[path.stem] = Decimal(last["balance"])
    return closes


def test_each_tab_except_old_is_a_document_and_cafes_total_comes_from_cells():
    workbook = load_workbook(WORKBOOK, data_only=True, read_only=True)
    documents = read(PACK)["documents"]
    expected_tabs = [
        (index, worksheet.title)
        for index, worksheet in enumerate(workbook.worksheets, start=1)
        if worksheet.title != "Old"
    ]

    assert len(documents) == len(expected_tabs)
    assert {
        document["source"]["pages"]: document["id"] for document in documents
    } == {
        index: f"lar-doc-other-spreadsheet-{re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-')}"
        for index, title in expected_tabs
    }

    cafes = workbook["Cafes"]
    header_row = next(
        row
        for row in cafes.iter_rows(values_only=True)
        if "Usual Monthly kg" in row
    )
    kg_column = header_row.index("Usual Monthly kg")
    header_number = next(
        index
        for index, row in enumerate(cafes.iter_rows(values_only=True), start=1)
        if row == header_row
    )
    cafe_total = sum(
        Decimal(str(row[kg_column]))
        for row_number, row in enumerate(cafes.iter_rows(values_only=True), start=1)
        if row_number > header_number and isinstance(row[kg_column], (int, float))
    )
    cafes_document = next(
        document
        for document in documents
        if document["id"] == "lar-doc-other-spreadsheet-cafes"
    )
    assert cafes_document["total"] == float(cafe_total)
    assert len({document["id"] for document in documents}) == len(documents)
    workbook.close()


def test_workbook_bank_closes_match_bank_csvs():
    workbook = load_workbook(WORKBOOK, data_only=True, read_only=True)
    bank_sheet = workbook["Bank"]
    rows = list(bank_sheet.iter_rows(values_only=True))
    header_row = next(row for row in rows if "Month End" in row)
    date_column = header_row.index("Month End")
    balance_column = header_row.index("Closing Balance (GBP)")
    header_index = rows.index(header_row)
    spreadsheet_closes = {
        _parse_date(row[date_column]).strftime("%Y-%m"): Decimal(
            str(row[balance_column])
        )
        for row in rows[header_index + 1 :]
        if row[date_column] and row[date_column] != "Month End"
    }
    csv_closes = _bank_csv_closes()

    for month, csv_close in csv_closes.items():
        assert spreadsheet_closes[month] - csv_close == Decimal("0.00")
    workbook.close()


def test_cafes_monthly_volume_gap_is_not_reconciled():
    workbook = load_workbook(WORKBOOK, data_only=True, read_only=True)
    cafes = workbook["Cafes"]
    header = next(row for row in cafes.iter_rows(values_only=True) if "Usual Monthly kg" in row)
    kg_column = header.index("Usual Monthly kg")
    rows = list(cafes.iter_rows(values_only=True))
    header_index = rows.index(header)
    claimed_monthly_kg = sum(
        Decimal(str(row[kg_column]))
        for row in rows[header_index + 1 :]
        if isinstance(row[kg_column], (int, float))
    )
    invoice_kg = _invoice_kg_by_month()
    average_invoice_kg = sum(invoice_kg.values()) / Decimal(len(invoice_kg))

    assert claimed_monthly_kg == Decimal("942")
    assert invoice_kg == {
        "2026-09": Decimal("866"),
        "2026-10": Decimal("862"),
        "2026-11": Decimal("962"),
    }
    assert round(claimed_monthly_kg - average_invoice_kg, 2) == Decimal("45.33")
    workbook.close()
