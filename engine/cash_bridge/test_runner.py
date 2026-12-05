import io
import json
import unittest
from contextlib import redirect_stdout
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from engine import __main__ as runner


class EngineRunnerTests(unittest.TestCase):
    def test_writes_both_bridges_and_skips_missing_producers(self):
        producers = runner.PRODUCERS + (
            ("not_landed", "build", "pair"),
            ("cash_bridge", "not_available", "pair"),
        )
        stdout = io.StringIO()
        with TemporaryDirectory() as directory, patch.object(runner, "PRODUCERS", producers), redirect_stdout(stdout):
            runner.main(out=directory)
            facts = json.loads((Path(directory) / "facts.json").read_text(), parse_float=Decimal)
            flags = json.loads((Path(directory) / "flags.json").read_text())

        by_id = {fact["id"]: fact["value"] for fact in facts}
        self.assertEqual(by_id["cash_bridge.movement"], Decimal("-9299.09"))
        month_end = {fact["label"]: fact["value"] for fact in facts if fact["id"].endswith(":closing")}
        self.assertEqual(month_end, {
            "Closing bank balance · 2026-09-30": Decimal("28095.29"),
            "Closing bank balance · 2026-10-31": Decimal("24010.61"),
            "Closing bank balance · 2026-11-30": Decimal("20779.62"),
        })
        self.assertTrue(any(flag["key"] == "cash_bridge:2026-11:stock" for flag in flags))
        bridge_facts = [fact for fact in facts if fact["id"].startswith(("cash_bridge.", "cash_bridge:"))]
        for fact in bridge_facts:
            self.assertNotIn("other", fact["label"].lower())
            self.assertNotIn("other", fact["id"].lower())
        self.assertIn("Skipping engine.not_landed: module not available.", stdout.getvalue())
        self.assertIn("Skipping engine.cash_bridge: no not_available entry point.", stdout.getvalue())
