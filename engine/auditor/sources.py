import csv
import hashlib
import io
import json
import re
from dataclasses import dataclass
from decimal import Decimal
from email import policy
from email.parser import BytesParser
from functools import lru_cache
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter
from pypdf import PdfReader
from pypdf.errors import PdfReadError


def _csv_rows(path, *, strict=False):
    raw = path.read_bytes()
    try:
        contents = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        contents = raw.decode("cp1252")
    reader = csv.DictReader(io.StringIO(contents, newline=""), strict=strict)
    headers = [re.sub(r"[^a-z0-9]+", "_", field.lower()).strip("_")
               for field in (reader.fieldnames or [])]
    if len(set(headers)) != len(headers):
        raise ValueError("duplicate CSV headings")
    reader.fieldnames = headers
    rows = {}
    line = reader.line_num + 1
    for fields in reader:
        rows[line] = fields
        line = reader.line_num + 1
    return rows


def _sheet_rows(path, sheet):
    book = load_workbook(path, data_only=True, read_only=True)
    try:
        if not sheet and len(book.sheetnames) != 1:
            raise ValueError("a spreadsheet row needs a worksheet name")
        worksheet = book[sheet or book.sheetnames[0]]
        return worksheet.title, tuple(worksheet.values)
    finally:
        book.close()


def _pdf_fields(text):
    fields = {"text": text}
    for field, label in {
        "net": r"Net|Subtotal \(ex VAT\)",
        "vat": r"VAT|Total VAT",
        "gross": r"Paid|Total Payable|Total Due",
        "date": r"Date",
        "due_date": r"Due Date",
        "currency": r"Currency",
        "number": r"Number",
    }.items():
        token = r"[£$][\d,.]+" if field in {"net", "vat", "gross"} else r"\S+"
        matches = re.findall(rf"^[ \t]*(?:{label})(?:[ \t]+|[ \t]*\n[ \t]*)({token})[ \t]*$", text, re.M)
        if len(matches) == 1:
            fields[field] = matches[0]
    for field, pattern in {
        "green_price": r"^\s*[\d,]+ kg[ \t]*\n[ \t]*\$([\d,.]+)[ \t]*$",
        "green_kg": r"^[ \t]+([\d,.]+)[ \t]+kg[ \t]*$",
        "bag_size": r"1 kg Matte Kraft Valve Coffee Bags \(per ([\d,]+)\)",
        "bag_price": r"1 kg Matte Kraft Valve Coffee Bags \(per [\d,]+\)\s+\d+ 1000s\s+£([\d,.]+)",
    }.items():
        matches = re.findall(pattern, text, re.M)
        if len(matches) == 1:
            fields[field] = matches[0]
    if "Gross Weight" in text:
        shipments = re.findall(r"^(LCR-\d+)\s+\d+ cartons\s+([\d,.]+) kg\b", text, re.M)
        if len(shipments) == 1:
            fields["shipment_invoice"], fields["gross_kg"] = shipments[0]
    return fields


@dataclass
class Source:
    path: Path
    fields: dict
    last_row: bool = False
    market_title: str = ""
    locator: str = ""


