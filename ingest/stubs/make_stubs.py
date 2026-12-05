"""Write out/stubs/{records,documents,messages}.jsonl from a handful of REAL Larkhall rows.

Stubs exist so engine/ and app/ can build before ingest merges (AGENTS.md rule 5).
Even the stubs are read by code from the pack, never typed: every value cites its file and row.

Run:  python ingest/stubs/make_stubs.py      (pack in data/pack, or set KK_PACK)
"""
from __future__ import annotations

import csv
import datetime as dt
import email
import email.policy
import io
import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACK = Path(os.environ.get("KK_PACK", ROOT / "data" / "pack"))
OUT = ROOT / "out" / "stubs"


def money(s: str) -> float:
    s = (s or "").replace("£", "").replace("$", "").replace(",", "").strip()
    return round(float(s), 2) if s else 0.0


# ------------------------------------------------------------------ records (starter transaction shape)
BANK_TYPES = [  # first match wins; mirrors the starter's types
    (r"STRIPE PAYMENTS|TILLPOINT", "payout"), (r"LCR-\d{4}|REMITTANCE|HALFMOON", "sale"),
    (r"STOCKWELL ARCHES", "rent"), (r"SALARY", "wages"), (r"HMRC", "tax"), (r"ALDERWAY", "loan"),
    (r"HARBOURSIDE", "insurance"), (r"INTL PAY FEE|ACCOUNT FEE", "fee"), (r"CASH ", "cash"),
    (r"^CARD 1234", "card_payment"), (r".", "purchase"),
]
STUB_BANK_ROWS = {"clients/larkhall/bank/2026-11.csv": [2, 6, 13, 27, 28, 57, 77]}


def records():
    out = []
    for rel, rows in STUB_BANK_ROWS.items():
        text = (PACK / rel).read_bytes().decode("cp1252")
        table = list(csv.reader(io.StringIO(text)))
        ym = Path(rel).stem.replace("-", "")
        for row in rows:
            r = table[row - 1]  # row 1 = header, as in the starter
            desc = r[4].strip()
            amt = round(money(r[6]) - money(r[5]), 2)
            typ = next(t for pat, t in BANK_TYPES if re.search(pat, desc))
            ref = re.search(r"\b(LCR-\d{4}|[A-Z]{2,3}-[\w-]*\d)\b", desc)
            out.append({
                "id": f"lar-bank-{ym}-{row:04d}", "client": "larkhall",
                "source": {"file": rel, "row": row},
                "date": dt.datetime.strptime(r[0], "%d/%m/%Y").date().isoformat(),
                "description": desc,
                "counterparty": re.sub(r"\s+(LCR-\d{4}|REMITTANCE|[A-Z]{2,3}-[\w-]*\d).*$", "", desc).title(),
                "amount": amt, "currency": "GBP", "amount_gbp": amt, "type": typ,
                "documents": [f"lar-doc-{ref.group(1)}"] if ref else [],
            })
    return out


# ------------------------------------------------------------------ documents (pack document schema)
STUB_DOCS = [
    ("clients/larkhall/sales-invoices/LCR-1223.pdf", "sales_invoice"),
    ("clients/larkhall/sales-invoices/LCR-1246.pdf", "sales_invoice"),        # USD export
    ("clients/larkhall/bills/meridian_green_coffee_MGC-2026-1014.pdf", "purchase_bill"),  # USD, paid 13/11
    ("clients/larkhall/bills/bluebell_coffee_imports_BCI-5512.pdf", "purchase_bill"),     # 20% VAT on green coffee
    ("clients/larkhall/remittances/pilgrim_coffee_house_remittance_2026-11-09.pdf", "remittance"),  # 3 invoices, 1 payment
]


def _pdf_text(path: Path) -> tuple[str, int]:
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        return "\n".join(p.extract_text() or "" for p in pdf.pages), len(pdf.pages)


def _field(text, key):
    m = re.search(rf"^{key} (\S+)", text, re.M) or re.search(rf"\b{key} (\S+)\s*$", text, re.M)
    return m.group(1) if m else None


def _date(s):
    return dt.datetime.strptime(s, "%d/%m/%Y").date().isoformat() if s else None


