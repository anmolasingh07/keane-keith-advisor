"""Advice objects: the change, the cause, then the action. Every amount links to a Fact.

An Advice is what Fiona reviews. Nothing in it is written by a model: the narrator may only
reword `text`, and every number it writes must already be in `allowed_numbers()`.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from dataclasses import dataclass, field

from .engine import Deal, Engine, Scenario
from .model import Model


def gbp(x, dp=0):
    if x is None:
        return "?"
    s = f"£{abs(x):,.{dp}f}"
    return f"-{s}" if x < 0 else s


@dataclass
class Line:
    text: str
    amount: float | None = None
    fact: str | None = None
    evidence: list = field(default_factory=list)


@dataclass
class Advice:
    intent: str
    question: str
    headline: str
    lines: list[Line]
    assumed: list[Line]
    unknown: list[Line]
    actions: list[dict]
    for_fiona: list[dict] = field(default_factory=list)  # things Fiona should see before Maya
    data: dict = field(default_factory=dict)

    @property
    def id(self):
        return self.intent + "-" + hashlib.sha1(json.dumps(self.to_dict(False), default=str, sort_keys=True).encode()).hexdigest()[:8]

    def to_dict(self, with_id=True):
        d = {"intent": self.intent, "question": self.question, "headline": self.headline,
             "lines": [l.__dict__ for l in self.lines], "assumed": [l.__dict__ for l in self.assumed],
             "unknown": [l.__dict__ for l in self.unknown], "actions": self.actions,
             "for_fiona": self.for_fiona, "data": self.data}
        if with_id:
            d["id"] = self.id
        return d


class Advisor:
    def __init__(self, model: Model):
        self.m = model
        self.e = Engine(model)

    def L(self, text, key=None, amount=None):
        f = self.m.facts.get(key) if key else None
        return Line(text, amount if amount is not None else (f.value if f else None), key, (f.evidence[:25] if f else []))

    # ================================================================== 1. Why is the bank going down?
    def why_bank_down(self) -> Advice:
        m, v = self.m, self.m.v
        drop = v("cash_now") - v("cash_open")
        running_cats = ["rent", "wages", "paye_nic", "utilities", "packaging", "couriers", "equipment_upkeep",
                        "card_settlement", "debit_card_spend", "accountancy", "bank_fees"]
        running = sum(v(f"cash_{c}") for c in running_cats if f"cash_{c}" in m.facts) + v("grinder")
        cash_in = sum(v(f"cash_{c}") for c in ("wholesale_receipts", "online_sales", "market_card", "market_cash", "export_sales"))
        trading = cash_in + running - v("green_cost_used")
        timing = -(v("green_cash_paid") - v("green_cost_used") - v("stock_build_gbp"))
        loan = v("cash_loan")
        other = v("cash_vat") + v("cash_insurance") + v("cash_uncategorised") + v("cash_cash_withdrawn")
        parts = trading + (-v("stock_build_gbp")) + timing + (-v("grinder")) + loan + other
        assert abs(parts - drop) < 0.05, (parts, drop)  # the bridge must close to the penny
        m.f("bridge_cash_in", "Cash in from customers, Sep to Nov", cash_in, "GBP", "computed",
            sum((m.facts[f"cash_{c}"].evidence for c in ("wholesale_receipts", "online_sales", "market_card", "market_cash", "export_sales")), [])[:40])
        rl = [l for c in running_cats for l in m.cash_lines.get(c, []) if "BE-4102" not in l.description]
        m.f("bridge_running", "Running costs paid, Sep to Nov (excl. grinder)", running - v("grinder"), "GBP", "computed",
            [{**l.src, "text": f"{l.date:%d/%m} {l.description} {l.amount:,.2f}"} for l in rl])
        m.f("bridge_trading", "Cash the business made from trading", trading, "GBP", "computed", [],
            "Cash in, less running costs, less the green coffee roasted into what was sold")
        m.f("bridge_timing", "Green coffee bills: timing and price differences", timing, "GBP", "computed", [],
            "August bills paid in September, November bills not yet due, FX")
        m.f("bridge_other", "VAT, insurance, cash float and unexplained payments", other, "GBP", "computed",
            m.facts["cash_vat"].evidence + m.facts["cash_insurance"].evidence + m.facts["cash_cash_withdrawn"].evidence + m.facts["cash_uncategorised"].evidence)
        m.f("bank_drop", "Change in bank balance, 1 Sep to 30 Nov", drop, "GBP", "computed",
            m.facts["cash_open"].evidence + m.facts["cash_now"].evidence)
        sales_up = v("sales_total_2026-11") - v("sales_total_2026-09")
        m.f("sales_up", "Sales growth, September to November", sales_up, "GBP", "computed", [])
        a = Advice(
            intent="why_bank_down",
            question="Sales are up but the bank keeps going down. Why?",
            headline=(f"Your sales really are up, from {gbp(v('sales_total_2026-09'))} in September to {gbp(v('sales_total_2026-11'))} in November, "
                      f"and the business itself made about {gbp(trading)} of cash in three months. The bank still fell by {gbp(-drop)} "
                      f"because roughly {gbp(v('stock_build_gbp'))} of it is now sitting in the arch as green coffee you haven't roasted and sold yet."),
            lines=[
                self.L(f"Bank on 1 September: {gbp(v('cash_open'), 2)}", "cash_open"),
                self.L(f"Cash in from cafés, Stripe, the market and Brooklyn: {gbp(cash_in, 2)}", "bridge_cash_in"),
                self.L(f"Running costs (rent, wages, PAYE, energy, packaging, couriers, card bills): {gbp(running - v('grinder'), 2)}", "bridge_running"),
                self.L(f"Green coffee roasted into what you sold ({v('kg_sold'):,.0f} kg roasted): {gbp(-v('green_cost_used'), 2)}", "green_cost_used", -v("green_cost_used")),
                self.L(f"= Cash the business made: {gbp(trading, 2)}", "bridge_trading"),
                self.L(f"Extra green coffee bought for Christmas, not yet sold ({v('stock_build_kg'):,.0f} kg): {gbp(-v('stock_build_gbp'), 2)}", "stock_build_gbp", -v("stock_build_gbp")),
                self.L(f"August green coffee bills paid in September, less November bills not yet due: {gbp(timing, 2)}", "bridge_timing"),
                self.L(f"New EK43S grinder in September: {gbp(-v('grinder'), 2)}", "grinder", -v("grinder")),
                self.L(f"Loan repayments: {gbp(loan, 2)}", "cash_loan"),
                self.L(f"VAT for the summer quarter, a year's insurance, the {gbp(-v('cash_cash_withdrawn'))} market float"
                       + (" (Maya's voice note, 2 Dec)" if m.facts["cash_cash_withdrawn"].note else "")
                       + f" and {gbp(-v('cash_uncategorised'))} I can't explain: {gbp(other, 2)}", "bridge_other"),
                self.L(f"Bank on 30 November: {gbp(v('cash_now'), 2)}", "cash_now"),
            ],
            assumed=[self.L(f"Roasting turns 1 kg of green into {v('roast_yield')} kg roasted (typical, not measured at Larkhall)", "roast_yield")],
            unknown=[
                self.L("How much green coffee is actually in the arch. Counting the sacks would turn my estimate into a fact.", None),
                self.L(f"What the {gbp(400)} to D OKONJO on 19 October was for.", "cash_uncategorised", -400.0),
            ],
            actions=[
                {"id": "count-stock", "type": "ask_client", "text": "Ask Maya to count the green coffee sacks in the arch this week.",
                 "draft": "Could you count the green sacks in the arch (and roughly how full the open ones are)? It tells us how much of your cash is sitting in stock."},
                {"id": "chase-overdue", "type": "chase", "text": f"Chase {gbp(v('debtors_overdue'), 2)} of overdue café invoices "
                 f"({', '.join(sorted({s.party for s in m.overdue}))}).", "fact": "debtors_overdue",
                 "draft": self._chase_draft()},
                {"id": "buy-to-plan", "type": "advice", "text": "Buy green coffee to a monthly plan (about "
                 f"{v('kg_month') / v('roast_yield'):,.0f} kg a month at today's sales) until the Christmas stock is used up.",
                 "fact": "kg_month"},
            ],
        )
        a.data = {"drop": drop, "trading": trading, "stock": v("stock_build_gbp")}
        return a

    def _chase_draft(self):
        by = {}
        for s in self.m.overdue:
            by.setdefault(s.party, []).append(s)
        parts = []
        for party, invs in sorted(by.items()):
            parts.append(f"{party}: " + ", ".join(f"{s.number} ({gbp(s.total, 2)}, due {s.due:%d %b})" for s in invs))
        return "Reminder to send from Larkhall's usual invoicing email:\n" + "\n".join(parts)

    # ================================================================== 2. Speak first: what changed this month
    def what_changed(self, month="2026-11", prev="2026-10") -> Advice:
        m, v = self.m, self.m.v
        sales_d = v(f"sales_total_{month}") - v(f"sales_total_{prev}")
        channels = [("online", "online shop"), ("wholesale", "cafés and Brooklyn"), ("market", "market stall")]
        moves = sorted(((v(f"sales_{k}_{month}") - v(f"sales_{k}_{prev}"), name, k) for k, name in channels), reverse=True)
        cash_d = v(f"cash_end_{month}") - v(f"cash_end_{prev}")
        cats = ["green_coffee", "packaging", "couriers", "card_settlement", "wholesale_receipts", "online_sales"]
        cmoves = sorted(((v(f"cash_{c}_{month}") - v(f"cash_{c}_{prev}"), c) for c in cats), key=lambda x: x[0])
        gl = [l for l in m.cash_lines["green_coffee"] if l.date.strftime("%Y-%m") == month]
        big = min(gl, key=lambda l: l.amount)
        bill = m.greens.get(big.ref)
        big_kg = sum(x.qty for x in bill.lines if x.unit == "kg") if bill else None
        m.f("biggest_green_payment", f"Largest green coffee payment in {month}", big.amount, "GBP", "observed",
            [{**big.src, "text": big.description}] + ([{**bill.src, "text": f"{bill.number}: {big_kg:,.0f} kg"}] if bill else []))
        lines = [
            self.L(f"Sales: {gbp(v(f'sales_total_{month}'))} in November, {'up' if sales_d >= 0 else 'down'} {gbp(abs(sales_d))} on October.", f"sales_total_{month}"),
            self.L(f"Biggest mover: {moves[0][1]}, {'+' if moves[0][0] >= 0 else ''}{gbp(moves[0][0])}. "
                   f"Black Friday brought {int(v('black_friday_orders'))} orders worth {gbp(v('black_friday_gross'), 2)}.", "black_friday_gross"),
            self.L(f"Bank: {gbp(v(f'cash_end_{month}'), 2)} at the end of November, {gbp(cash_d, 2)} on October.", f"cash_end_{month}"),
            self.L(f"The cause: green coffee payments of {gbp(-v(f'cash_green_coffee_{month}'), 2)} in November. "
                   f"The largest was {gbp(-big.amount, 2)} to {bill.party if bill else big.counterparty} for {bill.number if bill else big.ref}"
                   + (f" ({big_kg:,.0f} kg)." if big_kg else "."), "biggest_green_payment"),
            self.L(f"Overdue: {gbp(v('debtors_overdue'), 2)} from cafés past their due date. Corner Cup has two invoices more than a month late.", "debtors_overdue"),
            self.L(f"Coming up in December: {gbp(v('green_open'), 2)} of green coffee bills fall due.", "green_open"),
        ]
        a = Advice(
            intent="what_changed",
            question="(nobody asked: the November close just finished)",
            headline=f"November's books are closed. Sales grew {gbp(sales_d)} but the bank fell {gbp(-cash_d)}, mostly because of green coffee bills.",
            lines=lines, assumed=[], unknown=[],
            actions=[{"id": "chase-overdue", "type": "chase", "text": f"Chase {gbp(v('debtors_overdue'), 2)} overdue.", "draft": self._chase_draft(), "fact": "debtors_overdue"}],
            for_fiona=[f for f in m.findings if f["severity"] in ("critical", "high")],
        )
        return a

    # ================================================================== 3. Can I take the Steamline deal?
    def steamline(self, price=None, terms=60, kg_month=1400, overrides=None, fx_shock=0.0) -> Advice:
        m, v, e = self.m, self.m.v, self.e
        overrides = overrides or {}
        base = Scenario(dict(overrides), None, fx_shock)
        floor_cash = e.price_floor_for_cash(terms, base)
        var = e.deal_unit_economics(Scenario(dict(overrides), Deal(price_per_kg=v("arch_rival_price"), kg_month=kg_month, terms_days=terms), fx_shock))
        price = price or v("arch_rival_price")
        sc = Scenario(dict(overrides), Deal(price_per_kg=price, kg_month=kg_month, terms_days=terms), fx_shock)
        r = e.run(sc)
        ue = e.deal_unit_economics(sc)
        r30 = e.run(Scenario(dict(overrides), Deal(price_per_kg=price, kg_month=kg_month, terms_days=30), fx_shock))
        fx10 = e.deal_unit_economics(Scenario(dict(overrides), Deal(price_per_kg=price, kg_month=kg_month, terms_days=terms), fx_shock + 0.10))
        owed = kg_month * price * terms / 30.4
        stress = e.run(Scenario({**overrides, "sales_growth": -0.15}, Deal(price_per_kg=price, kg_month=kg_month, terms_days=terms), fx_shock))
        after = [w for w in stress["series"] if w["week"] >= Deal().start.isoformat()]
        sl = min(after, key=lambda w: w["balance"])
        stress = {**stress, "low": sl["balance"], "low_week": sl["week"]}
        for k, label, val, unit in [
            ("deal_price", "Price per kg in this answer", price, "GBP/kg"),
            ("deal_terms", "Payment terms in this answer", terms, "days"),
            ("deal_kg_month", "Steamline kg per month", kg_month, "kg"),
            ("deal_margin_kg", "Margin per kg before labour and delivery", ue["margin_per_kg"], "GBP/kg"),
            ("deal_margin_month", "Margin per month before labour and delivery", ue["margin_month"], "GBP"),
            ("deal_var_cost", "Green coffee, packaging and energy per kg", ue["variable_cost_per_kg"], "GBP/kg"),
            ("deal_funding_peak", "Cash the deal ties up at its worst", r["deal_funding_peak"], "GBP"),
            ("deal_funding_peak_30", "Same, if Steamline paid in 30 days", r30["deal_funding_peak"], "GBP"),
            ("deal_owed", "What Steamline would owe you at any one time", owed, "GBP"),
            ("deal_low", "Lowest bank balance in the forecast with the deal", r["low"], "GBP"),
            ("deal_low_stress", "Lowest bank balance with the deal if your other sales fell 15%", stress["low"], "GBP"),
            ("deal_fx10_margin", "Margin per kg if the dollar rises 10%", fx10["margin_per_kg"], "GBP/kg"),
            ("deal_volume_multiple", "Steamline kg vs everything you roast today", kg_month / v("kg_month"), "x"),
            ("deal_biggest_multiple", "Steamline kg vs your biggest café", kg_month / v("biggest_cafe_kg_month"), "x"),
        ]:
            m.f(k, label, val, unit, "computed", [], "From the cash engine with the stated price and terms")
        m.facts["deal_kg_month"].evidence = Deal().evidence
        m.facts["deal_terms"].evidence = Deal().evidence
        peak_week = dt.date.fromisoformat(r["deal_funding_peak_week"]) if r["deal_funding_peak_week"] else None
        lines = [
            self.L(f"Steamline wants {kg_month:,.0f} kg a month. You roast about {v('kg_month'):,.0f} kg a month today across every channel, "
                   f"so this would {'roughly double' if 0.8 < v('deal_volume_multiple') < 1.25 else 'add ' + format(v('deal_volume_multiple'), '.0%') + ' to'} what comes out of the arch.", "deal_volume_multiple"),
            self.L(f"At {gbp(price, 2)}/kg your green coffee, bags and energy cost {gbp(ue['variable_cost_per_kg'], 2)}/kg, "
                   f"leaving {gbp(ue['margin_per_kg'], 2)}/kg, about {gbp(ue['margin_month'])} a month before staff time and delivery.", "deal_margin_month"),
            self.L(f"You pay for green coffee about 30 days after it arrives; Steamline pays you {terms} days after each delivery. "
                   f"So the deal needs up to {gbp(r['deal_funding_peak'])} of your own cash"
                   + (f", at its worst in the week of {peak_week:%d %B %Y}." if peak_week else "."), "deal_funding_peak"),
            self.L(f"You have {gbp(v('cash_now'))} today and {gbp(v('green_open'))} of green coffee bills due in December.", "cash_now"),
            self.L(f"If your other sales fell 15% while the deal runs, your lowest balance after it starts would be {gbp(stress['low'])}"
                   + (f", in the week of {dt.date.fromisoformat(stress['low_week']):%d %B}." if stress["low_week"] else "."), "deal_low_stress"),
        ] + ([self.L(f"If Steamline paid in 30 days instead, the deal would tie up only {gbp(r30['deal_funding_peak'])}.", "deal_funding_peak_30")] if terms > 30 else []) + [
            self.L(f"At any moment Steamline would owe you about {gbp(owed)}. If they paid late or went under, that is the money at risk.", "deal_owed"),
            self.L(f"The price is fixed for a year but green coffee is bought in dollars: if the dollar rises 10%, "
                   f"your margin falls to {gbp(fx10['margin_per_kg'], 2)}/kg.", "deal_fx10_margin"),
        ]
        verdict_cash = r["low"] >= 0 and stress["low"] >= 0
        pk, now = r["deal_funding_peak"], v("cash_now")
        share = (f"more than the {gbp(now)} you have today" if pk > now else
                 "close to everything you have today" if pk > 0.6 * now else f"against {gbp(now)} in the bank today")
        payback = dt.date.fromisoformat(r["deal_payback_week"]) if r["deal_payback_week"] else None
        if not verdict_cash:
            headline = (f"Not on these terms: your bank would go below zero (lowest {gbp(min(r['low'], stress['low']))}). "
                        f"Steamline paying {terms} days after delivery is the problem, more than the price.")
        elif terms > 30:
            headline = (f"On cash, yes, but push back on {terms}-day terms: the deal ties up {gbp(r['deal_funding_peak'])} of your cash "
                        f"before it pays back, {share}. The bigger unknown is whether you can roast "
                        f"twice as much coffee, and only you can answer that.")
        else:
            headline = (f"On cash, yes: on {terms}-day terms the deal ties up at most {gbp(r['deal_funding_peak'])} and leaves you "
                        f"about {gbp(ue['margin_month'])} a month before staff time and delivery. The bigger unknown is whether you can roast "
                        f"twice as much coffee, and only you can answer that.")
        a = Advice(
            intent="steamline",
            question="Can I take the Steamline deal?",
            headline=headline,
            lines=lines,
            assumed=[
                self.L(f"Roast yield {v('roast_yield')} kg roasted per kg green (typical, not measured)", "roast_yield"),
                self.L(f"Green coffee at {gbp(v('green_cost_per_kg_billed'), 2)}/kg, your Sep to Nov average", "green_cost_per_kg_billed"),
                self.L("Your other sales and costs carry on at their Sep to Nov average, with no Christmas dip or rise", None),
                self.L("Steamline pays exactly on its terms (your cafés pay on average "
                       f"{v('days_to_pay_avg'):.0f} days after a 30-day invoice)", "days_to_pay_avg"),
                self.L("You keep paying yourself as you do now (I see no pay to you in these three months)", None),
            ],
            unknown=[
                self.L(m.facts["roast_capacity_kg_month"].note + " " + m.facts["roast_capacity_kg_month"].ask, "roast_capacity_kg_month"),
                self.L(m.facts["extra_labour_month"].ask, "extra_labour_month"),
                self.L(m.facts["steamline_delivery_cost"].ask, "steamline_delivery_cost"),
                self.L("Corporation tax on the extra profit (due after year end) is not in this forecast.", None),
            ],
            actions=[
                {"id": "quote-terms", "type": "decision", "text": (f"Quote Steamline by 11 December with 30-day terms or a deposit, "
                 f"not {terms} days. That cuts the cash tied up from {gbp(r['deal_funding_peak'])} to {gbp(r30['deal_funding_peak'])}."
                 if terms > 30 else f"Quote Steamline by 11 December at {gbp(price, 2)}/kg on {terms}-day terms."),
                 "draft": self._steamline_reply(price, kg_month)},
                {"id": "fx-clause", "type": "decision", "text": "Ask for a green-coffee price review clause, or buy the year's dollars forward, because the price is fixed for 12 months."},
                {"id": "capacity-check", "type": "ask_client", "text": "Before quoting, confirm Maya can roast and pack the extra volume.",
                 "draft": m.facts["roast_capacity_kg_month"].ask},
            ],
            for_fiona=[f for f in m.findings if f["id"] == "bluebell-phish"],
            data={"forecast": r["series"], "price": price, "terms": terms, "floor_cash_price": floor_cash, "unit": ue},
        )
        return a

    def _steamline_reply(self, price, kg_month):
        return (f"Hi Priya,\n\nThank you, we'd love to roast Arch Rival for Steamline. For {kg_month:,.0f} kg a month delivered weekly to Vauxhall "
                f"we can offer {gbp(price, 2)} per kg on 30-day terms, fixed for 12 months with a review if green coffee prices move "
                f"more than 10%. Happy to talk through a delivery plan this week.\n\nBest,\nMaya")

    # ================================================================== findings Fiona should see first
    def fiona_queue(self):
        order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
        return sorted(self.m.findings, key=lambda f: order[f["severity"]])
