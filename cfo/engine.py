"""Cash engine: a weekly forecast built only from the model's drivers.

Any question becomes a change to one driver (an override) or a deal added on top.
Every flow in the forecast names the driver it came from, so every week can be explained.
"""
from __future__ import annotations

import datetime as dt
from collections import defaultdict
from dataclasses import dataclass, field

from .model import Model

START = dt.date(2026, 11, 30)  # Monday after the books close
WEEKS = 58                      # through end of December 2027


def monday(x: dt.date) -> dt.date:
    return x - dt.timedelta(days=x.weekday())


def month_days(year_from=2026, month_from=12, n=13, day=15):
    y, m = year_from, month_from
    for _ in range(n):
        yield dt.date(y, m, min(day, 28))
        m += 1
        if m == 13:
            y, m = y + 1, 1


@dataclass
class Deal:
    name: str = "Steamline Coffee"
    kg_month: float = 1400.0
    price_per_kg: float | None = None   # unknown until Maya decides
    terms_days: int = 60
    start: dt.date = dt.date(2027, 1, 11)
    months: int = 12
    deliveries: str = "weekly"
    evidence: list = field(default_factory=lambda: [{"file": "this-week/larkhall/email/2026-12-01_1830_fwd_steamline_supply.eml",
                                                     "text": "about 1,400 kg a month ... delivered weekly ... 60 days from invoice, a 12-month agreement and a price fixed for the year"}])


@dataclass
class Scenario:
    overrides: dict = field(default_factory=dict)   # driver key -> value
    deal: Deal | None = None
    fx_shock: float = 0.0                           # +0.10 = green coffee 10% dearer in GBP


