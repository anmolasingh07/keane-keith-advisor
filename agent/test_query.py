"""Query tools on the real pack: totals tie to engine facts and every derived fact cites Close.records rows."""
import unittest
from decimal import Decimal

from agent import ask, narrator, query
from agent.test_narrator import real_facts
from engine.base import load_close


def d(value):
    return Decimal(str(value))


class QueryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.facts = real_facts()
        cls.close = load_close("open")
        cls.months = ("2026-09", "2026-10", "2026-11")

    def quarter(self, key):
        return sum(d(self.facts[f"pnl.{m}.{key}"]["value"]) for m in self.months)

    def assert_derived(self, ledger, fid):
        f = ledger[fid]
        for field in ("id", "value", "op", "input_ids", "sources", "label", "period", "unit", "method"):
            self.assertIn(field, f)
        self.assertTrue(f["sources"], fid)
        self.assertTrue(all(ref in self.close.records for ref in f["sources"]), fid)

    def test_sales_by_channel_ties_to_pnl_and_ranks(self):
        ledger = {}
        r = query.query_sales("channel", ledger=ledger)
        self.assertEqual(d(r["total"]["value"]), self.quarter("revenue.total"))
        by = {g["group"]: g for g in r["groups"]}
        for channel in query.CHANNELS:
            self.assertEqual(d(by[channel]["value"]), self.quarter(f"revenue.{channel}"), channel)
        self.assertEqual(r["groups"][0]["group"], "wholesale")
        self.assertEqual(r["groups"][0]["share_pct"],
                         float((self.quarter("revenue.wholesale") / self.quarter("revenue.total") * 100).quantize(d("0.01"))))
        for g in r["groups"]:
            self.assert_derived(ledger, g["id"])
            self.assert_derived(ledger, g["share_id"])
            self.assertEqual(ledger[g["share_id"]]["input_ids"], [g["id"], r["total"]["id"]])
            self.assertEqual(set(ledger[g["share_id"]]["sources"]), set(ledger[r["total"]["id"]]["sources"]))
        self.assert_derived(ledger, r["total"]["id"])
        share = ledger[r["groups"][0]["share_id"]]
        self.assertEqual(narrator.validate(narrator.fmt(share), {share["id"]: share}), [])

    def test_sales_by_customer_product_month_keep_the_total(self):
        total = self.quarter("revenue.total")
        for group_by in ("customer", "product", "month"):
            r = query.query_sales(group_by)
            self.assertEqual(d(r["total"]["value"]), total, group_by)
            self.assertEqual(sum(d(g["value"]) for g in r["groups"]), total, group_by)
        months = {g["group"]: d(g["value"]) for g in query.query_sales("month")["groups"]}
        for m in self.months:
            self.assertEqual(months[m], d(self.facts[f"pnl.{m}.revenue.total"]["value"]))

    def test_sales_filter_and_period(self):
        r = query.query_sales("channel", period="2026-09/2026-11", filters={"channel": "stripe"})
        self.assertEqual(d(r["total"]["value"]), self.quarter("revenue.stripe"))
        r = query.query_sales("channel", period="2026-11")
        self.assertEqual(d(r["total"]["value"]), d(self.facts["pnl.2026-11.revenue.total"]["value"]))

    def test_unknown_period_cannot_be_established(self):
        ledger = {}
        r = query.query_sales("channel", period="2026-12", ledger=ledger)
        self.assertEqual(r["groups"], [])
        self.assertIsNone(r["total"])
        self.assertEqual(ledger, {})
        self.assertIn("2026-12", r["cannot_establish"])
        with self.assertRaises(ValueError):
            query.query_sales("channel", period="December")

    def test_costs_by_supplier_and_category(self):
        ledger = {}
        r = query.query_costs("supplier", ledger=ledger)
        self.assertEqual(sum(d(g["value"]) for g in r["groups"]), d(r["total"]["value"]))
        self.assertIn(r["groups"][0]["group"], query.GREEN_SUPPLIERS)
        for g in r["groups"]:
            self.assert_derived(ledger, g["id"])
        cats = {g["group"]: d(g["value"]) for g in query.query_costs("category")["groups"]}
        self.assertEqual(cats["green_coffee"], self.quarter("cost.green_coffee"))
        self.assertEqual(cats["packaging"], self.quarter("cost.packaging"))
        self.assertEqual(cats["rent"], self.quarter("cost.rent"))

    def test_bank_net_matches_cash_bridge_movement(self):
        ledger = {}
        r = query.query_bank(ledger=ledger)
        self.assertEqual(d(r["totals"]["net"]["value"]), d(self.facts["cash_bridge.movement"]["value"]))
        self.assert_derived(ledger, r["totals"]["net"]["id"])
        stripe = query.query_bank("stripe", direction="in")
        self.assertGreater(stripe["count"]["value"], 0)
        self.assertTrue(all("STRIPE" in line["description"] and line["amount"] > 0 for line in stripe["lines"]))
        self.assertNotIn("money_out", stripe["totals"])

    def test_derived_values_pass_the_validator(self):
        ledger = dict(self.facts)
        r = query.run_tool("query_sales", {"group_by": "channel"}, ledger)
        top = r["groups"][0]["id"]
        text = narrator.fill("Wholesale brought in {fact:%s} of {fact:%s}." % (top, r["total"]["id"]), ledger)[0]
        self.assertEqual(narrator.validate(text, ledger), [])

    def test_query_results_feed_calc_through_the_ledger(self):
        from agent.calc import calc
        from agent.ledger import Ledger
        ledger = Ledger(dict(self.facts))
        r = query.run_tool("query_sales", {"group_by": "channel"}, self.facts, ledger)
        top, total = r["groups"][0]["id"], r["total"]["id"]
        self.assertEqual(ledger.get(top)["value"], r["groups"][0]["value"])
        share = calc("share", [top, total], ledger)
        self.assertEqual(float(share["value"]), r["groups"][0]["share_pct"])
        self.assertTrue(set(ledger.get(top)["sources"]) <= set(share["sources"]))
        text = "Wholesale is %s, %s of sales." % (narrator.fmt(ledger.get(top)), narrator.fmt(share))
        self.assertEqual(narrator.validate(text, self.facts, ledger), [])

    def test_tax_paid_by_type_and_month_covers_both_quarters(self):
        ledger = {}
        r = query.query_tax(ledger=ledger)
        hmrc = [a for dt, t, a, _ in self.close.bank if "HMRC" in t.upper() and self.close.start <= dt <= self.close.end]
        self.assertEqual(d(r["total"]["value"]), -sum(hmrc))
        by = {g["group"]: d(g["value"]) for g in r["groups"]}
        self.assertEqual(by["VAT"], -d(str(self.facts["cash_bridge.one-offs.vat-q2"]["value"])))
        self.assertEqual(set(by), {"VAT", "PAYE and NIC"})
        for g in r["groups"]:
            self.assert_derived(ledger, g["id"])
        worked = load_close("worked")
        prior = query.query_tax("month", "2026-06/2026-08", ledger)
        self.assertNotIn("cannot_establish", prior)
        self.assertEqual(d(prior["total"]["value"]), -sum(
            a for dt, t, a, _ in worked.bank if "HMRC" in t.upper() and worked.start <= dt <= worked.end))
        self.assertTrue(all(ref in worked.records for ref in ledger[prior["total"]["id"]]["sources"]))
        both = query.query_tax("month", "2026-06/2026-11")
        self.assertEqual(d(both["total"]["value"]), d(r["total"]["value"]) + d(prior["total"]["value"]))
        self.assertEqual(len(both["groups"]), 6)
        self.assertIn("2026-05", query.query_tax(period="2026-05")["cannot_establish"])

    def test_bank_plain_words_find_bank_descriptions(self):
        tax = query.query_bank("tax")
        self.assertIn("HMRC", tax["matched_terms"])
        self.assertEqual(tax["totals"]["money_out"]["value"], query.query_tax()["total"]["value"])
        rent = query.query_bank("rent", "2026-06-01", "2026-11-30", "out")
        self.assertEqual(rent["count"]["value"], 6)
        self.assertNotIn("cannot_establish", rent)
        self.assertIn("cannot_establish", query.query_bank("rent", "2026-01-01"))

    def test_prior_quarter_sales_and_costs_match_the_worked_close(self):
        worked = load_close("worked")
        sales = query.query_sales("channel", "2026-06/2026-08")
        self.assertEqual(d(sales["total"]["value"]), sum(e["amount"] for e in worked.entries[6]))
        costs = query.query_costs("category", "2026-06/2026-08")
        self.assertEqual(d(costs["total"]["value"]), sum(e["amount"] for e in worked.entries[7]))
        r = query.query_sales("month", "2026-05/2026-11")
        self.assertEqual(len(r["groups"]), 6)
        self.assertIn("2026-05", r["cannot_establish"])

    def test_list_fact_groups_and_synonym_search(self):
        groups = {g["group"] for g in query.list_fact_groups(self.facts)}
        self.assertTrue({"pnl.revenue", "cash_bridge.movement"} <= groups)
        hits = [h["id"] for h in query.search(self.facts, "biggest driver of income")]
        self.assertTrue(all("revenue" in f"{h} {self.facts[h]['label']}".lower() for h in hits[:5]), hits)
        hits = [h["id"] for h in query.search(self.facts, "who owes me money")]
        self.assertTrue(hits[0].startswith("receivables."), hits)
        hits = [h["id"] for h in query.search(self.facts, "how much tax did we pay in previous months")]
        self.assertTrue(any("vat" in h for h in hits[:3]), hits)
        hits = [h["id"] for h in ask.search_facts(self.facts, "what did we spend")]
        self.assertTrue(any(".cost." in h for h in hits), hits)


if __name__ == "__main__":
    unittest.main()


class ToolResultCapTest(unittest.TestCase):
    def test_biggest_suppliers_and_exact_total_survive_the_length_cap(self):
        import json
        from agent import ask
        from agent.ledger import Ledger
        from agent.test_planner import FACTS
        full = query.query_costs(group_by="supplier", ledger=Ledger(FACTS))
        self.assertGreater(len(json.dumps(full, default=str)), ask.TOOL_RESULT_LIMIT)
        shown = json.loads(ask._tool_result(full))
        self.assertNotIn("truncated", shown)
        self.assertEqual(shown["total"], full["total"])
        ranked = sorted(full["groups"], key=lambda g: -g["value"])
        self.assertEqual([g["id"] for g in shown["groups"]], [g["id"] for g in ranked[:len(shown["groups"])]])
        self.assertGreaterEqual(len(shown["groups"]), 10)
        self.assertEqual(len(shown["groups"]) + shown.get("groups_omitted", 0), len(full["groups"]))
