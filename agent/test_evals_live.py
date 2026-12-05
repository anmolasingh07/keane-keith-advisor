"""Live evals: runs agent/evals.json through the ask agent with Claude and reports the pass rate.

Expected figures are never typed into evals.json. Each is an expression over engine fact ids
(out/facts.json), an engine scenario rerun, or close.py records, resolved when the test runs.
Skipped without the provider key (ANTHROPIC_API_KEY, or GEMINI_API_KEY with LLM_PROVIDER=gemini). Needs EVALS_MIN_PASS (default 23) of the 25 cases to pass.
"""
import fnmatch
import json
import os
import re
import unittest
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path, PurePosixPath

from agent import ask, narrator
from agent.test_narrator import real_facts

EVALS = json.loads((Path(__file__).parent / "evals.json").read_text())
MIN_PASS = int(os.environ.get("EVALS_MIN_PASS", "23"))
PARTS = ("answer", "how_we_know", "assumptions", "cannot_establish", "question_for_fiona", "fiona_question")
CENT = Decimal("0.01")


# ---------------- expected values, resolved from engine output and close.py ----------------
def _ids(facts, pattern):
    ids = sorted(k for k in facts if fnmatch.fnmatchcase(k, pattern) and narrator.is_number(facts[k]["value"]))
    if not ids:
        raise KeyError(f"no numeric fact matches {pattern}")
    return ids


def _supplier_total(name):
    from engine.base import load_close
    close = load_close()
    total = Decimal("0")
    for entry in close.entries[7]:
        file, _, content = close.records[entry["refs"][0]]
        if PurePosixPath(file).parent.name in {"bills", "receipts"} and content.splitlines()[0].strip() == name:
            total += Decimal(str(entry["amount"]))
    return total


def resolve(expr, facts):
    """Decimal value of an eval expression."""
    if isinstance(expr, str):
        return sum((Decimal(str(facts[i]["value"])) for i in _ids(facts, expr)), Decimal("0"))
    if "fact" in expr and "scenario" in expr:
        return Decimal(str(ask.run_scenario(**expr["scenario"])["whatif." + expr["fact"]]["value"]))
    if "fact" in expr:
        return Decimal(str(facts[expr["fact"]]["value"]))
    if "sum" in expr:
        return resolve(expr["sum"], facts)
    if "mean" in expr:
        return resolve(expr["mean"], facts) / len(_ids(facts, expr["mean"]))
    if "diff" in expr:
        a, b = (resolve(e, facts) for e in expr["diff"])
        return b - a
    if "growth" in expr:
        a, b = (resolve(e, facts) for e in expr["growth"])
        return (b - a) / a * 100
    if "share" in expr:
        part, whole = (resolve(e, facts) for e in expr["share"])
        return part / whole * 100
    if "close_supplier" in expr:
        return _supplier_total(expr["close_supplier"])
    raise ValueError(f"unknown expression {expr}")


def numbers(text):
    """(value, decimals) for every figure in the text, dates excluded."""
    out = []
    for tok in narrator.NUMBER.findall(narrator.DATE.sub(" ", text)):
        raw = tok.replace("£", "").replace(",", "").rstrip("%").lstrip("-")
        out.append((Decimal(raw), len(raw.split(".")[1]) if "." in raw else 0))
    return out


def shows(text, expected, unit):
    """True if the text states the expected figure: money to the penny, percentages to the decimals shown (at least 1)."""
    expected = abs(expected)
    for value, dp in numbers(text):
        if unit == "pct":
            if dp >= 1 and value == expected.quantize(Decimal(1).scaleb(-dp), ROUND_HALF_UP):
                return True
        elif value == expected.quantize(CENT, ROUND_HALF_UP):
            return True
    return False


# ---------------- reading an answer ----------------
def _texts(part):
    if isinstance(part, str):
        return [part]
    if isinstance(part, dict):
        return [part.get("text", "")]
    if isinstance(part, list):
        return [t for p in part for t in _texts(p)]
    return []


def answer_text(r):
    return " ".join(_texts(r.get("answer")))


def all_text(r):
    return " ".join(t for name in PARTS for t in _texts(r.get(name)))


def figures(r):
    """Every fact and derived (ledger) figure the answer carries, keyed by id."""
    out = {}
    for key in ("facts", "ledger", "derived", "figures"):
        v = r.get(key)
        items = v.values() if isinstance(v, dict) else v if isinstance(v, list) else []
        for f in items:
            if isinstance(f, dict) and "id" in f and "value" in f:
                out[f["id"]] = f
    return out


