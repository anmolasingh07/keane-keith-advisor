import re
import tempfile
import unittest
from unittest import mock

from app import server
from engine.__main__ import main as generate_engine_outputs


class FionaTest(unittest.TestCase):
    def test_bluebell_vat_flag_first_without_reordering_other_flags(self):
        with tempfile.TemporaryDirectory() as out:
            generate_engine_outputs(out=out)
            rows = server.flags(out)
        with mock.patch.object(server, "flags", return_value=rows):
            body = server.fiona_page({"show": "all"})

        key = "advice_flags.bluebell-bci-5512-vat"
        card_ids = re.findall(r'<div class="card flag [^"]*" id="([^"]+)"', body)
        self.assertEqual(card_ids[:1], [key])
        self.assertEqual(card_ids[1:], [row["key"] for row in rows if row["key"] != key])
