import io
import json
import unittest
from contextlib import redirect_stdout
from datetime import date, timedelta
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP
from pathlib import Path
from tempfile import TemporaryDirectory

from engine import __main__ as runner
from engine.base import load_close, write_outputs
from engine.scenario import Drivers, build_facts, run


D = Decimal


def index(facts):
    return {fact["id"].removeprefix("scenario."): fact for fact in facts}


class ScenarioPackTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.close = load_close("open")
        cls.facts = build_facts(cls.close, Drivers(price_per_kg=D("19.50")))
        cls.by_id = index(cls.facts)

    def test_engine_runner_writes_scenario_volume_and_low(self):
        stdout = io.StringIO()
        with TemporaryDirectory() as path, redirect_stdout(stdout):
            runner.main(out=path)
            written = json.loads((Path(path) / "facts.json").read_text(), parse_float=D)
        self.assertNotIn("Skipping engine.scenario", stdout.getvalue())
        scenario = index(fact for fact in written if fact["id"].startswith("scenario."))
        self.assertEqual(scenario["cafes.kg_per_month"]["value"], 942)
        self.assertEqual([self.close.records[ref][1] for ref in scenario["cafes.kg_per_month"]["sources"]],
                         [f"Cafes!A{row}" for row in range(4, 18)])
        self.assertEqual(scenario["assumption.volume"]["value"], 1400)
        self.assertEqual(scenario["assumption.volume"]["sources"], self.by_id["assumption.volume"]["sources"])
        self.assertEqual(scenario["assumption.price"]["value"], D("19.50"))
        self.assertEqual(scenario["steamline.lowest_balance"]["value"], D("2240.72"))
        self.assertEqual(scenario["steamline.lowest_date"]["value"], "2027-02-24")
        self.assertEqual(scenario["assumption.cash_buffer"]["value"], D("6626.88"))
        self.assertEqual(scenario["baseline.extra_working_capital"]["value"], 0)
        self.assertEqual(scenario["steamline.extra_working_capital"]["value"], D("4386.16"))
        for id_ in ("steamline.lowest_balance", "steamline.lowest_date"):
            self.assertEqual(scenario[id_]["sources"], self.by_id[id_]["sources"])

    def test_forecast_reconciles_13_weeks_and_cites_real_sources(self):
        expected_keys = {"id", "label", "period", "value", "unit", "sources", "method"}
        self.assertEqual(len(self.facts), len(self.by_id))
        for fact in self.facts:
            self.assertEqual(set(fact), expected_keys)
            self.assertTrue(fact["sources"], fact["id"])
            self.assertTrue(set(fact["sources"]) <= self.close.records.keys(), fact["id"])
        opening = self.by_id["opening"]
        self.assertEqual(opening["value"], D("20779.62"))
        self.assertEqual(self.close.records[opening["sources"][0]][:2],
                         ("clients/larkhall/bank/2026-11.csv", "row 77"))
        self.assertEqual((opening["method"], opening["period"]), ("bank.month_end_balance", "2026-11"))
        dec_bills = self.by_id["assumption.december_bills"]
        self.assertIn("r1.gross / r2.usd_per_gbp", dec_bills["method"])
        self.assertTrue(self.close.records[dec_bills["sources"][1]][0].endswith("exchange_rates_summary.csv"))
        start = date(2026, 12, 1)
        for case in ("baseline", "steamline"):
            balance = opening["value"]
            for week in range(1, 14):
                prefix = f"{case}.week_{week:02}"
                week_begin = start + timedelta(weeks=week - 1)
                week_end = week_begin + timedelta(days=6)
                balance += self.by_id[f"{prefix}.receipts"]["value"]
                balance -= self.by_id[f"{prefix}.payments"]["value"]
                self.assertEqual(self.by_id[f"{prefix}.closing"]["value"], balance)
                self.assertEqual(self.by_id[f"{prefix}.closing"]["period"], f"{week_begin}/{week_end}")
                self.assertLessEqual(self.by_id[f"{case}.lowest_balance"]["value"], balance)
            low = date.fromisoformat(self.by_id[f"{case}.lowest_date"]["value"])
            self.assertLessEqual(start, low)
            self.assertLessEqual(low, date(2027, 3, 1))
        with TemporaryDirectory() as path:
            write_outputs(self.facts, [], out=path)
            saved = json.loads((Path(path) / "facts.json").read_text())
            self.assertEqual(index(saved)["opening"]["value"], 20779.62)

    def test_cash_buffer_cites_bank_outgoings_and_can_be_overridden(self):
        expected = {
            "rent": (D("2200.00"), ["row 6"]),
            "loan": (D("600.00"), ["row 40"]),
            "net_payroll": (D("3826.88"), ["row 74", "row 75"]),
        }
        refs = []
        for name, (amount, rows) in expected.items():
            part = self.by_id[f"assumption.cash_buffer.{name}"]
            self.assertEqual(part["value"], amount)
            self.assertEqual([self.close.records[ref][:2] for ref in part["sources"]],
                             [("clients/larkhall/bank/2026-11.csv", row) for row in rows])
            refs.extend(part["sources"])
        self.assertEqual(self.by_id["assumption.cash_buffer"]["sources"], refs)
        for case in ("baseline", "steamline"):
            needed = self.by_id[f"{case}.extra_working_capital"]
            self.assertTrue(set(refs).issubset(needed["sources"]))
        facts, _ = run(self.close, cash_buffer=D("10000"))
        override = index(facts)
        self.assertEqual(override["assumption.cash_buffer"]["value"], D("10000"))
        self.assertEqual(override["baseline.extra_working_capital"]["value"], D("990.23"))
        self.assertEqual(override["steamline.extra_working_capital"]["value"], D("7759.28"))
        zero = index(build_facts(self.close, Drivers(D("19.50"), cash_buffer=D(0))))
        self.assertEqual(zero["assumption.cash_buffer"]["value"], D(0))
        self.assertEqual(zero["steamline.extra_working_capital"]["value"], D(0))
        with self.assertRaisesRegex(ValueError, "Cash buffer must be non-negative and finite"):
            build_facts(self.close, Drivers(D("19.50"), cash_buffer=D("-1")))

    def test_steamline_dates_terms_and_costs(self):
        values = {key: fact["value"] for key, fact in self.by_id.items()}
        self.assertEqual(values["assumption.launch"], "2027-01-11")
        self.assertEqual(values["assumption.volume"], D(1400))
        self.assertEqual(values["assumption.customer_terms"], 60)
        self.assertEqual(values["assumption.green_terms"], 30)
        self.assertEqual(values["assumption.bag_price"], D(".214"))
        self.assertEqual(values["assumption.bag_price_guide"], D("182"))
        guide = self.by_id["assumption.bag_price_guide"]
        self.assertEqual(guide["unit"], "GBP/1000 bags")
        self.assertEqual(self.close.records[guide["sources"][0]][:2],
                         ("clients/larkhall/price-lists/Pressmark_Price_List_2026_H2.pdf", "page 1"))
        self.assertEqual(values["first_receipt_date"], "2027-03-12")
        self.assertGreater(values["upfront_spend"], values["steamline.peak_cash_draw"])
        for week in range(1, 14):
            self.assertEqual(values[f"steamline.week_{week:02}.receipts"],
                             values[f"baseline.week_{week:02}.receipts"])
        green = (D(350) / D(".85") * 10 / D("1.3158")).quantize(D(".01"), rounding=ROUND_HALF_UP)
        bags = (350 * D(".214") * D("1.20")).quantize(D(".01"), rounding=ROUND_HALF_UP)
        self.assertEqual(values["steamline.week_11.payments"] - values["baseline.week_11.payments"],
                         green + bags + D("9.50"))
        quantities = [D(350)] * 7 + [D(280)]
        cost = sum((quantity * 10 / D(".85") / D("1.3158")).quantize(D(".01"), rounding=ROUND_HALF_UP)
                   + D("9.50") + quantity * D(".214") for quantity in quantities)
        self.assertEqual(values["break_even_price"],
                         (cost / sum(quantities)).quantize(D(".01"), rounding=ROUND_CEILING))

    def test_driver_overrides_change_the_cash_flows(self):
        def changed(price, kg, days):
            return index(build_facts(self.close, Drivers(D(price), D(kg), days)))

        fast = changed("19.50", "1400", 0)
        expensive = changed("20.50", "1400", 0)
        larger = changed("19.50", "2800", 0)
        self.assertEqual(fast["first_receipt_date"]["value"], "2027-01-11")
        week = "steamline.week_06.receipts"
        expected = fast[week]["value"]
        self.assertEqual(expensive[week]["value"] - expected, D(350))
        self.assertEqual(larger[week]["value"] - expected, D(350) * D("19.50"))
        with self.assertRaises(ValueError):
            build_facts(self.close, Drivers(D("NaN")))

    def test_tillpoint_projects_from_market_date_and_rolls_past_bank_holiday(self):
        tillpoint_refs = {
            row: ref for ref, (name, row, content) in self.close.records.items()
            if name == "clients/larkhall/bank/2026-11.csv" and "TILLPOINT SETTLEMENT" in content
        }
        self.assertEqual(self.close.business_day(date(2026, 12, 26)), date(2026, 12, 29))
        for case in ("baseline", "steamline"):
            third_market = self.by_id[f"{case}.week_03.receipts"]
            holiday_week = self.by_id[f"{case}.week_04.receipts"]
            following_week = self.by_id[f"{case}.week_05.receipts"]
            self.assertTrue(holiday_week["period"].endswith("2026-12-28"))
            self.assertTrue(following_week["period"].startswith("2026-12-29"))
            self.assertIn(tillpoint_refs["row 51"], third_market["sources"])
            self.assertNotIn(tillpoint_refs["row 76"], holiday_week["sources"])
            self.assertIn(tillpoint_refs["row 76"], following_week["sources"])
            for week in range(1, 6):
                self.assertNotIn(tillpoint_refs["row 7"], self.by_id[f"{case}.week_{week:02}.receipts"]["sources"])
