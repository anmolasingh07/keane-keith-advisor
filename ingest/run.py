"""Ingest runner: combines every reader into the three contract files.

Each child owns one folder, ingest/<item>/, with a read.py exposing:

    def read(pack: pathlib.Path, client: str = "larkhall") -> dict:
        return {"records": [...], "documents": [...], "messages": [...]}   # any key may be missing

The runner imports every reader, validates every row against the pack schemas, refuses duplicate
ids, and writes out/records.jsonl, out/documents.jsonl and out/messages.jsonl (CONTRACT.md).
A reader may also expose link(combined) -> combined; it runs after all reads (the matcher uses it).
Children never write to out/ themselves, so ten of them can work at once without clobbering.

Run:  python ingest/run.py            (pack in data/pack, or set KK_PACK)
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACK = Path(os.environ.get("KK_PACK", ROOT / "data" / "pack"))
OUT = ROOT / "out"
SCHEMAS = {"records": "transaction", "documents": "document", "messages": "message"}
SKIP = {"stubs", "__pycache__"}


def readers():
    for d in sorted(p for p in Path(__file__).parent.iterdir() if p.is_dir() and p.name not in SKIP):
        f = d / "read.py"
        if f.exists():
            spec = importlib.util.spec_from_file_location(f"ingest_{d.name}", f)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            yield d.name, mod


def run(pack: Path = PACK, client: str = "larkhall", out: Path = OUT) -> dict:
    import jsonschema
    schemas = {k: json.loads((pack / "schema" / f"{v}.schema.json").read_text()) for k, v in SCHEMAS.items()}
    combined = {k: [] for k in SCHEMAS}
    owner: dict[str, str] = {}
    problems = []
    for name, mod in readers():
        try:
            got = mod.read(pack, client) or {}
        except Exception as e:  # one broken reader must not stop the others
            problems.append(f"{name}: reader failed: {type(e).__name__}: {e}")
            continue
        for kind, rows in got.items():
            if kind not in SCHEMAS:
                problems.append(f"{name}: unknown output {kind!r}")
                continue
            for r in rows:
                try:
                    jsonschema.validate(r, schemas[kind])
                except jsonschema.ValidationError as e:
                    problems.append(f"{name}: {r.get('id')}: {e.message}")
                    continue
                if r["id"] in owner:
                    problems.append(f"{name}: duplicate id {r['id']} (already from {owner[r['id']]})")
                    continue
                owner[r["id"]] = name
                combined[kind].append(r)
    # Post-steps: a reader may also expose link(combined) -> combined, run after everything is read.
    # The matcher uses this to fill records' "documents" lists from invoices, remittances and payouts.
    for name, mod in readers():
        if hasattr(mod, "link"):
            try:
                combined = mod.link(combined)
                for kind, rows in combined.items():
                    for r in rows:
                        jsonschema.validate(r, schemas[kind])
            except Exception as e:
                problems.append(f"{name}: link failed: {type(e).__name__}: {e}")
    out.mkdir(parents=True, exist_ok=True)
    for kind, rows in combined.items():
        rows.sort(key=lambda r: (r.get("date") or r.get("timestamp") or "", r["id"]))
        with open(out / f"{kind}.jsonl", "w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return {"counts": {k: len(v) for k, v in combined.items()}, "problems": problems}


if __name__ == "__main__":
    res = run()
    print(json.dumps(res["counts"]))
    for p in res["problems"]:
        print("PROBLEM", p, file=sys.stderr)
    sys.exit(1 if res["problems"] else 0)
