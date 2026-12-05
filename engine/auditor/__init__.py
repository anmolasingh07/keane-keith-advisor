import ast
import hashlib
import json
import operator
import re
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from zipfile import BadZipFile

from openpyxl.utils.exceptions import InvalidFileException
from pypdf.errors import PdfReadError

from engine.base import ROOT, Fact, Flag, load_close

from .sources import RawSources


PENNY = Decimal("0.01")
AUDIT_PREFIX = "auditor:"
ARITHMETIC = {
    ast.Add: operator.add, ast.Sub: operator.sub,
    ast.Mult: operator.mul, ast.Div: operator.truediv,
}
READ_ERRORS = (OSError, ValueError, KeyError, IndexError, TypeError,
               BadZipFile, InvalidFileException, PdfReadError)
CLOSE_READ_ERRORS = READ_ERRORS + (ArithmeticError,)


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal, str)):
        raise ValueError(f"not a numeric value: {value!r}")
    result = Decimal(str(value).strip().translate(str.maketrans("", "", "£$,")))
    if not result.is_finite():
        raise ValueError("non-finite number")
    return result


def _field(source, name):
    if name == "bank_amount":
        return (_number(source.fields["credit_amount"] or 0)
                - _number(source.fields["debit_amount"] or 0))
    value = source.fields[name]
    if value is None or value == "":
        raise ValueError(f"empty field {name!r}")
    return value


def _iso_date(value):
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    for template in ("%d/%m/%Y", "%d-%b-%y"):
        try:
            return datetime.strptime(value, template).date().isoformat()
        except ValueError:
            continue
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return datetime.fromisoformat(value.removesuffix("Z") + ("+00:00" if value.endswith("Z") else "")).date().isoformat()


def _calculate(node, sources):
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        if match := re.fullmatch(r"r([1-9]\d*)", node.value.id):
            return _field(sources[int(match[1]) - 1], node.attr)
    if isinstance(node, ast.BinOp) and type(node.op) in ARITHMETIC:
        left = _number(_calculate(node.left, sources))
        right = _number(_calculate(node.right, sources))
        return ARITHMETIC[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_number(_calculate(node.operand, sources))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        operation = node.func.id
        if operation == "count" and not node.args:
            return Decimal(len(sources))
        if len(node.args) == 1:
            arg = node.args[0]
            if operation == "sum" and isinstance(arg, ast.Name):
                return sum((_number(_field(source, arg.id)) for source in sources), Decimal(0))
            if operation == "iso_date":
                return _iso_date(_calculate(arg, sources))
            if operation in {"abs", "pennies"}:
                value = _number(_calculate(arg, sources))
                return abs(value) if operation == "abs" else value.quantize(PENNY, rounding=ROUND_HALF_UP)
    raise ValueError("unsupported calculation; use cited fields and documented operations")


def _recompute(fact, sources):
    method = fact["method"]
    if method == "bank.month_end_balance":
        if len(sources) != 1:
            raise ValueError("month-end balance needs one final bank row")
        source = sources[0]
        if (not source.last_row or source.path.parent.name != "bank"
                or source.path.stem != fact["period"]
                or _iso_date(_field(source, "transaction_date"))[:7] != fact["period"]):
            raise ValueError("cited row is not the final bank row for this month")
        return _number(_field(source, "balance"))
    if isinstance(method, str) and method.startswith("calc:"):
        tree = ast.parse(method.removeprefix("calc:").strip(), mode="eval")
        return _calculate(tree.body, sources)
    raise ValueError(f"unsupported method {method!r}")


def _read_ingest(path):
    rows = {}
    if path is not None and path.is_file():
        with path.open(encoding="utf-8") as file:
            for line in file:
                if line.strip():
                    record = json.loads(line)
                    key = record["id"]
                    if key in rows:
                        raise ValueError(f"duplicate ingest record {key!r}")
                    rows[key] = record
    return rows


def _location(ref, close_records, ingest_records, close_errors):
    if ref in close_records:
        name, locator, _ = close_records[ref]
        return name, locator
    if ref not in ingest_records:
        reason = f"; Close source index unavailable ({', '.join(close_errors)})" if close_errors else ""
        raise ValueError(f"missing source ref{reason}")
    source = ingest_records[ref]["source"]
    for kind in ("row", "page", "line"):
        if kind in source:
            if kind == "row" and "sheet" in source:
                return source["file"], f"{source['sheet']}!A{source[kind]}"
            return source["file"], f"{kind} {source[kind]}"
    if "transaction_id" in source:
        raise ValueError("ingest transaction locator provides no row, page or line")
    return source["file"], ""


def _flag(fact_id, sources, reasons):
    key = hashlib.sha256(fact_id.encode("utf-8")).hexdigest()[:24]
    return Flag(key=AUDIT_PREFIX + key, title=f"Fact did not audit: {fact_id}",
                detail="; ".join(reasons) + ". Fiona: Can you verify this fact against its evidence?",
                sources=sources, priority="Hold", decision="pending")


def audit_facts(facts: list[Fact], *, data=None, records: Path | None = None) -> list[Flag]:
    if not facts:
        return []
    if data is None:
        flat = ROOT / "data"
        data = flat / "pack" if (flat / "pack/clients").is_dir() else flat
    raw = RawSources(data)
    close_records = {}
    close_errors = []
    for period in ("worked", "open"):
        try:
            close_records.update(load_close(period, data=data).records)
        except CLOSE_READ_ERRORS as error:
            close_errors.append(f"{period}: {error}")
    ingest_records = _read_ingest(records)
    flags = []
    for index, fact in enumerate(facts, 1):
        fact_id = str(fact.get("id", f"row {index}")) if isinstance(fact, dict) else f"row {index}"
        refs = fact.get("sources") if isinstance(fact, dict) else None
        if not isinstance(refs, list) or not refs or not all(isinstance(ref, str) and ref for ref in refs):
            evidence = [ref for ref in refs if isinstance(ref, str) and ref] if isinstance(refs, list) else []
            flags.append(_flag(fact_id, evidence, ["fact has missing or invalid source refs"]))
            continue
        reasons = []
        sources = []
        for ref in refs:
            try:
                sources.append(raw.read(*_location(ref, close_records, ingest_records, close_errors)))
            except READ_ERRORS as error:
                reasons.append(f"source {ref!r}: {error}")
        if not reasons:
            try:
                expected = _recompute(fact, sources)
                actual = fact["value"]
                if isinstance(actual, str):
                    matches = isinstance(expected, str) and expected == actual
                else:
                    tolerance = PENNY if fact["unit"] == "GBP" else Decimal(0)
                    matches = abs(_number(expected) - _number(actual)) <= tolerance
                if not matches:
                    reasons.append(f"reported {actual!r}, recomputed {expected!r}")
            except (KeyError, IndexError, TypeError, ValueError, ArithmeticError, SyntaxError, RecursionError) as error:
                reasons.append(f"cannot recompute: {error}")
        if reasons:
            flags.append(_flag(fact_id, refs, reasons))
    return flags
