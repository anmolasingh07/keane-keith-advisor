import json
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from engine.base import Fact, flag_from_issue, load_close, write_outputs


class BaseTests(unittest.TestCase):
    def test_load_close_shares_each_real_pack_period(self):
        draft = load_close()
        worked = load_close("worked")
        self.assertIs(draft, load_close("open", data=draft.data / "."))
        self.assertIs(worked, load_close("worked"))
        self.assertEqual(draft.start, date(2026, 9, 1))
        self.assertEqual(worked.start, date(2026, 6, 1))

    def test_load_close_prefers_nested_pack_over_flat_default(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            flat = root / "data"
            nested = flat / "pack"
            nested.mkdir(parents=True)
            with patch("engine.base.ROOT", root), patch("engine.base._load_close") as load:
                load_close()
                load.assert_called_once_with(flat, "open")
                load.reset_mock()
                (nested / "clients").mkdir()
                load_close("worked")
                load.assert_called_once_with(nested, "worked")
                load.reset_mock()
                load_close(data=flat)
                load.assert_called_once_with(flat, "open")

    def test_write_outputs_preserves_values_and_evidence_refs(self):
        draft = load_close()
        row = draft.entries[1][0]
        fact = Fact(id="test.output-vat", label=row["label"], period="2026-09/2026-11",
                    value=row["amount"], unit="GBP", sources=row["refs"], method=row["rule"])
        issue = next(iter(draft.issues.values()))
        flag = flag_from_issue(issue)
        expected = dict(issue)
        expected["sources"] = expected.pop("refs")
        self.assertTrue(all(ref in draft.records for ref in fact["sources"] + flag["sources"]))

        with TemporaryDirectory() as directory:
            out = Path(directory) / "out"
            write_outputs([fact], [flag], out=out)
            facts = out / "facts.json"
            flags = out / "flags.json"
            self.assertEqual(json.loads(facts.read_text(), parse_float=Decimal), [fact])
            self.assertEqual(json.loads(flags.read_text()), [expected])
            write_outputs([], [], out=out)
            self.assertEqual(json.loads(facts.read_text()), [])
            self.assertEqual(json.loads(flags.read_text()), [])
