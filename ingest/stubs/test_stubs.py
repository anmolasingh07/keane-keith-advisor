"""Stubs match the pack schemas and every row points at a real line of a real file."""
import csv
import io
import json
import os
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parents[2]
PACK = Path(os.environ.get("KK_PACK", ROOT / "data" / "pack"))
STUBS = ROOT / "out" / "stubs"

pytestmark = pytest.mark.skipif(not (PACK / "schema").exists(), reason="pack not in data/pack (set KK_PACK)")


def rows(name):
    return [json.loads(l) for l in (STUBS / f"{name}.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]


@pytest.mark.parametrize("name,schema", [("records", "transaction"), ("documents", "document"), ("messages", "message")])
def test_stub_matches_pack_schema(name, schema):
    s = json.loads((PACK / "schema" / f"{schema}.schema.json").read_text())
    data = rows(name)
    assert data, f"{name} stub is empty"
    for r in data:
        jsonschema.validate(r, s)
        assert (PACK / r["source"]["file"]).exists(), r["source"]


def test_records_agree_with_the_bank_file():
    for r in rows("records"):
        text = (PACK / r["source"]["file"]).read_bytes().decode("cp1252")
        line = list(csv.reader(io.StringIO(text)))[r["source"]["row"] - 1]
        assert line[4].strip() == r["description"]
        debit = float(line[5] or 0)
        credit = float(line[6] or 0)
        assert round(credit - debit, 2) == r["amount"]


def test_stubs_are_current():
    """Regenerating gives the same files (no hand edits)."""
    import subprocess, sys
    before = {n: (STUBS / f"{n}.jsonl").read_text(encoding="utf-8") for n in ("records", "documents", "messages")}
    subprocess.run([sys.executable, str(Path(__file__).with_name("make_stubs.py"))], check=True, capture_output=True)
    for n, text in before.items():
        assert (STUBS / f"{n}.jsonl").read_text(encoding="utf-8") == text, n