class RawSources:
    def __init__(self, data):
        self.root = Path(data).resolve()
        self.csv_rows = lru_cache(maxsize=None)(_csv_rows)
        self.sheet_rows = lru_cache(maxsize=None)(_sheet_rows)
        self.read = lru_cache(maxsize=None)(self._read)

    def supplemental_locations(self):
        locations = {}

        def add(path, locator):
            name = path.relative_to(self.root).as_posix()
            ref = hashlib.sha256(f"{name}:{locator}".encode()).hexdigest()[:20]
            locations[ref] = name, locator, None

        pdfs = [*self.root.glob("*/larkhall/loan/Alderway_Loan_Schedule_*.pdf"),
                *self.root.glob("*/larkhall/price-lists/Pressmark_Price_List_*.pdf")]
        for path in pdfs:
            try:
                if not path.resolve().is_relative_to(self.root):
                    continue
                pages = len(PdfReader(path).pages)
            except (OSError, ValueError, PdfReadError):
                continue
            for number in range(1, pages + 1):
                add(path, f"page {number}")
        for path in self.root.glob("*/larkhall/PROFILE.md"):
            if path.resolve().is_relative_to(self.root):
                try:
                    lines = path.read_text(encoding="utf-8").splitlines()
                except (OSError, UnicodeError):
                    continue
                for number, line in enumerate(lines, 1):
                    if "Wholesale to" in line and "Faster Payment or BACS" in line:
                        add(path, f"line {number}")
        return locations

    def _read(self, name, locator):
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("source file must be relative to the data pack")
        path = self.root / relative
        if not path.is_file() and relative.parts[:1] == ("data",):
            prefix = 2 if relative.parts[:2] == ("data", "pack") else 1
            path = self.root.joinpath(*relative.parts[prefix:])
        path = path.resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("source file is outside the data pack")
        suffix = path.suffix.lower()
        if suffix == ".json" and not locator:
            fields = json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)
            if not isinstance(fields, dict):
                raise ValueError("expected a JSON object for source fields")
            return Source(path, fields)
        if not locator:
            with path.open("rb") as file:
                file.read(1)
            return Source(path, {})
        if suffix == ".csv" and (match := re.fullmatch(r"row ([1-9]\d*)", locator)):
            rows = self.csv_rows(path)
            row = int(match[1])
            return Source(path, rows[row], last_row=row == max(rows), locator=locator)
        if suffix == ".xlsx":
            cell = re.fullmatch(r"(.+)!\$?[A-Z]+\$?([1-9]\d*)", locator)
            row = re.fullmatch(r"row ([1-9]\d*)", locator)
            if cell or row:
                sheet, values = self.sheet_rows(path, cell[1] if cell else None)
                number = int(cell[2] if cell else row[1])
                fields = {get_column_letter(i): value for i, value in enumerate(values[number - 1], 1)}
                title = str(values[0][0]) if cell and cell[1] == "Market" else ""
                return Source(path, fields, market_title=title, locator=f"{sheet}!{number}")
        if suffix == ".pdf" and (match := re.fullmatch(r"page ([1-9]\d*)", locator)):
            text = PdfReader(path).pages[int(match[1]) - 1].extract_text()
            fields = _pdf_fields(text)
            if path.parent.name == "loan" and path.name.startswith("Alderway_Loan_Schedule_"):
                rows = re.findall(r"^\d\d/\d\d/\d{4}[ \t]*\n(?:[ \t]*£[\d,.]+[ \t]*\n){4}"
                                  r"[ \t]*£[\d,.]+", text, re.M)
                fields["loan_rows"] = []
                for row in rows:
                    when, *amounts = row.splitlines()
                    fields["loan_rows"].append(
                        (when.strip(), *(Decimal(value.strip()[1:].replace(",", "")) for value in amounts)))
            return Source(path, fields, locator=locator)
        if suffix == ".eml" and locator == "plain-text body":
            msg = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
            body = msg.get_body(preferencelist=("plain",))
            if body is None:
                raise ValueError("no plain-text mail body")
            text = body.get_content()
            fields = {"text": text, "subject": str(msg["Subject"])}
            for field, pattern in {
                "offer_kg": r"([\d,]+) kg a month",
                "offer_terms": r"(\d+) days from invoice",
                "offer_launch": r"from (\d+ [A-Za-z]+)\.",
            }.items():
                matches = re.findall(pattern, text)
                if len(matches) == 1:
                    fields[field] = matches[0]
            return Source(path, fields, locator=locator)
        if suffix == ".txt" or suffix == ".md":
            lines = path.read_text(encoding="utf-8-sig").splitlines()
            if match := re.fullmatch(r"line ([1-9]\d*)", locator):
                return Source(path, {"text": lines[int(match[1]) - 1]}, locator=locator)
            if locator == "new lines":
                return Source(path, {}, locator=locator)
        raise ValueError(f"unsupported locator {locator!r} for {name}")
