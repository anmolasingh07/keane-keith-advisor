"""Readers: turn Larkhall's raw files into records that remember where they came from.

Every record carries `src`: {"file": <path relative to the pack>, "row": n} for CSVs
(row counts the header as row 1, like the starter kit) or {"file", "page", "line"} for PDFs.
No number in this project exists without one of these behind it.
"""
from __future__ import annotations

import csv
import datetime as dt
import email
import email.policy
import glob
import io
import os
import re
from dataclasses import dataclass, field

import pdfplumber

_HERE = os.path.dirname(__file__)
_DEFAULT = os.path.join(_HERE, "..", "data", "pack")  # the team contract: the pack lives in data/pack
if not os.path.isdir(os.path.join(_DEFAULT, "clients")):
    _DEFAULT = os.path.join(_HERE, "..", "..", "1337xcode", "alfrd-keane-keith-pack")
PACK = os.environ.get("KK_PACK", _DEFAULT)
PACK = os.path.abspath(PACK)
CLIENT = "clients/larkhall"


def rel(path: str) -> str:
    return os.path.relpath(path, PACK)


def d(s: str) -> dt.date:
    """Parse the date styles the pack uses (dd/mm/yyyy, yyyy-mm-dd, 02-Sep-26)."""
    s = s.strip()
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%b-%y", "%Y-%m-%d %H:%M:%S"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    raise ValueError(f"unknown date {s!r}")


def money(s: str) -> float:
    s = s.replace("£", "").replace("$", "").replace(",", "").strip()
    return round(float(s), 2) if s else 0.0


# --------------------------------------------------------------------------- bank

# Order matters: first match wins. (pattern, category, counterparty)
BANK_RULES = [
    (r"STRIPE PAYMENTS", "online_sales", "Stripe"),
    (r"TILLPOINT SETTLEMENT", "market_card", "TillPoint"),
    (r"CASH DEPOSIT", "market_cash", "Cash banked"),
    (r"HALFMOON COFFEE BAR", "export_sales", "Halfmoon Coffee Bar"),
    (r"LCR-\d{4}|REMITTANCE", "wholesale_receipts", None),
    (r"INTL PAY FEE", "bank_fees", "Thameside Bank"),
    (r"MERIDIAN GREEN|ALTIPLANO COFFEE|BLUEBELL COFFEE", "green_coffee", None),
    (r"MONTHLY ACCOUNT FEE", "bank_fees", "Thameside Bank"),
    (r"STOCKWELL ARCHES", "rent", "Stockwell Arches Ltd"),
    (r"ALDERWAY", "loan", "Alderway Business Finance"),
    (r"SALARY", "wages", None),
    (r"HMRC PAYE", "paye_nic", "HMRC"),
    (r"HMRC VAT", "vat", "HMRC"),
    (r"THAMESIDE CARD", "card_settlement", "Thameside Card Services"),
    (r"HARBOURSIDE", "insurance", "Harbourside Insurance"),
    (r"PRESSMARK|NORTHFOLD", "packaging", None),
    (r"DASHLINE", "couriers", "Dashline Couriers"),
    (r"VOLT & CO", "utilities", "Volt & Co"),
    (r"BREWLINE|SOUTHBANK ROASTER|MERTON HYGIENE", "equipment_upkeep", None),
    (r"KEANE & KEITH", "accountancy", "Keane & Keith"),
    (r"CASH WITHDRAWAL", "cash_withdrawn", "ATM"),
    (r"^CARD 1234", "debit_card_spend", None),
]


@dataclass
class BankLine:
    id: str
    date: dt.date
    type: str
    description: str
    amount: float  # + in, - out
    balance: float
    category: str
    counterparty: str
    ref: str | None
    src: dict = field(default_factory=dict)


def _bank_category(desc: str):
    for pat, cat, cp in BANK_RULES:
        if re.search(pat, desc):
            return cat, cp
    return "uncategorised", None


