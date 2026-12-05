"""The runner combines readers, validates, and refuses duplicates."""
import os
import textwrap
from pathlib import Path

import pytest

import importlib.util

ROOT = Path(__file__).resolve().parents[1]
PACK = Path(os.environ.get("KK_PACK", ROOT / "data" / "pack"))
pytestmark = pytest.mark.skipif(not (PACK / "schema").exists(), reason="pack not in data/pack (set KK_PACK)")

spec = importlib.util.spec_from_file_location("ingest_run", Path(__file__).with_name("run.py"))
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


def test_runner_writes_contract_files(tmp_path, monkeypatch):
    res = runner.run(PACK, "larkhall", tmp_path)
    assert not [p for p in res["problems"] if "reader failed" in p], res["problems"]
    for kind in ("records", "documents", "messages"):
        assert (tmp_path / f"{kind}.jsonl").exists()


def test_runner_rejects_bad_rows_and_duplicates(tmp_path, monkeypatch):
    fake = tmp_path / "pkg"
    (fake / "a").mkdir(parents=True)
    (fake / "b").mkdir()
    row = textwrap.dedent('''
        def read(pack, client="larkhall"):
            return {"records": [{"id": "lar-bank-202611-0002", "client": "larkhall",
                     "source": {"file": "clients/larkhall/bank/2026-11.csv", "row": 2}, "date": "2026-11-02",
                     "description": "X", "counterparty": None, "amount": 1.0, "currency": "GBP",
                     "amount_gbp": 1.0, "type": "sale", "documents": []},
                    {"id": "lar-bad", "client": "larkhall"}]}
    ''')
    (fake / "a" / "read.py").write_text(row)
    (fake / "b" / "read.py").write_text(row)
    monkeypatch.setattr(runner, "__file__", str(fake / "run.py"))
    res = runner.run(PACK, "larkhall", tmp_path / "out")
    assert res["counts"]["records"] == 1
    assert any("duplicate id" in p for p in res["problems"])
    assert any("lar-bad" in p for p in res["problems"])