class Engine:
    def __init__(self, model: Model):
        self.m = model

    def d(self, key, sc: Scenario):
        return sc.overrides.get(key, self.m.v(key))

    # ------------------------------------------------------------------ flows
    def flows(self, sc: Scenario) -> list[tuple[dt.date, float, str]]:
        m, f = self.m, []
        wk = [START + dt.timedelta(weeks=i) for i in range(WEEKS)]
        cash_in = {k: -0.0 + sum(m.cash[k].values()) for k in
                   ("wholesale_receipts", "online_sales", "market_card", "market_cash", "export_sales")}
        growth = sc.overrides.get("sales_growth", 0.0)
        for w in wk:
            for k, tot in cash_in.items():
                f.append((w, tot / 13 * (1 + growth), f"in:{k}"))
            f.append((w, -self.d("running_costs_month", sc) * 12 / 52, "out:running_costs"))
        for day in month_days(n=13, day=15):
            f.append((day, -self.d("loan_monthly", sc), "out:loan"))
        # green coffee: bills already received, then buying to replace what is sold, after using up the stock built in autumn
        for bill, gbp in m.open_green:
            f.append((bill.due, -gbp * (1 + sc.fx_shock if bill.currency == "USD" else 1), f"out:green_bill:{bill.number}"))
        need_kg = self.d("kg_month", sc) * (1 + growth) / self.d("roast_yield", sc)
        stock = max(self.d("stock_build_kg", sc), 0.0)
        cost = self.d("green_cost_per_kg_billed", sc) * (1 + sc.fx_shock)
        for day in month_days(2027, 1, n=12, day=15):
            use = min(stock, need_kg)
            stock -= use
            f.append((day, -(need_kg - use) * cost, "out:green_replacement"))
        f.append((dt.date(2027, 10, 1), -self.m.v("cash_insurance") * -1, "out:insurance_renewal"))
        f.append((dt.date(2026, 12, 9), 0.0, "note:vat_neutral"))
        if sc.deal:
            f += self.deal_flows(sc)
        return f

    def deal_flows(self, sc: Scenario):
        dl, out = sc.deal, []
        kg_week = dl.kg_month * 12 / 52
        price = dl.price_per_kg
        green = kg_week / self.d("roast_yield", sc) * self.d("green_cost_per_kg_billed", sc) * (1 + sc.fx_shock)
        pack = kg_week * self.d("packaging_per_kg", sc)
        energy = kg_week * self.d("energy_per_kg", sc)
        n = round(dl.months * 52 / 12)
        for i in range(n):
            day = dl.start + dt.timedelta(weeks=i)
            out.append((day + dt.timedelta(days=dl.terms_days), kg_week * price, "in:deal_receipts"))
            # green bought ~2 weeks before roasting on 30-day terms -> paid ~16 days after delivery
            out.append((day + dt.timedelta(days=16), -green, "out:deal_green"))
            out.append((day + dt.timedelta(days=30), -pack, "out:deal_packaging"))
            out.append((day + dt.timedelta(days=30), -energy, "out:deal_energy"))
            for k in ("steamline_delivery_cost",):
                if sc.overrides.get(k) is not None:
                    out.append((day, -sc.overrides[k], "out:deal_delivery"))
            if sc.overrides.get("extra_labour_month") is not None:
                out.append((day, -sc.overrides["extra_labour_month"] * 12 / 52, "out:deal_labour"))
        return out

    # ------------------------------------------------------------------ run
    def run(self, sc: Scenario | None = None) -> dict:
        sc = sc or Scenario()
        flows = self.flows(sc)
        weeks = [START + dt.timedelta(weeks=i) for i in range(WEEKS)]
        by_week = defaultdict(lambda: defaultdict(float))
        for day, amt, tag in flows:
            w = monday(day)
            if w < START:
                w = START
            if w <= weeks[-1]:
                by_week[w][tag] += amt
        bal, series = self.m.v("cash_now"), []
        for w in weeks:
            net = sum(by_week[w].values())
            bal += net
            series.append({"week": w.isoformat(), "net": round(net, 2), "balance": round(bal, 2),
                           "flows": {k: round(v, 2) for k, v in by_week[w].items() if v}})
        deal_cum, deal_peak, deal_peak_week, payback = 0.0, 0.0, None, None
        for r in series:
            deal_cum += sum(v for k, v in r["flows"].items() if ":deal_" in k)
            if deal_cum < deal_peak:
                deal_peak, deal_peak_week = deal_cum, r["week"]
            if deal_peak < 0 and deal_cum >= 0 and payback is None and deal_peak_week and r["week"] > deal_peak_week:
                payback = r["week"]
        low = min(series, key=lambda r: r["balance"])
        neg = [r for r in series if r["balance"] < 0]
        return {"series": series, "low": low["balance"], "low_week": low["week"],
                "weeks_negative": len(neg), "first_negative": neg[0]["week"] if neg else None,
                "end": series[-1]["balance"], "deal_funding_peak": round(-deal_peak, 2),
                "deal_funding_peak_week": deal_peak_week, "deal_payback_week": payback}

    # ------------------------------------------------------------------ the deal, in numbers
    def deal_unit_economics(self, sc: Scenario):
        dl = sc.deal
        green = self.d("green_cost_per_kg_billed", sc) * (1 + sc.fx_shock) / self.d("roast_yield", sc)
        var = green + self.d("packaging_per_kg", sc) + self.d("energy_per_kg", sc)
        margin = dl.price_per_kg - var
        return {"green_per_roasted_kg": round(green, 2), "variable_cost_per_kg": round(var, 2),
                "margin_per_kg": round(margin, 2), "margin_month": round(margin * dl.kg_month, 2),
                "revenue_month": round(dl.price_per_kg * dl.kg_month, 2),
                "deal_vs_today_kg": round(dl.kg_month / self.m.v("kg_month"), 2)}


    def deal_grid(self, prices, terms, base: Scenario | None = None):
        base = base or Scenario()
        rows = []
        for t in terms:
            for p in prices:
                sc = Scenario(dict(base.overrides), Deal(price_per_kg=p, terms_days=t), base.fx_shock)
                r = self.run(sc)
                rows.append({"price": p, "terms": t, "low": r["low"], "low_week": r["low_week"],
                             "funding_peak": r["deal_funding_peak"], "funding_peak_week": r["deal_funding_peak_week"],
                             "weeks_negative": r["weeks_negative"], **self.deal_unit_economics(sc)})
        return rows

    def price_floor_for_cash(self, terms=60, base: Scenario | None = None, floor=0.0):
        """Lowest price per kg (to 10p) at which the bank never drops below `floor`."""
        base = base or Scenario()
        for p in [x / 10 for x in range(100, 301)]:
            sc = Scenario(dict(base.overrides), Deal(price_per_kg=p, terms_days=terms), base.fx_shock)
            if self.run(sc)["low"] >= floor:
                return p
        return None