def read_bank(folder: str = f"{CLIENT}/bank") -> list[BankLine]:
    out: list[BankLine] = []
    for path in sorted(glob.glob(os.path.join(PACK, folder, "*.csv"))):
        ym = os.path.basename(path)[:7].replace("-", "")
        raw = open(path, "rb").read().decode("cp1252")
        rows = list(csv.reader(io.StringIO(raw)))
        for i, r in enumerate(rows[1:], start=2):
            if not r or not r[0].strip():
                continue
            desc = r[4].strip()
            amt = money(r[6]) - money(r[5])
            cat, cp = _bank_category(desc)
            m = re.search(r"\b(LCR-\d{4}|[A-Z]{2,3}-[\w-]*\d)\b", desc)
            ref = m.group(1) if m else None
            if cp is None:
                cp = re.sub(r"\s+(LCR-\d{4}|REMITTANCE|[A-Z]{2,3}-[\w-]*\d).*$", "", desc).replace("CARD 1234 ", "").title()
            out.append(BankLine(
                id=f"lar-bank-{ym}-{i:04d}", date=d(r[0]), type=r[1], description=desc,
                amount=round(amt, 2), balance=money(r[7]), category=cat, counterparty=cp, ref=ref,
                src={"file": rel(path), "row": i},
            ))
    return out


# --------------------------------------------------------------------------- PDFs

def pdf_lines(path: str) -> list[tuple[int, int, str]]:
    """(page, line, text) for every text line of a PDF."""
    res = []
    with pdfplumber.open(path) as pdf:
        for p, page in enumerate(pdf.pages, start=1):
            for n, line in enumerate((page.extract_text() or "").splitlines(), start=1):
                res.append((p, n, line))
    return res


LINE_RE = re.compile(
    r"^(?P<desc>.+?) (?P<qty>[\d,]+) (?P<unit>kg|box|boxes|month|lot|pack|case|unit)s? "
    r"(?P<cur>[£$])(?P<price>[\d,]+\.\d\d) (?P<vat>\d+)% [£$](?P<net>[\d,]+\.\d\d) "
    r"[£$](?P<vatamt>[\d,]+\.\d\d) [£$](?P<gross>[\d,]+\.\d\d)$"
)


@dataclass
class DocLine:
    desc: str
    qty: float
    unit: str
    price: float
    vat_rate: int
    net: float
    vat: float
    gross: float
    src: dict


@dataclass
class Doc:
    kind: str  # "sale" or "bill"
    number: str
    party: str
    date: dt.date
    due: dt.date | None
    currency: str
    total: float
    vat_total: float
    lines: list[DocLine]
    src: dict  # where the total sits
    notes: str = ""

    @property
    def terms_days(self):
        return (self.due - self.date).days if self.due else None


def _header(lines, key):
    for p, n, t in lines:
        m = re.match(rf"^{key} (.+)$", t.strip())
        if m:
            return m.group(1).strip(), {"page": p, "line": n}
    for p, n, t in lines:  # header value can sit at the end of a longer line
        m = re.search(rf"\b{key} (\S+)\s*$", t)
        if m:
            return m.group(1), {"page": p, "line": n}
    return None, None


def read_doc(path: str, kind: str) -> Doc:
    lines = pdf_lines(path)
    f = rel(path)
    number, _ = _header(lines, "Number")
    date, _ = _header(lines, "Date")
    due, _ = _header(lines, "Due Date")
    cur, _ = _header(lines, "Currency")
    if kind == "sale":
        party = next(lines[i + 1][2] for i, (_, _, t) in enumerate(lines) if t.startswith("BILL TO"))
        party = party.split(" Bank:")[0].strip()
    else:
        party = re.split(r" (TAX INVOICE|COMMERCIAL INVOICE|INVOICE|VAT INVOICE|STATEMENT|RENT DEMAND)", lines[0][2])[0].strip()
    doc_lines = []
    for p, n, t in lines:
        m = LINE_RE.match(t.strip())
        if m:
            g = m.groupdict()
            doc_lines.append(DocLine(g["desc"], money(g["qty"]), g["unit"], money(g["price"]), int(g["vat"]),
                                     money(g["net"]), money(g["vatamt"]), money(g["gross"]),
                                     {"file": f, "page": p, "line": n}))
    total, tsrc, vat_total = None, None, 0.0
    for p, n, t in lines:
        m = re.search(r"(Total Due|Total Payable|Amount Due|Total) [£$]([\d,]+\.\d\d)", t)
        if m and total is None:
            total, tsrc = money(m.group(2)), {"file": f, "page": p, "line": n}
        m = re.search(r"(?:^|\s)(?:Total )?VAT [£$]([\d,]+\.\d\d)\s*$", t.strip()) or re.search(r"Total VAT [£$]([\d,]+\.\d\d)", t)
        if m:
            vat_total = money(m.group(1))
    if total is None and doc_lines:
        total, tsrc = round(sum(l.gross for l in doc_lines), 2), doc_lines[-1].src
    return Doc(kind, number or os.path.basename(path), party, d(date), d(due) if due else None,
               {"£": "GBP", "$": "USD"}.get(cur, cur or "GBP"), total or 0.0, vat_total, doc_lines,
               tsrc or {"file": f, "page": 1, "line": 1},
               notes=" ".join(t for _, _, t in lines if "rate" in t.lower() and "HMRC" in t))


