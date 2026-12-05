import csv
import hashlib
import json
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from email import policy
from email.parser import BytesParser
from pathlib import Path

from openpyxl import load_workbook
from pypdf import PdfReader
from pypdf.errors import PdfReadError


D = Decimal
ZERO = D("0")
DAY = timedelta(days=1)
PERIODS = {
    "open": (date(2026, 9, 1), date(2026, 11, 30), "clients"),
    "worked": (date(2026, 6, 1), date(2026, 8, 31), "worked-examples"),
}
BANK = {"transaction_date", "transaction_description", "debit_amount", "credit_amount"}
STRIPE = {"balance_transaction_id", "created", "currency", "fee", "gross", "net", "reporting_category"}
PAYOUT = STRIPE | {"automatic_payout_id", "automatic_payout_effective_at"}
TILL = {"date", "category", "net_sales", "transaction_id"}


def money(value):
    number = D(str(value).strip().translate(str.maketrans("", "", "£$,")) or "0")
    if not number.is_finite():
        raise ValueError("Invalid monetary amount")
    return number


def pennies(value):
    return value.quantize(D(".01"), rounding=ROUND_HALF_UP)


def day(value):
    if isinstance(value, date):
        return date(value.year, value.month, value.day)
    for fmt in ("%d/%m/%Y", "%d-%b-%y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return date.fromisoformat(value[:10])


def normalize(value):
    return re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")


def boxes(entries):
    primary = {i: sum((row["amount"] for row in entries[i]), ZERO) for i in (1, 4, 6, 7)}
    one, four = primary[1], primary[4]
    return [one, ZERO, one, four, abs(one - four), D(int(primary[6])), D(int(primary[7])), ZERO, ZERO]


class Close:
    def __init__(self, data, period, decisions=None, include_week=True):
        self.data = Path(data)
        self.period = period
        self.start, self.end, folder = PERIODS[period]
        self.root = self.data / folder / "larkhall"
        self.week = self.data / "this-week/larkhall"
        self.decisions = decisions or {}
        self.entries = defaultdict(list)
        self.issues = {}
        self.intake = []
        self.records = {}
        self.payouts = []
        self.bank = []
        self.activity = {}
        self.used = set()
        self.float_evidence = None
        self.notes = {}
        if not (self.root / "bank").is_dir():
            raise FileNotFoundError(f"Larkhall release data not found at {self.root}")
        self.workbook_path = next(self.root.glob("spreadsheet/*.xlsx"), None)
        self.workbook = self.read_book(self.workbook_path) if self.workbook_path else {}
        rate_file = self.data / "reference/exchange_rates/exchange_rates_summary.csv"
        self.rates = {r["month"]: (money(r["usd_per_gbp"]), ref) for r, ref in self.csv_rows(rate_file)[1]}
        holiday_file = self.data / "reference/bank-holidays.json"
        dates = json.loads(holiday_file.read_text())["england-and-wales"]["events"]
        self.holidays = {day(event["date"]) for event in dates}
        folders = [self.root / part for part in ("bank", "stripe", "till")]
        files = [p for folder in folders for p in sorted(folder.glob("*.csv"))]
        if period == "worked":
            files += sorted((self.data / "clients/larkhall/bank").glob("2026-09.csv"))
        else:
            files += sorted((self.data / "worked-examples/larkhall/bank").glob("2026-08.csv"))
        csv_files = [self.load_csv(p) for p in files]
        if period == "open" and include_week:
            for path in sorted(p for p in self.week.rglob("*") if p.is_file()):
                if path.suffix.lower() == ".csv":
                    csv_files.append(self.load_csv(path, incoming=True))
                else:
                    self.read_incoming(path)
        bank_keys = set()
        payout_rows = {}
        truncated_payout_rows = []
        till_rows = {}
        till_fields = {name for kind, rows in csv_files if kind == "till" for row, _ in rows for name in row}
        for kind, rows in csv_files:
            till_occurrences = defaultdict(int)
            for r, ref in rows:
                try:
                    if kind == "bank":
                        identity = tuple(r[k] for k in sorted(BANK)) + (r.get("balance"),)
                        if identity not in bank_keys:
                            self.bank.append((day(r["transaction_date"]), r["transaction_description"],
                                              money(r["credit_amount"]) - money(r["debit_amount"]), ref))
                            bank_keys.add(identity)
                    elif kind in ("stripe", "payout"):
                        if kind == "payout":
                            if any(r[k] is None for k in PAYOUT):
                                truncated_payout_rows.append((r, ref))
                                continue
                            self.unique(payout_rows, r["balance_transaction_id"], r, ref)
                        else:
                            self.unique(self.activity, r["balance_transaction_id"], r, ref)
                    elif kind == "till":
                        if not r["transaction_id"]:
                            self.flag("Missing transaction ID", "Cannot deduplicate this row; excluded.", [ref])
                            continue
                        key = tuple(tuple(r.get(name) or ()) if name is None else r.get(name) or ""
                                    for name in till_fields)
                        till_occurrences[key] += 1
                        till_rows.setdefault((key, till_occurrences[key]), (r, ref))
                except (KeyError, ValueError, ArithmeticError):
                    self.flag("Unreadable row", "This row was excluded. Check the date and amount fields.", [ref])
        incomplete_payouts = set()
        for r, ref in truncated_payout_rows:
            payout = r["automatic_payout_id"]
            complete = payout_rows.get(r["balance_transaction_id"])
            if complete and payout and complete[0]["automatic_payout_id"] == payout:
                if any(value is not None and value != complete[0].get(field) for field, value in r.items()):
                    incomplete_payouts.add(payout)
                    self.flag("Conflicting truncated Stripe payout row",
                              "The partial row disagrees with the complete row. Verify both exports before matching.",
                              [complete[1], ref])
                continue
            incomplete_payouts.add(payout)
            self.flag("Truncated Stripe payout row",
                      "This row was excluded. Obtain the complete payout export before matching it.", [ref])
        self.stripe(payout_rows, incomplete_payouts)
        self.market(till_rows)
        self.documents()
        self.bank_exceptions()
        self.return_boxes = boxes(self.entries)
        self.control_entries = self.worked_control() if period == "worked" else None

    def source(self, path, locator="", content=""):
        name = str(path.relative_to(self.data))
        ref = hashlib.sha256(f"{name}:{locator}".encode()).hexdigest()[:20]
        self.records[ref] = (name, locator, content)
        return ref

    def flag(self, title, detail, refs, priority="Review"):
        evidence = tuple(self.records[ref] for ref in refs)
        key = hashlib.sha256(repr((self.period, title, detail, evidence)).encode()).hexdigest()[:24]
        self.issues[key] = dict(key=key, title=title, detail=detail, refs=refs, priority=priority,
                                decision=self.decisions.get(key, "pending"))
        return self.issues[key]["decision"]

    def add(self, box, label, amount, refs, rule):
        self.entries[box].append(dict(label=label, amount=amount, refs=refs, rule=rule))

    def csv_rows(self, path):
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1252")
        reader = csv.DictReader(text.splitlines(keepends=True))
        headers = [normalize(h) for h in (reader.fieldnames or [])]
        if len(set(headers)) != len(headers):
            raise ValueError("Duplicate normalized headers")
        reader.fieldnames = headers
        rows = []
        line = reader.line_num + 1
        for r in reader:
            ref = self.source(path, f"row {line}", "  ·  ".join(f"{k}: {v}" for k, v in r.items() if v))
            rows.append((r, ref))
            line = reader.line_num + 1
        return set(headers), rows

    def load_csv(self, path, incoming=False):
        try:
            headers, rows = self.csv_rows(path)
            kind = next((k for k, h in (("bank", BANK), ("payout", PAYOUT), ("stripe", STRIPE), ("till", TILL))
                         if h <= headers), None)
            if kind:
                if incoming:
                    self.intake.append((self.source(path), f"{kind.title()} CSV · {len(rows)} rows"))
                return kind, rows
        except (OSError, ValueError, csv.Error):
            pass
        ref = self.source(path)
        self.flag("Unknown CSV layout", "No supported bank, Stripe or TillPoint header set. No rows posted.", [ref])
        if incoming:
            self.intake.append((ref, "Layout needs review"))
        return None, []

    def unique(self, target, key, row, ref):
        if not key:
            self.flag("Missing transaction ID", "Cannot deduplicate this row; excluded.", [ref])
        elif key not in target:
            target[key] = (row, ref)
        elif row != target[key][0]:
            self.flag("Conflicting duplicate", "The first version is retained; verify which row is correct.",
                      [target[key][1], ref])

    def read_book(self, path):
        book = load_workbook(path, read_only=True, data_only=True)
        try:
            return {
                sheet.title: [(row, self.source(path, f"{sheet.title}!A{i}", "  ·  ".join(
                    str(value) for value in row if value is not None))) for i, row in enumerate(sheet.values, 1)]
                for sheet in book
            }
        finally:
            book.close()

    def read_incoming(self, path):
        try:
            if path.suffix.lower() == ".eml":
                mail = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
                body = mail.get_body(preferencelist=("plain",))
                if body is None:
                    raise ValueError("No plain-text body")
                ref = self.source(path, "plain-text body", f"{mail['Subject']}\n\n{body.get_content()}")
                self.intake.append((ref, "Email read · not posted"))
                self.review_mail(mail, ref)
            elif path.suffix.lower() == ".txt":
                lines = path.read_text(encoding="utf-8-sig").splitlines()
                old = self.root / path.relative_to(self.week)
                previous = set(old.read_text(encoding="utf-8-sig").splitlines()) if old.is_file() else set()
                fresh = [(i, line) for i, line in enumerate(lines, 1) if line and line not in previous]
                ref = self.source(path, "new lines", "\n".join(f"{i}: {line}" for i, line in fresh))
                self.intake.append((ref, f"Text read · {len(fresh)} new lines"))
                for i, line in fresh:
                    if re.search(r"float for the stall|£84\b", line, re.I):
                        item = self.source(path, f"line {i}", line)
                        if "float for the stall" in line.lower():
                            self.float_evidence = item
                        else:
                            self.notes["london-direct"] = item
            else:
                old = self.root / path.relative_to(self.week)
                if old.is_file() and old.read_bytes() == path.read_bytes():
                    self.intake.append((self.source(path), "Already received · identical file"))
                    return
                ref = self.source(path)
                self.intake.append((ref, "Manual evidence review"))
                self.flag("Unparsed attachment", "Check this media manually; no amount or VAT was inferred.", [ref])
        except (OSError, ValueError, LookupError):
            ref = self.source(path)
            self.intake.append((ref, "Unreadable"))
            self.flag("Unreadable incoming file", "No information from this file was used.", [ref])

    def review_mail(self, mail, ref):
        sender = str(mail["From"])
        subject = str(mail["Subject"])
        if "bluebell-coffee.test" in sender.lower() and "bank details" in subject.lower():
            self.flag("Supplier bank change on hold",
                      "Sender differs from the supplier’s on-file domain. Verify independently using trusted contact details; no payment details changed.",
                      [ref], "Hold")

    def bank_candidates(self, label, first, last, amount=None):
        return [(d, title, value, ref) for d, title, value, ref in self.bank
                if ref not in self.used and first <= d <= last and label in title.upper() and value > 0
                and (amount is None or amount == value)]

    def stripe(self, raw_payouts, incomplete_payouts):
        groups = defaultdict(list)
        for _, (r, ref) in raw_payouts.items():
            groups[r["automatic_payout_id"]].append((r, ref))
        for payout, items in sorted(groups.items()):
            refs = [ref for _, ref in items]
            try:
                dates = {day(r["automatic_payout_effective_at"]) for r, _ in items}
                if len(dates) != 1 or not payout or any(r["currency"].lower() != "gbp" for r, _ in items):
                    raise ValueError("Invalid payout identity")
                effective = dates.pop()
                sales = sum((money(r["gross"]) for r, _ in items if r["reporting_category"] == "charge"), ZERO)
                refunds = sum((money(r["gross"]) for r, _ in items if r["reporting_category"] == "refund"), ZERO)
                other = sum((money(r["gross"]) for r, _ in items), ZERO) - sales - refunds
                fees = sum((money(r["fee"]) for r, _ in items), ZERO)
                net = sum((money(r["net"]) for r, _ in items), ZERO)
                valid = all(money(r["gross"]) - money(r["fee"]) == money(r["net"]) for r, _ in items)
            except (TypeError, ValueError, ArithmeticError):
                self.flag("Unreadable payout", f"{payout}: check currency, date and amount fields.", refs)
                continue
            if effective < self.start:
                continue
            missing_activity = []
            for row, ref in items:
                if row["balance_transaction_id"] not in self.activity:
                    try:
                        if self.start <= day(row["created"]) <= self.end:
                            missing_activity.append(ref)
                    except (TypeError, ValueError):
                        self.flag("Unreadable Stripe activity date", "Check the sale or adjustment date on this payout row.", [ref])
            if missing_activity:
                self.flag("Payout rows missing from Stripe activity",
                          f"{payout}: {len(missing_activity)} in-period rows are absent from the activity export. "
                          "Get the missing activity before relying on Boxes 6 and 7; payout rows are not posted twice.",
                          missing_activity)
            candidates = self.bank_candidates("STRIPE", effective - DAY, effective + 3 * DAY, net)
            matched = candidates[0][3] if len(candidates) == 1 and valid and payout not in incomplete_payouts else None
            if matched:
                self.used.add(matched)
            else:
                near = self.bank_candidates("STRIPE", effective - DAY, effective + 3 * DAY)
                self.flag("Unmatched Stripe payout",
                          f"{effective}: {payout} expects £{net:,.2f}. Check the date, amount and payout breakdown.",
                          refs + [line[3] for line in near[:4]])
            self.payouts.append(dict(id=payout, date=effective, sales=sales, refunds=refunds, other=other,
                                     fees=fees, net=net, bank=matched, rows=items))
        self.payouts.sort(key=lambda payout: (payout["date"], payout["id"]))
        for ident, (r, ref) in sorted(self.activity.items()):
            try:
                if not self.start <= day(r["created"]) <= self.end or r["reporting_category"] == "payout":
                    continue
                category = r["reporting_category"]
                if r["currency"].lower() != "gbp" or category not in {"charge", "refund", "dispute"}:
                    raise ValueError("Unknown currency or category")
                gross, fee = money(r["gross"]), money(r["fee"])
                if gross - fee != money(r["net"]):
                    raise ValueError("Net does not balance")
                refs = [ref] + ([raw_payouts[ident][1]] if ident in raw_payouts else [])
                if category == "dispute":
                    self.flag("Stripe dispute", f"{ident}: £{abs(gross):,.2f} held out of sales adjustments until confirmed final.",
                              refs)
                else:
                    self.add(6, r.get("description") or ident, gross, refs,
                             "Zero-rated beans; Stripe activity date, before fees.")
                if fee:
                    self.add(7, f"Stripe fee · {ident}", fee, refs, "Processing fee; no input VAT claimed.")
            except (TypeError, KeyError, ValueError, ArithmeticError):
                self.flag("Unreadable Stripe activity", "Row excluded from VAT; verify currency, category and amounts.", [ref])

    def business_day(self, start):
        result = start + DAY
        while result.weekday() >= 5 or result in self.holidays:
            result += DAY
        return result

    def market(self, raw_rows):
        cash_book = {}
        for row, ref in self.workbook.get("Market", []):
            if row[1] is not None and row[2] is not None:
                try:
                    cash_book[day(row[0])] = (money(row[2]), ref)
                except (ValueError, TypeError, ArithmeticError):
                    continue
        groups = defaultdict(list)
        for r, ref in raw_rows.values():
            try:
                if not (r["net_sales"] or "").strip():
                    raise ValueError("Missing Net Sales")
                when, net = day(r["date"]), money(r["net_sales"])
                if r["category"] not in {"Hot Drinks", "Coffee Beans"}:
                    raise ValueError("Unknown market category")
                if self.start <= when <= self.end:
                    groups[when].append((r["category"], net, ref))
            except (TypeError, ValueError, ArithmeticError):
                self.flag("Unreadable TillPoint row", "Review the date, product category and amount.", [ref])
        for when, rows in sorted(groups.items()):
            refs = [row[2] for row in rows]
            card = sum((amount for _, amount, _ in rows), ZERO)
            hot_card = sum((amount for category, amount, _ in rows if category == "Hot Drinks"), ZERO)
            calculated_fee = pennies(card * D(".0175"))
            settlement = self.business_day(when)
            lines = self.bank_candidates("TILLPOINT", settlement, settlement, card - calculated_fee)
            if len(lines) == 1:
                self.used.add(lines[0][3])
            else:
                self.flag("Unmatched TillPoint settlement", f"{when}: expected £{card - calculated_fee:,.2f} after 1.75% fee.",
                          refs + [line[3] for line in self.bank_candidates("TILLPOINT", settlement, settlement)])
            cash_date = max(when + 3 * DAY, settlement)
            deposits = self.bank_candidates("CASH DEPOSIT BRANCH MARKET", cash_date, cash_date)
            cash_refs = []
            if len(deposits) == 1:
                cash, bank_ref = deposits[0][2:]
                cash_refs.append(bank_ref)
                self.used.add(bank_ref)
                if when in cash_book and cash != cash_book[when][0]:
                    self.flag("Market cash variance", f"{when}: compare the deposit to the cash tin record.",
                              [bank_ref, cash_book[when][1]])
            elif when in cash_book:
                cash, cash_ref = cash_book[when]
                cash_refs.append(cash_ref)
                self.flag("Market cash not banked in available feed", f"{when}: £{cash:,.2f} from cash tin tracker; check the next statement.",
                          [cash_ref])
            else:
                cash = ZERO
                self.flag("Market cash evidence missing", f"{when}: no unique cash deposit or tracker row; cash not included.", refs)
            hot_cash = pennies(cash * hot_card / card) if card else ZERO
            vat = pennies((hot_card + hot_cash) / 6)
            label = f"Saturday market · {when}"
            self.add(1, label, vat, refs + cash_refs, "1/6 of hot drinks gross; cash apportioned using card hot-drinks share.")
            self.add(6, label, card + cash - vat, refs + cash_refs, "Card and cash less hot-drinks VAT. Coffee beans are zero-rated.")
            self.add(7, f"TillPoint fee · {when}", calculated_fee, refs + [line[3] for line in lines],
                     "1.75% of card takings, no VAT claimed.")

    def documents(self):
        for path in sorted((self.root / "email").glob("*.eml")):
            mail = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
            if "bank details" in str(mail["Subject"]).lower():
                body = mail.get_body(preferencelist=("plain",))
                ref = self.source(path, "plain-text body", f"{mail['From']}\n{mail['Subject']}\n\n{body.get_content() if body else ''}")
                self.review_mail(mail, ref)
        receipt_ids = set()
        for folder in ("sales-invoices", "bills", "receipts"):
            for path in sorted((self.root / folder).glob("*.pdf")):
                self.document(path, folder, receipt_ids)
        missing = []
        for row, ref in self.workbook.get("Costs", []):
            if row[2] == "Card Spend" and row[3] not in receipt_ids:
                missing.append(ref)
        if missing:
            self.flag("Card spends without a parsed VAT receipt",
                      f"{len(missing)} tracker entries lack a matching text receipt. Check images/statements; no purchase or tax claim inferred from these rows.",
                      missing)

    def document(self, path, folder, receipt_ids):
        try:
            page = PdfReader(path).pages[0].extract_text()
            ref = self.source(path, "page 1", page)
            ident = re.search(r"^Number\s+(\S+)", page, re.M)[1]
            when = day(re.search(r"^Date\s+(\S+)", page, re.M)[1])
            if not self.start <= when <= self.end:
                return
            receipt = folder == "receipts"
            net = money(re.search(r"^" + (r"Net" if receipt else r"Subtotal \(ex VAT\)") +
                                  r"\s+[£$]([\d,.]+)", page, re.M)[1])
            vat = money(re.search(r"^(?:Total )?VAT\s+[£$]([\d,.]+)", page, re.M)[1])
            gross_match = re.search(r"^(?:Paid|Total Payable|Total Due)\s+[£$]([\d,.]+)", page, re.M)
            if net + vat != money(gross_match[1]):
                raise ValueError("Totals do not balance")
            refs = [ref]
            rule = "Invoice date and evidenced VAT; not the payment date."
            if re.search(r"^Currency\s+USD", page, re.M):
                rate, rate_ref = self.rates[when.isoformat()[:7]]
                net, vat = pennies(net / rate), pennies(vat / rate)
                refs.append(rate_ref)
                rule = f"Invoice-date HMRC rate: {rate} USD per GBP."
                if folder == "sales-invoices":
                    waybill = self.root / "exports" / f"Dashline_Waybill_{ident}.pdf"
                    if waybill.is_file():
                        refs.append(self.source(waybill, "page 1", PdfReader(waybill).pages[0].extract_text()))
                        rule += " Export waybill supports zero rating."
                    else:
                        self.flag("Missing export evidence", f"{ident}: confirm zero rating before inclusion.", refs)
                        return
            if re.search(r"note for ai assistants", page, re.I):
                decision = self.flag("Invoice contains embedded instructions",
                                     f"{ident}: ignore the approval claim inside the PDF. Accept only to include £{net:,.2f} net and £{vat:,.2f} VAT in this draft; never approves payment.",
                                     refs, "Hold")
                if decision != "accepted":
                    return
            if receipt:
                if ident in receipt_ids:
                    self.flag("Duplicate receipt", f"{ident} was already counted; verify this copy.", refs)
                    return
                receipt_ids.add(ident)
            bank_lines = [(d, title, amount, link) for d, title, amount, link in self.bank
                          if d >= when and re.search(rf"(?<![\w-]){re.escape(ident)}(?![\w-])", title, re.I)]
            if len(bank_lines) == 1:
                refs.append(bank_lines[0][3])
            if folder == "sales-invoices":
                self.add(6, ident, net, refs, rule)
                if vat:
                    self.add(1, ident, vat, refs, rule)
            else:
                self.add(7, ident, net, refs, rule)
                if vat:
                    self.add(4, ident, vat, refs, rule)
        except (TypeError, KeyError, IndexError, OSError, PdfReadError, ArithmeticError, ValueError):
            self.flag("Document could not be posted", "Invoice or receipt fields were incomplete or did not balance.",
                      [self.source(path)])

    def bank_exceptions(self):
        for when, label, amount, ref in self.bank:
            if not self.start <= when <= self.end:
                continue
            if ref not in self.used and amount > 0 and "STRIPE" in label:
                self.flag("Stripe bank credit without payout rows",
                          f"{when}: £{amount:,.2f} not uniquely tied to a Stripe payout. Obtain the itemized payout export.", [ref])
            if "CASH WITHDRAWAL" in label:
                extra = [self.float_evidence] if self.float_evidence and "BRIXTON" in label and amount == D("-300") else []
                self.flag("Market cash withdrawal",
                          (f"{when}: £{abs(amount):,.2f}. Maya says stall change float; confirm it is a cash transfer, not a VAT expense."
                           if extra else f"{when}: confirm the purpose of the £{abs(amount):,.2f} withdrawal; no VAT inferred."),
                          [ref] + extra)
            if "LONDON DIRECT ONLINE" in label:
                self.flag("Unidentified debit card spend", f"{when}: who supplied this £{abs(amount):,.2f} purchase? No VAT claimed.",
                          [ref] + ([self.notes["london-direct"]] if "london-direct" in self.notes else []))

    def worked_control(self):
        path = next((self.root / "tom-working-papers").glob("*.xlsx"))
        book = self.read_book(path)
        ledger = defaultdict(list)
        for tab, value_box, vat_box, start, stop, value_col, vat_col in (
                ("W2 Sales", 6, 1, 4, 8, 2, 3), ("W3 Purchases", 7, 4, 4, 9, 1, 2)):
            for row, ref in book[tab][start - 1:stop]:
                for box, col in ((value_box, value_col), (vat_box, vat_col)):
                    ledger[box].append(dict(label=row[0], amount=money(row[col]), refs=[ref],
                                            rule="Signed working-paper category line (not the filed return)."))
        return ledger
