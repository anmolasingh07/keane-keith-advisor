from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pdfplumber


_MONEY = re.compile(r"-?£[\d,]+\.\d{2}")


def _money_values(text: str) -> list[Decimal]:
    return [
        Decimal(match.group(0).replace("£", "").replace(",", ""))
        for match in _MONEY.finditer(text)
    ]


def _as_float(value: Decimal) -> float:
    return float(value.quantize(Decimal("0.01")))


def _iso_date(value: str) -> str:
    return datetime.strptime(value, "%d/%m/%Y").date().isoformat()


def _read_pdf(path: Path) -> tuple[list[str], list[list[str]]]:
    with pdfplumber.open(path) as pdf:
        page_lines = [(page.extract_text() or "").splitlines() for page in pdf.pages]
    return [" ".join(lines) for lines in page_lines], page_lines


def _source(pack: Path, path: Path, page: int, line: int) -> dict:
    relative_path = path.relative_to(pack).as_posix()
    return {"file": relative_path, "page": page, "line": line}


def _doc_source(pack: Path, path: Path, pages: int) -> dict:
    return {"file": path.relative_to(pack).as_posix(), "pages": pages}


def _summary_document(pack: Path, path: Path) -> tuple[dict, list[dict]]:
    page_text, page_lines = _read_pdf(path)
    text = " ".join(page_text)
    lines = page_lines[0]
    pay_date_match = re.search(r"Pay Date\s+(\d{2}/\d{2}/\d{4})", text)
    total_match = re.search(r"TOTAL NET PAY.*?£([\d,]+\.\d{2})", text)
    issuer_match = re.search(r"Software:\s*(.+?)\s+Period", text)
    employer_match = re.search(r"Employer:\s*(.+?)\s+\|", text)
    if not all((pay_date_match, total_match, issuer_match, employer_match)):
        raise ValueError(f"Could not read payroll summary fields from {path.name}")

    date_value = _iso_date(pay_date_match.group(1))
    month = date_value[:7]
    total = Decimal(total_match.group(1).replace(",", ""))
    document_id = f"lar-doc-payroll-summary-{month}"
    document = {
        "id": document_id,
        "client": path.parent.parent.name,
        "source": _doc_source(pack, path, len(page_lines)),
        "doc_type": "payroll_summary",
        "issuer": issuer_match.group(1),
        "recipient": employer_match.group(1),
        "date": date_value,
        "currency": "GBP",
        "net": _as_float(total),
        "total": _as_float(total),
        "references": [],
    }

    records = []
    for line_number, line in enumerate(lines, start=1):
        employee_match = re.match(
            r"^(.+?)\s+QQ\s+\d{2}\s+\d{2}\s+\d{2}\s+[A-Z]\s+", line
        )
        amounts = _money_values(line)
        if not employee_match or len(amounts) != 5:
            continue
        employee = employee_match.group(1).strip()
        net_pay = amounts[3]
        employee_slug = re.sub(r"[^a-z0-9]+", "-", employee.lower()).strip("-")
        records.append(
            {
                "id": f"lar-payroll-{month}-{employee_slug}",
                "client": path.parent.parent.name,
                "source": _source(pack, path, 1, line_number),
                "date": date_value,
                "description": line,
                "counterparty": employee,
                "amount": _as_float(-net_pay),
                "currency": "GBP",
                "amount_gbp": _as_float(-net_pay),
                "type": "wages",
                "documents": [document_id],
            }
        )
    if not records:
        raise ValueError(f"No employee net pay rows found in {path.name}")
    return document, records


def _payslip_document(pack: Path, path: Path) -> dict:
    page_text, _ = _read_pdf(path)
    text = " ".join(page_text)
    header_match = re.match(r"(.+?)\s+PAYSLIP", page_text[0])
    employee_match = re.search(r"Employee\s+(.+?)\s+\((EMP-\d+)\)", text)
    pay_date_match = re.search(r"Pay Date\s+(\d{2}/\d{2}/\d{4})", text)
    total_match = re.search(r"Net Pay\s+£([\d,]+\.\d{2})", text)
    if not all((header_match, employee_match, pay_date_match, total_match)):
        raise ValueError(f"Could not read payslip fields from {path.name}")

    employee, employee_id = employee_match.groups()
    date_value = _iso_date(pay_date_match.group(1))
    period = date_value[:7]
    total = Decimal(total_match.group(1).replace(",", ""))
    return {
        "id": f"lar-doc-payslip-{employee_id.lower()}-{period}",
        "client": path.parent.parent.name,
        "source": _doc_source(pack, path, len(page_text)),
        "doc_type": "payslip",
        "number": employee_id,
        "issuer": header_match.group(1),
        "recipient": employee,
        "date": date_value,
        "currency": "GBP",
        "net": _as_float(total),
        "total": _as_float(total),
        "references": [],
    }