def read_docs(folder: str, kind: str) -> list[Doc]:
    docs = []
    for path in sorted(glob.glob(os.path.join(PACK, folder, "*.pdf"))):
        try:
            docs.append(read_doc(path, kind))
        except Exception as e:  # a file we can't read becomes a question, not a guess
            print(f"[reader] could not read {rel(path)}: {e}")
    return docs


# --------------------------------------------------------------------------- Stripe, till

def read_stripe_payouts(folder: str = f"{CLIENT}/stripe") -> dict[str, dict]:
    payouts: dict[str, dict] = {}
    for path in sorted(glob.glob(os.path.join(PACK, folder, "payout_reconciliation_*.csv"))):
        with open(path, encoding="utf-8") as fh:
            for i, r in enumerate(csv.DictReader(fh), start=2):
                p = payouts.setdefault(r["automatic_payout_id"], {
                    "id": r["automatic_payout_id"], "date": d(r["automatic_payout_effective_at"]),
                    "gross_sales": 0.0, "refunds": 0.0, "fees": 0.0, "net": 0.0, "charges": 0,
                    "src": {"file": rel(path), "rows": []}})
                gross, fee, net = money(r["gross"]), money(r["fee"]), money(r["net"])
                if r["reporting_category"] == "charge":
                    p["gross_sales"] += gross
                    p["charges"] += 1
                else:
                    p["refunds"] += gross
                p["fees"] += fee
                p["net"] += net
                p["src"]["rows"].append(i)
    for p in payouts.values():
        for k in ("gross_sales", "refunds", "fees", "net"):
            p[k] = round(p[k], 2)
    return payouts


def read_till(folder: str = f"{CLIENT}/till") -> list[dict]:
    rows = []
    for path in sorted(glob.glob(os.path.join(PACK, folder, "items-*.csv"))):
        with open(path, encoding="utf-8-sig") as fh:
            for i, r in enumerate(csv.DictReader(fh), start=2):
                rows.append({"date": d(r["Date"]), "category": r["Category"], "item": r["Item"],
                             "qty": float(r["Qty"] or 0), "net": money(r["Net Sales"]),
                             "src": {"file": rel(path), "row": i}})
    return rows


# --------------------------------------------------------------------------- FX and email

def hmrc_usd_rate(month: str) -> tuple[float, dict]:
    """HMRC monthly USD rate (currency units per £1) for 'YYYY-MM'."""
    path = os.path.join(PACK, "reference", "exchange_rates", f"monthly_csv_{month}.csv")
    with open(path, encoding="utf-8-sig") as fh:
        for i, r in enumerate(csv.reader(fh), start=1):
            if any(c.strip() == "USD" for c in r):
                val = next(float(c) for c in r[::-1] if re.fullmatch(r"\d+\.\d+", c.strip()))
                return val, {"file": rel(path), "row": i}
    raise KeyError(month)


def read_email(path: str) -> dict:
    with open(path, "rb") as fh:
        msg = email.message_from_binary_file(fh, policy=email.policy.default)
    body = msg.get_body(preferencelist=("plain",))
    return {"from": str(msg["From"]), "to": str(msg["To"]), "date": str(msg["Date"]),
            "subject": str(msg["Subject"]), "body": body.get_content() if body else "",
            "src": {"file": rel(path)}}


def read_emails(*folders: str) -> list[dict]:
    out = []
    for folder in folders:
        for path in sorted(glob.glob(os.path.join(PACK, folder, "*.eml"))):
            out.append(read_email(path))
    return out