def documents():
    out = []
    for rel, kind in STUB_DOCS:
        text, pages = _pdf_text(PACK / rel)
        first = text.splitlines()[0]
        if kind == "remittance":
            issuer = first.split(" CORRESPONDENCE")[0]
            refs = re.findall(r"^(LCR-\d{4}) ", text, re.M)
            total = money(re.search(r"Total Sent: £([\d,]+\.\d\d)", text).group(1))
            number, cur, net, vat, due, recipient = None, "GBP", None, None, None, "Larkhall Coffee Roasters Ltd"
            date = _date(re.search(r"Date (\d\d/\d\d/\d{4})", text).group(1))
            doc_id = f"lar-doc-remit-{Path(rel).stem.split('_')[-1]}"
        else:
            number = _field(text, "Number")
            cur = _field(text, "Currency")
            date, due = _date(_field(text, "Date")), _date(_field(text, "Due Date"))
            total = money(re.search(r"(?:Total Due|Total Payable) [£$]([\d,]+\.\d\d)", text).group(1))
            vat_m = re.search(r"(?:Total VAT|\bVAT) [£$]([\d,]+\.\d\d)\s*$", text, re.M)
            vat = money(vat_m.group(1)) if vat_m else 0.0
            net = round(total - vat, 2)
            if kind == "sales_invoice":
                issuer = "Larkhall Coffee Roasters Ltd"
                recipient = text.splitlines()[[i for i, l in enumerate(text.splitlines()) if l.startswith("BILL TO")][0] + 1].split(" Bank:")[0]
            else:
                issuer = re.split(r" (TAX INVOICE|COMMERCIAL INVOICE)", first)[0]
                recipient = "Larkhall Coffee Roasters Ltd"
            refs = []
            doc_id = f"lar-doc-{number}"
        out.append({"id": doc_id, "client": "larkhall", "source": {"file": rel, "pages": pages},
                    "doc_type": kind, "number": number, "issuer": issuer, "recipient": recipient,
                    "date": date, "due_date": due, "currency": cur, "net": net, "vat": vat,
                    "total": total, "references": refs})
    return out


# ------------------------------------------------------------------ messages (pack message schema)
def messages():
    out = []
    # 1. the Steamline email Maya forwarded (this week)
    rel = "this-week/larkhall/email/2026-12-01_1830_fwd_steamline_supply.eml"
    with open(PACK / rel, "rb") as fh:
        msg = email.message_from_binary_file(fh, policy=email.policy.default)
    out.append({"id": "lar-msg-email-20261201-1830", "client": "larkhall", "channel": "email",
                "source": {"file": rel, "message_id": str(msg["Message-ID"]).strip("<>")},
                "timestamp": email.utils.parsedate_to_datetime(msg["Date"]).isoformat(),
                "sender": str(msg["From"]), "recipients": [a.strip() for a in str(msg["To"]).split(",")],
                "subject": str(msg["Subject"]), "body": msg.get_body(("plain",)).get_content().strip(),
                "attachments": [], "transcript_file": None})
    # 2. WhatsApp lines: Maya's question, and the voice note with its transcript
    rel = "this-week/larkhall/whatsapp/WhatsApp Chat - Maya Fernandes/_chat.txt"
    lines = (PACK / rel).read_text(encoding="utf-8").splitlines()
    pat = re.compile(r"^\[(\d\d/\d\d/\d{4}), (\d\d:\d\d:\d\d)\] ([^:]+): (.*)$")
    for n, line in enumerate(lines, start=1):
        m = pat.match(line.replace("\u200e", ""))
        if not m:
            continue
        d, t, who, body = m.groups()
        ts = dt.datetime.strptime(f"{d} {t}", "%d/%m/%Y %H:%M:%S").isoformat()
        att = re.findall(r"<attached: ([^>]+)>", body)
        if "Sales are up but the bank" in body or (att and att[0].endswith(".opus")):
            voice = bool(att and att[0].endswith(".opus"))
            transcript = f"this-week/larkhall/transcripts/{Path(att[0]).stem}.txt" if voice else None
            # id from the timestamp, not the line: this-week/ re-exports the same chat, so line numbers move
            out.append({"id": f"lar-msg-wa-{ts.replace('-', '').replace(':', '').replace('T', '-')}", "client": "larkhall",
                        "channel": "voice_note" if voice else "whatsapp",
                        "source": {"file": rel, "line": n}, "timestamp": ts, "sender": who,
                        "recipients": ["Fiona Keane"], "subject": None,
                        "body": (PACK / transcript).read_text(encoding="utf-8").strip() if voice else body,
                        "attachments": att, "transcript_file": transcript})
    return out


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for name, rows in (("records", records()), ("documents", documents()), ("messages", messages())):
        with open(OUT / f"{name}.jsonl", "w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        print(f"out/stubs/{name}.jsonl: {len(rows)} rows")


if __name__ == "__main__":
    main()
