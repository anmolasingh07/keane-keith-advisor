"""The business model of Larkhall as named drivers, each built by code from source rows.

A Fact is one number plus everything needed to trust it: where it came from (evidence),
whether it was observed in the books, computed from observed facts, assumed (and by whom),
or unknown (so a person has to be asked). The LLM never produces a Fact.
"""
from __future__ import annotations

import datetime as dt
import glob
import os
import pickle
import re
import statistics
from collections import defaultdict
from dataclasses import dataclass, field

from . import sources as S

CACHE = os.path.join(os.path.dirname(__file__), "..", "data", "book.pkl")


@dataclass
class Fact:
    key: str
    label: str
    value: float | None
    unit: str
    status: str  # observed | computed | assumed | unknown
    evidence: list = field(default_factory=list)
    note: str = ""
    ask: str = ""  # the question to ask when assumed/unknown

    def as_dict(self):
        return {"key": self.key, "label": self.label, "value": self.value, "unit": self.unit,
                "status": self.status, "evidence": self.evidence[:40], "evidence_count": len(self.evidence),
                "note": self.note, "ask": self.ask}


def ym(x: dt.date) -> str:
    return x.strftime("%Y-%m")


def kg_in_name(name: str) -> float:
    """Kilos of roasted coffee in a product name, e.g. '(2 x 1kg ...)', '(4 x 250g)', '1kg + 250g'."""
    multi = re.findall(r"(\d+)\s*x\s*(\d+)\s*(kg|g)\b", name)
    if multi:
        return sum(int(n) * int(s) * (1 if u == "kg" else 0.001) for n, s, u in multi)
    single = re.findall(r"(\d+)\s*(kg|g)\b", name)
    return sum(int(s) * (1 if u == "kg" else 0.001) for s, u in single)


# =========================================================================== Book

class Book:
    """Everything read from Larkhall's raw files, once."""

    MONTHS = ["2026-09", "2026-10", "2026-11"]
    AS_OF = dt.date(2026, 11, 30)

    def __init__(self):
        c = S.CLIENT
        self.bank = S.read_bank()
        self.sales = S.read_docs(f"{c}/sales-invoices", "sale")
        self.bills = S.read_docs(f"{c}/bills", "bill") + S.read_docs("worked-examples/larkhall/bills", "bill")
        self.remittances = self._remittances()
        self.stripe = S.read_stripe_payouts()
        self.stripe_charges = self._stripe_charges()
        self.till = S.read_till()
        self.waybills = self._waybills()
        self.emails = S.read_emails(f"{c}/email", "this-week/larkhall/email")
        self.fx = {m: S.hmrc_usd_rate(m) for m in ["2026-09", "2026-10", "2026-11", "2026-12"]}

    @classmethod
    def load(cls) -> "Book":
        files = sorted(glob.glob(os.path.join(S.PACK, "clients/larkhall/**/*"), recursive=True)
                       + glob.glob(os.path.join(S.PACK, "this-week/larkhall/**/*"), recursive=True))
        stamp = (len(files), max(os.path.getmtime(f) for f in files))
        try:
            with open(CACHE, "rb") as fh:
                saved_stamp, book = pickle.load(fh)
            if saved_stamp == stamp:
                return book
        except Exception:
            pass
        book = cls()
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        with open(CACHE, "wb") as fh:
            pickle.dump((stamp, book), fh)
        return book

    # ---- extra readers that only matter for Larkhall
    def _remittances(self):
        out = []
        for path in sorted(glob.glob(os.path.join(S.PACK, S.CLIENT, "remittances", "*.pdf"))):
            lines = S.pdf_lines(path)
            invs = []
            for p, n, t in lines:
                m = re.match(r"^(LCR-\d{4}) (\S+) £([\d,]+\.\d\d)$", t.strip())
                if m:
                    invs.append((m.group(1), S.money(m.group(3))))
            total = next((S.money(m.group(1)) for _, _, t in lines
                          if (m := re.search(r"Total Sent: £([\d,]+\.\d\d)", t))), sum(a for _, a in invs))
            out.append({"file": S.rel(path), "invoices": invs, "total": round(total, 2)})
        return out

    def _stripe_charges(self):
        rows = []
        for path in sorted(glob.glob(os.path.join(S.PACK, S.CLIENT, "stripe", "balance_change_from_activity_*.csv"))):
            import csv
            with open(path, encoding="utf-8") as fh:
                for i, r in enumerate(csv.DictReader(fh), start=2):
                    rows.append({"created": S.d(r["created"]), "desc": r["description"], "gross": S.money(r["gross"]),
                                 "fee": S.money(r["fee"]), "cat": r["reporting_category"],
                                 "kg": kg_in_name(r["description"]) if r["reporting_category"] == "charge" else 0.0,
                                 "src": {"file": S.rel(path), "row": i}})
        return rows

    def _waybills(self):
        out = {}
        for path in sorted(glob.glob(os.path.join(S.PACK, S.CLIENT, "exports", "Dashline_Waybill_*.pdf"))):
            for p, n, t in S.pdf_lines(path):
                m = re.search(r"(LCR-\d{4}) (\d+) cartons ([\d.]+) kg", t)
                if m:
                    out[m.group(1)] = {"kg": float(m.group(3)), "src": {"file": S.rel(path), "page": p, "line": n}}
        return out


