from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from openpyxl import load_workbook


_TOTAL_COLUMNS = {
    "Sales": "Gross",
    "Online": "Amount Hit Bank (GBP)",
    "Market": "Total Zero-Rated (0% VAT)",
    "Costs": "Amount (GBP)",
    "Green coffee": "GBP Entered",
    "Wages": "Net Paid",
    "Cafes": "Usual Monthly kg",
}


def _number(value) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return None
    return Decimal(str(value))


def _as_float(value: Decimal) -> float:
    return float(value.quantize(Decimal("0.01")))


def _column_position(worksheet, label: str) -> tuple[int, int]:
    for row_number, row in enumerate(worksheet.iter_rows(values_only=True), start=1):
        for column_number, value in enumerate(row, start=1):
            if value == label:
                return row_number, column_number
    raise ValueError(f"Could not find {label!r} in worksheet {worksheet.title!r}")


def _is_total_row(row: tuple) -> bool:
    return any(
        isinstance(value, str) and value.strip().lower().startswith("total")
        for value in row
    )


def _sum_column(worksheet, label: str) -> Decimal:
    header_row, column = _column_position(worksheet, label)
    total = Decimal("0")
    for row_number, row in enumerate(worksheet.iter_rows(values_only=True), start=1):
        if row_number <= header_row or _is_total_row(row):
            continue
        amount = _number(row[column - 1])
        if amount is not None:
            total += amount
    return total


def _parse_date(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        for format_string in ("%d/%m/%Y", "%d-%b-%y", "%Y-%m-%d"):
            try:
                return datetime.strptime(value.strip(), format_string).date()
            except ValueError:
                continue
    return None


def _bank_closing_balance(worksheet) -> Decimal:
    header_row, date_column = _column_position(worksheet, "Month End")
    _, balance_column = _column_position(worksheet, "Closing Balance (GBP)")
    balances = []
    for row_number, row in enumerate(worksheet.iter_rows(values_only=True), start=1):
        if row_number <= header_row:
            continue
        row_date = _parse_date(row[date_column - 1])
        amount = _number(row[balance_column - 1])
        if row_date and amount is not None:
            balances.append((row_date, amount))
    if not balances:
        raise ValueError("No month-end balances found in the Bank worksheet")
    return max(balances, key=lambda item: item[0])[1]


def _bank_closing_date(worksheet) -> date:
    header_row, date_column = _column_position(worksheet, "Month End")
    dates = [
        row[date_column - 1]
        for row_number, row in enumerate(worksheet.iter_rows(values_only=True), start=1)
        if row_number > header_row and _parse_date(row[date_column - 1])
    ]
    return max(_parse_date(value) for value in dates)


def _labelled_amount(worksheet, label: str, amount_column: str) -> Decimal:
    header_row, value_column = _column_position(worksheet, amount_column)
    for row_number, row in enumerate(worksheet.iter_rows(values_only=True), start=1):
        if row_number > header_row and row[0] == label:
            amount = _number(row[value_column - 1])
            if amount is not None:
                return amount
    raise ValueError(f"Could not find {label!r} in worksheet {worksheet.title!r}")


def _notes_count(worksheet) -> Decimal:
    populated_rows = [
        row[0]
        for row_number, row in enumerate(worksheet.iter_rows(values_only=True), start=1)
        if row_number > 1 and row and row[0] is not None
    ]
    return Decimal(len(populated_rows))


def _worksheet_total(worksheet) -> Decimal:
    if worksheet.title in _TOTAL_COLUMNS:
        return _sum_column(worksheet, _TOTAL_COLUMNS[worksheet.title])
    if worksheet.title == "VAT":
        return _labelled_amount(
            worksheet, "Estimated Net VAT Due / (Refund)", "Amount (GBP)"
        )
    if worksheet.title == "Bank":
        return _bank_closing_balance(worksheet)
    if worksheet.title == "Notes":
        return _notes_count(worksheet)
    raise ValueError(f"Unsupported worksheet {worksheet.title!r}")


def read(pack: Path, client: str = "larkhall") -> dict:
    pack = Path(pack)
    path = pack / "clients" / client / "spreadsheet" / "Larkhall accounts 2026-27.xlsx"
    workbook = load_workbook(path, data_only=True, read_only=True)
    bank_sheet = workbook["Bank"]
    header_row, currency_column = _column_position(bank_sheet, "Closing Balance (GBP)")
    currency_header = next(
        row[currency_column - 1]
        for row_number, row in enumerate(bank_sheet.iter_rows(values_only=True), start=1)
        if row_number == header_row
    )
    currency_match = re.search(r"\((GBP|USD|EUR)\)", str(currency_header))
    if not currency_match:
        raise ValueError("Could not identify the workbook's base currency")

    modified = workbook.properties.modified
    if modified is None:
        modified = datetime.combine(_bank_closing_date(bank_sheet), datetime.min.time())
    document_date = modified.date().isoformat()
    issuer = workbook.properties.creator or workbook.properties.lastModifiedBy
    if not issuer:
        raise ValueError("Could not identify the workbook creator")

    relative_path = path.relative_to(pack).as_posix()
    documents = []
    for tab_index, worksheet in enumerate(workbook.worksheets, start=1):
        if worksheet.title == "Old":
            continue
        slug = re.sub(r"[^a-z0-9]+", "-", worksheet.title.lower()).strip("-")
        documents.append(
            {
                "id": f"lar-doc-other-spreadsheet-{slug}",
                "client": client,
                "source": {"file": relative_path, "pages": tab_index},
                "doc_type": "other",
                "issuer": issuer,
                "date": document_date,
                "currency": currency_match.group(1),
                "total": _as_float(_worksheet_total(worksheet)),
                "references": [],
            }
        )
    workbook.close()
    return {"documents": documents}
