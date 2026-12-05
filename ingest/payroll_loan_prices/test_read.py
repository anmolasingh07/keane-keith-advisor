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

from ingest.payroll_loan_prices.read import read


ROOT = Path(__file__).resolve().parents[2]
PACK = Path(os.environ.get("KK_PACK", ROOT / "data" / "pack"))
pytestmark = pytest.mark.skipif(
    not (PACK / "schema").exists(),
    reason="pack not in data/pack (set KK_PACK)",
)


def _bank_lines(keyword: str):
    lines = []
    for path in sorted((PACK / "clients/larkhall/bank").glob("*.csv")):
        with path.open(encoding="cp1252", newline="") as stream:
            for row in csv.DictReader(stream):
                normalized = {key.strip().lower(): value for key, value in row.items()}
                description = normalized.get(
                    "transaction description", normalized.get("description", "")
                )
                if keyword in description.upper():
                    date_value = datetime.strptime(
                        normalized.get("transaction date", normalized.get("date")),
                        "%d/%m/%Y",
                    ).date()
                    lines.append(
                        (
                            date_value.strftime("%Y-%m"),
                            Decimal(
                                normalized.get("debit amount", normalized.get("debit"))
                                or "0.00"
                            ),
                        )
                    )
    return lines


def test_payroll_documents_and_net_pay_match_bank_salary_lines():
    result = read(PACK)
    payroll_records = [
        record for record in result["records"] if record["type"] == "wages"
    ]
    observed = defaultdict(Decimal)
    for record in payroll_records:
        observed[record["date"][:7]] += Decimal(str(record["amount"]))
    expected = defaultdict(Decimal)
    for month, debit in _bank_lines("SALARY"):
        expected[month] += debit

    assert observed.keys() == expected.keys()
    assert all(round(-observed[month], 2) == round(expected[month], 2) for month in expected)

    summary = next(
        document
        for document in result["documents"]
        if document["doc_type"] == "payroll_summary"
    )
    source = PACK / summary["source"]["file"]
    with pdfplumber.open(source) as pdf:
        text = " ".join((pdf.pages[0].extract_text() or "").split())
    printed_total = re.search(r"TOTAL NET PAY.*?£([\d,]+\.\d{2})", text).group(1)
    assert summary["total"] == float(Decimal(printed_total.replace(",", "")))


def test_loan_schedule_installments_match_bank_alderway_debits():
    result = read(PACK)
    loan_records = [
        record
        for record in result["records"]
        if record["type"] == "loan" and record["status"] == "Booked"
    ]
    observed = defaultdict(Decimal)
    for record in loan_records:
        observed[record["date"][:7]] += Decimal(str(record["amount"]))
    expected = defaultdict(Decimal)
    for month, debit in _bank_lines("ALDERWAY"):
        expected[month] += debit

    assert observed.keys() >= expected.keys()
    assert all(round(-observed[month], 2) == round(expected[month], 2) for month in expected)


def test_every_payroll_loan_insurance_and_price_list_pdf_is_documented():
    result = read(PACK)
    source_files = {
        document["source"]["file"] for document in result["documents"]
    }
    expected_files = set()
    for folder in ("payroll", "loan", "insurance", "price-lists"):
        expected_files.update(
            path.relative_to(PACK).as_posix()
            for path in (PACK / "clients/larkhall" / folder).glob("*.pdf")
        )

    assert source_files == expected_files
    assert len({document["id"] for document in result["documents"]}) == len(
        result["documents"]
    )
    assert len({record["id"] for record in result["records"]}) == len(
        result["records"]
    )
    assert all(
        "row" not in record["source"]
        and "page" in record["source"]
        and "line" in record["source"]
        for record in result["records"]
    )