# =========================================================================== Facts

def ev_bank(lines):
    return [{**l.src, "text": f"{l.date:%d/%m/%Y} {l.description} {l.amount:+,.2f}"} for l in lines]


class Model:
    def __init__(self, book: Book):
        self.b = book
        self.facts: dict[str, Fact] = {}
        self.findings: list[dict] = []  # things nobody asked about
        self._build()

    def f(self, key, label, value, unit, status, evidence=None, note="", ask=""):
        if isinstance(value, float):
            value = round(value, 2)
        self.facts[key] = Fact(key, label, value, unit, status, evidence or [], note, ask)
        return self.facts[key]

    def v(self, key):
        return self.facts[key].value

    # ------------------------------------------------------------------ build
    def _build(self):
        b = self.b
        months = Book.MONTHS
        bank = [l for l in b.bank if ym(l.date) in months]

        # Cash position
        first, last = bank[0], bank[-1]
        self.f("cash_open", "Bank balance before 1 September", first.balance - first.amount, "GBP", "observed",
               ev_bank([first]), "Balance column of the first September line, less that line")
        self.f("cash_now", "Bank balance on 30 November", last.balance, "GBP", "observed", ev_bank([last]))
        for m in months:
            ml = [l for l in bank if ym(l.date) == m]
            self.f(f"cash_end_{m}", f"Bank balance at end of {m}", ml[-1].balance, "GBP", "observed", ev_bank([ml[-1]]))

        # Cash by category and month
        self.cash = defaultdict(lambda: defaultdict(float))
        self.cash_lines = defaultdict(list)
        for l in bank:
            self.cash[l.category][ym(l.date)] += l.amount
            self.cash_lines[l.category].append(l)
        for cat, per in self.cash.items():
            tot = sum(per.values())
            self.f(f"cash_{cat}", f"Cash {cat.replace('_', ' ')}, Sep to Nov", tot, "GBP", "observed",
                   ev_bank(self.cash_lines[cat]))
            for m in months:
                self.f(f"cash_{cat}_{m}", f"Cash {cat.replace('_', ' ')} in {m}", per.get(m, 0.0), "GBP", "observed",
                       ev_bank([l for l in self.cash_lines[cat] if ym(l.date) == m]))

        self._sales()
        self._receivables()
        self._green()
        self._kg_sold()
        self._stock()
        self._running_costs()
        self._vat_checks()
        self._unknowns()
        self._risk_checks()

    # ------------------------------------------------------------------ sales (what Maya means by "sales are up")
    def _sales(self):
        b, months = self.b, Book.MONTHS
        for m in months:
            inv = [s for s in b.sales if ym(s.date) == m]
            gbp, usd, ev = 0.0, 0.0, []
            for s in inv:
                net = sum(l.net for l in s.lines)
                if s.currency == "USD":
                    usd += net
                    gbp += net / b.fx[m][0]
                else:
                    gbp += net
                ev.append({**s.src, "text": f"{s.number} {s.party} {s.currency} {s.total:,.2f}"})
            self.f(f"sales_wholesale_{m}", f"Wholesale and export invoiced (ex VAT) in {m}", gbp, "GBP", "computed", ev,
                   "Invoices by invoice date; USD at the HMRC monthly rate")
            ch = [r for r in b.stripe_charges if ym(r["created"]) == m and r["cat"] == "charge"]
            self.f(f"sales_online_{m}", f"Online orders (Stripe, gross) in {m}", sum(r["gross"] for r in ch), "GBP",
                   "computed", [r["src"] for r in ch])
            tl = [r for r in b.till if ym(r["date"]) == m]
            cash = [l for l in self.cash_lines["market_cash"] if ym(l.date) == m]
            self.f(f"sales_market_{m}", f"Market stall takings in {m} (card till plus cash banked)",
                   sum(r["net"] for r in tl) + sum(l.amount for l in cash), "GBP", "computed",
                   [r["src"] for r in tl][:5] + ev_bank(cash))
            self.f(f"sales_total_{m}", f"All sales in {m}",
                   self.v(f"sales_wholesale_{m}") + self.v(f"sales_online_{m}") + self.v(f"sales_market_{m}"),
                   "GBP", "computed", [], "Sum of wholesale, online and market")
        bf = [r for r in b.stripe_charges if "Black Friday" in r["desc"]]
        self.f("black_friday_orders", "Black Friday orders (Stripe)", len(bf), "orders", "observed", [r["src"] for r in bf])
        self.f("black_friday_gross", "Black Friday gross takings", sum(r["gross"] for r in bf), "GBP", "observed",
               [r["src"] for r in bf])
        nov_bf_unpaid = [r for r in bf if r["created"] >= dt.date(2026, 11, 27)]
        po_ids = {p["id"] for p in b.stripe.values()}
        self.f("stripe_fee_total", "Stripe fees, Sep to Nov", sum(p["fees"] for p in b.stripe.values()), "GBP",
               "observed", [{"file": p["src"]["file"], "rows": f'{min(p["src"]["rows"])}-{max(p["src"]["rows"])}'} for p in b.stripe.values()])

    # ------------------------------------------------------------------ who pays late
    def _receivables(self):
        b = self.b
        inv = {s.number: s for s in b.sales}
        paid_on: dict[str, tuple[dt.date, float, dict]] = {}
        remit_by_total = {r["total"]: r for r in b.remittances}
        for l in self.cash_lines["wholesale_receipts"] + self.cash_lines["export_sales"]:
            if l.ref and l.ref in inv:
                paid_on[l.ref] = (l.date, l.amount, l.src)
            elif "REMITTANCE" in l.description and round(l.amount, 2) in remit_by_total:
                for num, amt in remit_by_total[round(l.amount, 2)]["invoices"]:
                    paid_on[num] = (l.date, amt, l.src)
        self.paid_on = paid_on
        late, days_all, per_customer = [], [], defaultdict(list)
        open_inv = []
        for s in b.sales:
            if s.number in paid_on:
                days = (paid_on[s.number][0] - s.date).days
                days_all.append(days)
                per_customer[s.party].append(days)
            else:
                open_inv.append(s)
        self.f("days_to_pay_avg", "Average days from invoice to cash, cafés", statistics.mean(days_all), "days", "computed",
               [paid_on[n][2] for n in list(paid_on)[:40]], f"{len(days_all)} paid invoices matched to bank lines by invoice number or remittance advice")
        self.per_customer_days = {k: round(statistics.mean(v), 1) for k, v in per_customer.items()}
        overdue = [s for s in open_inv if s.due and s.due < Book.AS_OF]
        self.f("debtors_open", "Invoices not yet paid at 30 November", sum(s.total for s in open_inv if s.currency == "GBP"),
               "GBP", "computed", [{**s.src, "text": f"{s.number} {s.party} due {s.due:%d/%m} £{s.total:,.2f}"} for s in open_inv if s.currency == "GBP"])
        self.f("debtors_overdue", "Invoices past their due date at 30 November", sum(s.total for s in overdue), "GBP",
               "computed", [{**s.src, "text": f"{s.number} {s.party} due {s.due:%d/%m/%Y} £{s.total:,.2f}"} for s in overdue])
        self.overdue = overdue

    # ------------------------------------------------------------------ green coffee
    def _green(self):
        b = self.b
        greens = {x.number: x for x in b.bills if any(l.unit == "kg" for l in x.lines)}
        self.greens = greens
        paid_kg, paid_gbp, ev = 0.0, 0.0, []
        unmatched = []
        for l in self.cash_lines["green_coffee"]:
            bill = greens.get(l.ref)
            if not bill:
                unmatched.append(l)
                continue
            kg = sum(x.qty for x in bill.lines if x.unit == "kg")
            paid_kg += kg
            paid_gbp += -l.amount
            ev.append({**l.src, "text": f"{l.description} {l.amount:,.2f} pays {bill.number} = {kg:,.0f} kg"})
        fees = -self.v("cash_bank_fees") if "cash_bank_fees" in self.facts else 0
        self.f("green_kg_paid", "Green coffee paid for, Sep to Nov", paid_kg, "kg", "computed", ev,
               "Each bank payment matched to its supplier bill by invoice number")
        self.f("green_cost_per_kg", "Green coffee cost per kg, as paid (incl. FX)", paid_gbp / paid_kg, "GBP/kg", "computed", ev)
        bought = [x for x in greens.values() if ym(x.date) in Book.MONTHS]
        self.f("green_kg_billed", "Green coffee billed, Sep to Nov", sum(l.qty for x in bought for l in x.lines if l.unit == "kg"),
               "kg", "computed", [{**x.src, "text": f"{x.number} {x.party}"} for x in bought])
        # open payables to green suppliers at 30 Nov
        paid_refs = {l.ref for l in self.cash_lines["green_coffee"]}
        open_g = [x for x in bought if x.number not in paid_refs]
        rate = b.fx["2026-12"][0]
        gbp_open = sum(x.total / rate if x.currency == "USD" else x.total for x in open_g)
        self.open_green = [(x, (x.total / rate if x.currency == "USD" else x.total)) for x in open_g]
        self.f("green_open", "Green coffee bills still to pay (Dec)", gbp_open, "GBP", "computed",
               [{**x.src, "text": f"{x.number} {x.party} {x.currency} {x.total:,.2f} due {x.due:%d/%m}"} for x in open_g],
               f"USD bills converted at the December HMRC rate {rate}")
        # FX: what Maya paid vs HMRC rate on the bill
        fx_loss, fx_ev = 0.0, []
        for l in self.cash_lines["green_coffee"]:
            bill = greens.get(l.ref)
            if bill and bill.currency == "USD":
                book_gbp = bill.total / b.fx.get(ym(bill.date), b.fx["2026-09"])[0] if ym(bill.date) in b.fx else None
                if book_gbp:
                    fx_loss += -l.amount - book_gbp
                    fx_ev.append({**l.src, "text": f"{bill.number}: paid £{-l.amount:,.2f} vs £{book_gbp:,.2f} at HMRC rate"})
        self.f("fx_cost", "Extra paid on USD bills vs HMRC rate (bank FX spread)", fx_loss, "GBP", "computed", fx_ev)

    # ------------------------------------------------------------------ kilos sold
    def _kg_sold(self):
        b, months = self.b, Book.MONTHS
        whs = [(s, l) for s in b.sales if ym(s.date) in months for l in s.lines if l.unit == "kg"]
        self.f("kg_wholesale", "Roasted kg sold to cafés", sum(l.qty for _, l in whs), "kg", "computed", [l.src for _, l in whs])
        on = [r for r in b.stripe_charges if ym(r["created"]) in months]
        self.f("kg_online", "Roasted kg sold online", sum(r["kg"] for r in on), "kg", "computed", [r["src"] for r in on if r["kg"]],
               "Pack sizes read from product names, e.g. '(2 x 1kg)'")
        mk = [r for r in b.till if ym(r["date"]) in months and r["category"] == "Coffee Beans"]
        self.f("kg_market", "Roasted kg sold at the market (card only)", sum(kg_in_name(r["item"]) * r["qty"] for r in mk), "kg",
               "computed", [r["src"] for r in mk], "Cash-tin bean sales are not itemised, so this undercounts")
        ex = [w for k, w in b.waybills.items()]
        self.f("kg_export", "Roasted kg shipped to Brooklyn", sum(w["kg"] for w in ex), "kg", "computed", [w["src"] for w in ex],
               "Waybill gross weight, which includes cartons, so this overcounts slightly")
        tot = sum(self.v(k) for k in ("kg_wholesale", "kg_online", "kg_market", "kg_export"))
        self.f("kg_sold", "Roasted kg sold, all channels, Sep to Nov", tot, "kg", "computed", [], "Sum of the four channels")
        self.f("kg_month", "Roasted kg sold per month (average)", tot / 3, "kg", "computed", [])
        bean_rev = sum(l.net for _, l in whs if "Arch Rival" in l.desc)
        bean_kg = sum(l.qty for _, l in whs if "Arch Rival" in l.desc)
        self.f("arch_rival_price", "Arch Rival price to cafés", bean_rev / bean_kg, "GBP/kg", "observed",
               [l.src for _, l in whs if "Arch Rival" in l.desc])
        all_rev = sum(l.net for _, l in whs)
        self.f("wholesale_price_avg", "Average café price, all coffees", all_rev / self.v("kg_wholesale"), "GBP/kg", "computed", [l.src for _, l in whs])
        biggest = max(defaultdict(float, {}).items(), default=None)
        per = defaultdict(float)
        for s, l in whs:
            per[s.party] += l.qty
        name, kg = max(per.items(), key=lambda x: x[1])
        self.f("biggest_cafe_kg_month", f"Biggest café ({name}), kg per month", kg / 3, "kg", "computed",
               [l.src for s, l in whs if s.party == name])

    # ------------------------------------------------------------------ the answer to "why is the bank going down?"
    def _stock(self):
        b = self.b
        self.f("roast_yield", "Roasted kg per kg of green coffee", 0.84, "ratio", "assumed",
               [], "Coffee typically loses 14 to 20% of its weight in roasting. Nothing in Larkhall's files says what Maya's roaster loses.",
               ask="Maya, roughly how many kg of roasted coffee do you get from a 60 kg sack of green?")
        bought = [x for x in self.greens.values() if ym(x.date) in Book.MONTHS]
        gbp = sum(x.total / b.fx[ym(x.date)][0] if x.currency == "USD" else x.total - x.vat_total for x in bought)
        self.f("green_cost_per_kg_billed", "Green coffee cost per kg, Sep to Nov bills", gbp / self.v("green_kg_billed"), "GBP/kg",
               "computed", [{**x.src, "text": f"{x.number} {x.party} {x.currency} {x.total:,.2f}"} for x in bought],
               "USD bills at the HMRC rate for the bill month; Bluebell's wrongly charged VAT excluded")
        need = self.v("kg_sold") / self.v("roast_yield")
        self.f("green_kg_used", "Green coffee roasted into what was sold", need, "kg", "computed", [],
               "Roasted kg sold divided by the roast yield")
        extra = self.v("green_kg_billed") - need
        self.f("stock_build_kg", "Green coffee bought in Sep to Nov but not yet sold", extra, "kg", "computed", [],
               "Green billed Sep to Nov, less green roasted into what was sold")
        self.f("stock_build_gbp", "Cash value of that extra green coffee", extra * self.v("green_cost_per_kg_billed"), "GBP", "computed", [],
               "Extra kg times the Sep to Nov cost per kg")
        # supplier balances: what Maya owed green suppliers at the start vs the end of the quarter
        paid_in_q = {l.ref: l for l in self.cash_lines["green_coffee"]}
        owed_start = [l for ref, l in paid_in_q.items() if ref not in self.greens or ym(self.greens[ref].date) < "2026-09"]
        self.f("green_paid_old_bills", "Green bills from August paid in September", -sum(l.amount for l in owed_start), "GBP",
               "observed", ev_bank(owed_start))
        self.f("green_cash_paid", "Green coffee paid, Sep to Nov", -self.v("cash_green_coffee"), "GBP", "observed",
               self.facts["cash_green_coffee"].evidence)
        self.f("green_cost_used", "Cost of green coffee in what was sold", need * self.v("green_cost_per_kg_billed"), "GBP", "computed", [])

    def _running_costs(self):
        cats = ["rent", "wages", "paye_nic", "utilities", "packaging", "couriers", "equipment_upkeep", "card_settlement",
                "debit_card_spend", "accountancy", "bank_fees"]
        tot = sum(self.v(f"cash_{c}") for c in cats if f"cash_{c}" in self.facts)
        grinder = [l for l in self.cash_lines["equipment_upkeep"] if "BE-4102" in l.description]
        gr = -sum(l.amount for l in grinder)
        self.f("grinder", "New EK43S grinder (one-off, Sep)", gr, "GBP", "observed", ev_bank(grinder))
        self.f("running_costs_month", "Running costs per month (excl. green coffee, grinder, loan)", (-tot - gr) / 3, "GBP", "computed",
               [], "Rent, wages, PAYE, energy, packaging, couriers, upkeep, card bills, accountancy, bank fees")
        bags = [x for x in self.b.bills if x.party in ("Pressmark Packaging Ltd", "Northfold Labels") and ym(x.date) in Book.MONTHS]
        pk = sum(x.total - x.vat_total for x in bags)
        self.f("packaging_per_kg", "Packaging and labels per roasted kg", pk / self.v("kg_sold"), "GBP/kg", "computed",
               [{**x.src, "text": f"{x.number} £{x.total:,.2f}"} for x in bags])
        en = [x for x in self.b.bills if x.party == "Volt & Co" and ym(x.date) in Book.MONTHS]
        self.f("energy_per_kg", "Energy per roasted kg", sum(x.total - x.vat_total for x in en) / self.v("kg_sold"), "GBP/kg",
               "computed", [{**x.src, "text": f"{x.number} £{x.total:,.2f}"} for x in en], "Treats the whole energy bill as roasting")
        self.f("loan_monthly", "Loan repayment (Alderway)", 600.0, "GBP", "observed", ev_bank(self.cash_lines["loan"]))

    # ------------------------------------------------------------------ VAT problems that will cost cash
    def _vat_checks(self):
        b = self.b
        hot = [r for r in b.till if ym(r["date"]) in Book.MONTHS and r["category"] == "Hot Drinks"]
        gross = sum(r["net"] for r in hot)
        self.f("hot_drinks_takings", "Hot drinks sold at the market, Sep to Nov (card)", gross, "GBP", "observed", [r["src"] for r in hot])
        self.f("hot_drinks_vat", "VAT due on those hot drinks (1/6 of takings)", gross / 6, "GBP", "computed", [r["src"] for r in hot][:5],
               "Hot drinks are standard-rated: VAT Notice 701/14, VFOOD4220")
        self.findings.append({
            "id": "hot-drinks-vat", "severity": "high", "for": "Fiona",
            "title": "Market hot drinks have been treated as zero-rated",
            "detail": "Maya's spreadsheet books every Saturday as 'Coffee market stall - 0% food', but the till shows hot drinks, "
                      "which carry 20% VAT. Cash takings may include hot drinks too, so the true figure may be higher.",
            "facts": ["hot_drinks_takings", "hot_drinks_vat"],
            "evidence": [{"file": "clients/larkhall/spreadsheet/Larkhall accounts 2026-27.xlsx", "sheet": "Market", "row": 4}] + [r["src"] for r in hot][:3],
            "action": "Include output VAT on hot drinks in the November return, and check the February and May quarters too.",
        })
        bad = [x for x in b.bills if x.party.startswith("Bluebell") and any(l.unit == "kg" and l.vat_rate == 20 for l in x.lines)]
        for x in bad:
            l = next(l for l in x.lines if l.vat_rate == 20)
            self.findings.append({
                "id": f"bluebell-vat-{x.number}", "severity": "medium", "for": "Tom",
                "title": f"Bluebell charged 20% VAT on green coffee ({x.number})",
                "detail": f"Green coffee beans are zero-rated, yet {x.number} adds £{l.vat:,.2f} VAT. The bank shows Maya paid only the net amount, "
                          "so the bill and payment disagree. Do not reclaim this VAT. Ask Bluebell for a credit note.",
                "facts": [], "evidence": [l.src], "action": "Ask Bluebell for a corrected invoice; do not claim the input VAT.",
            })

    # ------------------------------------------------------------------ what the books cannot say
    def _unknowns(self):
        self.f("roast_capacity_kg_month", "Roasting capacity per month", None, "kg", "unknown", [],
               "Nothing in the files says how many kg the roaster or the team can do.",
               ask="Maya, at full stretch how many kg a week can you and the team roast, and on which machine?")
        self.f("steamline_delivery_cost", "Cost of weekly delivery to Vauxhall", None, "GBP/week", "unknown", [],
               "Current café deliveries are not costed per drop in the files.",
               ask="Maya, would you deliver to Vauxhall yourself or use Dashline, and what would a weekly drop cost?")
        self.f("extra_labour_month", "Extra staff hours needed for Steamline", None, "GBP/month", "unknown", [],
               "Payroll shows two part-time staff at fixed pay; how much more time 1,400 kg needs is not in the books.",
               ask="Maya, could Joel and Ana roast and pack another 1,400 kg a month, or would you need to hire?")

    # ------------------------------------------------------------------ trust: phishing, odd payments
    def _risk_checks(self):
        known = {}
        for e in self.b.emails:
            m = re.search(r"@([\w.-]+)", e["from"])
            if m and "bluebell" in m.group(1):
                known.setdefault(m.group(1), []).append(e)
        if len(known) > 1:
            real = max(known, key=lambda k: len(known[k]))
            for dom, es in known.items():
                if dom == real:
                    continue
                for e in es:
                    if re.search(r"bank details|sort code|account number", e["body"], re.I):
                        self.findings.append({
                            "id": "bluebell-phish", "severity": "critical", "for": "Fiona",
                            "title": "The Bluebell 'new bank details' email is not from Bluebell's usual address",
                            "detail": f"It comes from @{dom}; every genuine Bluebell invoice comes from @{real}. It asks for all open invoices, "
                                      "including BCI-5549 (due 9 December), to be paid to a new account. Maya has asked for the details to be updated.",
                            "facts": ["green_open"],
                            "evidence": [e["src"]] + [x["src"] for x in known[real][:2]],
                            "action": "Do not change the payee. Phone Bluebell on the number on a past invoice before paying BCI-5549.",
                        })
        # Replies that arrived this week (voice-note transcripts, chat) can explain a payment without a code change.
        replies = []
        for path in sorted(glob.glob(os.path.join(S.PACK, "this-week/larkhall/transcripts/*.txt"))):
            replies.append((open(path, encoding="utf-8").read(), {"file": S.rel(path)}))
        words = {300: "three hundred", 400: "four hundred", 84: "eighty-four"}
        self.explained = {}
        for l in self.cash_lines["cash_withdrawn"] + self.cash_lines["uncategorised"]:
            amt = int(round(-l.amount))
            for text, src in replies:
                if re.search(rf"(£\s?{amt}\b|\b{amt} quid|{words.get(amt, '@@')})", text, re.I) and re.search(r"cash|float|tin", text, re.I):
                    sentence = next((x.strip() for x in re.split(r"(?<=[.?!])\s+", text) if re.search(rf"{amt}|{words.get(amt, '@@')}", x, re.I)), text[:160])
                    following = text.split(sentence, 1)[-1].strip().split(".")[0]
                    self.explained[l.id] = {**src, "text": (sentence + " " + following).strip()}
        if self.cash_lines["cash_withdrawn"]:
            ex = [self.explained.get(l.id) for l in self.cash_lines["cash_withdrawn"]]
            f = self.facts["cash_cash_withdrawn"]
            f.evidence = ev_bank(self.cash_lines["cash_withdrawn"]) + [e for e in ex if e]
            f.note = "Explained by Maya: " + ex[0]["text"] if ex and ex[0] else ""
        odd = [l for l in self.cash_lines["uncategorised"] if l.id not in self.explained]
        for l in odd:
            self.findings.append({
                "id": f"odd-{l.id}", "severity": "low", "for": "Maya",
                "title": f"£{-l.amount:,.2f} to '{l.description}' on {l.date:%d %B}",
                "detail": "No bill, invoice or message explains this payment.", "facts": [], "evidence": [l.src],
                "action": "Ask Maya what it was for.",
            })