PROVIDER = os.environ.get("LLM_PROVIDER", "anthropic").lower()
KEY = "GEMINI_API_KEY" if PROVIDER == "gemini" else "ANTHROPIC_API_KEY"


def answered_by_llm(r):
    return r.get("source") not in (None, "rules") or str(r.get("label", "")).startswith("Answered by")


def run_case(case):
    try:
        return case["id"], ask.answer(case["question"], case["mode"]), None
    except Exception as e:  # a crash is a failed case, not a failed run
        return case["id"], None, f"{type(e).__name__}: {e}"


def check(case, r, facts):
    """List of reasons the case failed; empty means it passed."""
    bad = []
    text, lead = all_text(r), answer_text(r)
    if not lead.strip():
        bad.append("empty answer")
    if not " ".join(_texts(r.get("question_for_fiona") or r.get("fiona_question"))).strip():
        bad.append("no question for Fiona")
    if bool(r.get("refused")) != case.get("refused", False):
        bad.append(f"refused={r.get('refused')!r}")
    if not case.get("refused") and not answered_by_llm(r):
        bad.append(f"not answered by the model ({r.get('label') or r.get('source')}; rejected {r.get('rejected')})")
    for name in case.get("names", []):
        if name.lower() not in text.lower():
            bad.append(f"missing {name!r}")
    if case.get("answer_any") and not any(s.lower() in lead.lower() for s in case["answer_any"]):
        bad.append(f"answer lacks any of {case['answer_any']}")
    if case.get("answer_matches") and not re.search(case["answer_matches"], lead, re.I):
        bad.append(f"answer does not match {case['answer_matches']!r}")
    if case.get("answer_not_matches") and re.search(case["answer_not_matches"], lead, re.I):
        bad.append(f"answer matches {case['answer_not_matches']!r}")
    if case.get("cannot_establish") and not _texts(r.get("cannot_establish")):
        bad.append("nothing under cannot_establish")
    if case.get("no_figures") and numbers(text):
        bad.append("figures in an out-of-scope answer")
    for v in case.get("values", []):
        want = resolve(v, facts)
        if not shows(text, want, v["unit"]):
            bad.append(f"missing {want:.2f} ({v['unit']})")
    if case.get("values_any"):
        wants = [(resolve(v, facts), v["unit"]) for v in case["values_any"]]
        if not any(shows(text, w, u) for w, u in wants):
            bad.append(f"none of {[f'{w:.2f}' for w, _ in wants]}")
    unverified = narrator.validate(text, {**facts, **figures(r)})
    if unverified:
        bad.append(f"unverified figures {unverified}")
    return bad


@unittest.skipUnless(os.environ.get(KEY), f"{KEY} not set: live evals skipped")
class LiveEvals(unittest.TestCase):
    def test_pass_rate(self):
        facts = real_facts()
        with ProcessPoolExecutor(max_workers=int(os.environ.get("EVALS_WORKERS", "1" if PROVIDER == "gemini" else "6"))) as pool:
            runs = list(pool.map(run_case, EVALS))
        cases = {c["id"]: c for c in EVALS}
        failed = {}
        for cid, r, err in runs:
            reasons = [err] if err else check(cases[cid], r, facts)
            if reasons:
                failed[cid] = reasons
        passed = len(EVALS) - len(failed)
        print(f"\nLive evals: {passed}/{len(EVALS)} passed")
        for cid, reasons in failed.items():
            print(f"  FAIL {cid}: {cases[cid]['question']!r}: {'; '.join(reasons)}")
        self.assertGreaterEqual(passed, MIN_PASS, f"{passed}/{len(EVALS)} live evals passed, need {MIN_PASS}")


class EvalSpec(unittest.TestCase):
    """Offline: the eval file is well formed and every expected figure resolves from engine output."""

    def test_25_cases_and_expected_values_resolve(self):
        facts = real_facts()
        self.assertEqual(len(EVALS), 25)
        self.assertEqual(len({c["id"] for c in EVALS}), 25)
        for case in EVALS:
            with self.subTest(case["id"]):
                for v in case.get("values", []) + case.get("values_any", []):
                    self.assertIn(v["unit"], ("GBP", "pct"))
                    resolve(v, facts)

    def test_revenue_driver_figures(self):
        facts = real_facts()
        wholesale, share = (resolve(v, facts) for v in EVALS[0]["values"])
        self.assertTrue(shows("Wholesale brought in £63,893.00, 57.4% of sales.", wholesale, "GBP"))
        self.assertTrue(shows("Wholesale brought in £63,893.00, 57.4% of sales.", share, "pct"))
        self.assertFalse(shows("about £64k, roughly 57%", share, "pct"))


if __name__ == "__main__":
    unittest.main()