def _loan_document_and_records(pack: Path, path: Path) -> tuple[dict, list[dict]]:
    page_text, page_lines = _read_pdf(path)
    text = " ".join(page_text)
    agreement_match = re.search(r"Agreement Ref\s+([A-Z0-9-]+)", text)
    principal_match = re.search(r"Principal:.*?\bGBP\s*([\d,]+\.\d{2})", text)
    balance_dates = re.findall(r"BALANCE\s+\d{1,2}\s+[A-Z]{3}\s+\d{4}", text)
    issuer_match = re.match(r"(.+?)\s+BUSINESS LOAN REPAYMENT", page_text[0])
    if not all((agreement_match, principal_match, balance_dates, issuer_match)):
        raise ValueError(f"Could not read loan schedule fields from {path.name}")

    agreement = agreement_match.group(1)
    as_of = max(
        datetime.strptime(value.removeprefix("BALANCE "), "%d %b %Y").date()
        for value in balance_dates
    )
    principal = Decimal(principal_match.group(1).replace(",", ""))
    document_id = f"lar-doc-{agreement}"
    document = {
        "id": document_id,
        "client": path.parent.parent.name,
        "source": _doc_source(pack, path, len(page_lines)),
        "doc_type": "schedule",
        "number": agreement,
        "issuer": issuer_match.group(1),
        "date": as_of.isoformat(),
        "currency": "GBP",
        "total": _as_float(principal),
        "references": [],
    }

    records = []
    for page_number, lines in enumerate(page_lines, start=1):
        for line_number, line in enumerate(lines, start=1):
            schedule_row = re.match(r"^\s*(\d+)\s+(\d{2}/\d{2}/\d{4})\s+", line)
            amounts = _money_values(line)
            if not schedule_row or len(amounts) != 5:
                continue
            installment, due_text = schedule_row.groups()
            due_date = date.fromisoformat(_iso_date(due_text))
            payment = amounts[1]
            records.append(
                {
                    "id": f"lar-loan-{agreement.lower()}-{int(installment):02d}",
                    "client": path.parent.parent.name,
                    "source": _source(pack, path, page_number, line_number),
                    "date": due_date.isoformat(),
                    "description": line.strip(),
                    "counterparty": issuer_match.group(1),
                    "amount": _as_float(-payment),
                    "currency": "GBP",
                    "amount_gbp": _as_float(-payment),
                    "type": "loan",
                    "status": "Booked" if due_date <= as_of else "Pending",
                    "documents": [document_id],
                }
            )
    if not records:
        raise ValueError(f"No repayment rows found in {path.name}")
    return document, records


def _other_document(pack: Path, path: Path) -> dict:
    page_text, page_lines = _read_pdf(path)
    text = " ".join(page_text)
    header = page_lines[0][0]
    issuer_match = re.match(
        r"(.+?)\s+(?:POLICY SCHEDULE|CORRESPONDENCE)$", header
    )
    if not issuer_match:
        raise ValueError(f"Could not read document issuer from {path.name}")
    issuer = issuer_match.group(1)
    references = []

    if path.parent.name == "insurance" and "Policy_Schedule" in path.name:
        date_match = re.search(
            r"Policy:\s*[A-Z0-9-]+\s+(\d{2}/\d{2}/\d{4})", text
        )
        number_match = re.search(r"Policy:\s*([A-Z0-9-]+)", text)
        total_match = re.search(r"TOTAL ANNUAL PREMIUM\s+£([\d,]+\.\d{2})", text)
        recipient_match = None
        doc_type = "schedule"
    elif path.parent.name == "insurance":
        date_match = re.search(r"Date\s+(\d{2}/\d{2}/\d{4})", text)
        number_match = re.search(r"(HBI-COM-\d{4}-\d+)", text)
        total_match = re.search(
            r"annual premium of GBP\s+([\d,]+\.\d{2})", text
        )
        recipient_match = re.search(r"TO SUBJECT\s+(.+?)\s+COMMERCIAL", text)
        doc_type = "letter"
    else:
        date_match = re.search(r"Date\s+(\d{2}/\d{2}/\d{4})", text)
        number_match = None
        recipient_match = re.search(r"Account:\s*(.+?)(?:\s+[A-Z0-9&]{2,}\b.*?)?\s+Contact:", text)
        prices = _money_values(text)
        total_match = None
        doc_type = "contract"
        references = re.findall(r"(?m)^([A-Z0-9]+(?:-[A-Z0-9]+)+)\s+", "\n".join(page_lines[0]))

    if not date_match:
        raise ValueError(f"Could not read document date from {path.name}")
    if path.parent.name == "price-lists":
        if not prices:
            raise ValueError(f"No listed prices found in {path.name}")
        total = sum(prices, Decimal("0.00"))
    else:
        if not total_match:
            raise ValueError(f"Could not read document total from {path.name}")
        total = Decimal(total_match.group(1).replace(",", ""))

    if doc_type == "letter":
        document_id = f"lar-doc-letter-{path.stem.lower().replace('_', '-')}"
    elif number_match:
        document_id = f"lar-doc-{number_match.group(1)}"
    else:
        document_id = f"lar-doc-contract-{path.stem.lower().replace('_', '-')}"
    document = {
        "id": document_id,
        "client": path.parent.parent.name,
        "source": _doc_source(pack, path, len(page_lines)),
        "doc_type": doc_type,
        "number": number_match.group(1) if number_match else None,
        "issuer": issuer,
        "recipient": recipient_match.group(1) if recipient_match else None,
        "date": _iso_date(date_match.group(1)),
        "currency": "GBP",
        "total": _as_float(total),
        "references": references,
    }
    return document


def read(pack: Path, client: str = "larkhall") -> dict:
    pack = Path(pack)
    client_root = pack / "clients" / client
    documents = []
    records = []

    for path in sorted((client_root / "payroll").glob("Payloom_Summary_*.pdf")):
        document, payroll_records = _summary_document(pack, path)
        documents.append(document)
        records.extend(payroll_records)
    documents.extend(
        _payslip_document(pack, path)
        for path in sorted((client_root / "payroll").glob("Payslip_*.pdf"))
    )

    loan_path = client_root / "loan" / "Alderway_Loan_Schedule_ABF-2024-08192.pdf"
    if loan_path.exists():
        document, loan_records = _loan_document_and_records(pack, loan_path)
        documents.append(document)
        records.extend(loan_records)

    for path in sorted((client_root / "insurance").glob("*.pdf")):
        documents.append(_other_document(pack, path))
    for path in sorted((client_root / "price-lists").glob("*.pdf")):
        documents.append(_other_document(pack, path))

    return {"records": records, "documents": documents}
