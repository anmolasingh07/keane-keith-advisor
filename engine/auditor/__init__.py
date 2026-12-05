import ast
import calendar
import csv
import hashlib
import json
import operator
import re
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP
from pathlib import Path
from zipfile import BadZipFile

from openpyxl.utils.exceptions import InvalidFileException
from pypdf.errors import PdfReadError

from engine.base import ROOT, Fact, Flag, load_close

from .sources import RawSources, Source


PENNY = Decimal("0.01")
AUDIT_PREFIX = "auditor:"
ARITHMETIC = {
    ast.Add: operator.add, ast.Sub: operator.sub,
    ast.Mult: operator.mul, ast.Div: operator.truediv,
}
READ_ERRORS = (OSError, ValueError, KeyError, IndexError, TypeError,
               BadZipFile, InvalidFileException, PdfReadError, csv.Error)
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
        return (_number(str(source.fields["credit_amount"] or "").strip() or 0)
                - _number(str(source.fields["debit_amount"] or "").strip() or 0))
    if name == "fx_fee":
        title = source.fields["transaction_description"]
        match = re.search(r"\bLESS £?([\d,]+(?:\.\d{2})?) FEE\b", title, re.I)
        if match:
            return _number(match[1])
        raise ValueError("no explicit GBP fee in the bank description")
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
        stamp = value[:-1] + "+00:00" if value.endswith("Z") else value
        return datetime.fromisoformat(stamp).date().isoformat()


def _date(value):
    return date.fromisoformat(_iso_date(value))


def _days(value):
    number = _number(value)
    if number != number.to_integral_value():
        raise ValueError("expected a whole number of days")
    return int(number)


def _pennies(value, rounding=ROUND_HALF_UP):
    return _number(value).quantize(PENNY, rounding=rounding)


def _market_client(path):
    for parent in path.parents:
        if parent.name == "larkhall" and parent.parent.name == "this-week":
            return parent.parent.parent / "clients/larkhall"
    return path.parent.parent


def _market(sources, kind):
    card = hot_card = cash = Decimal(0)
    market_dates = set()
    market_names = set()
    exports = set()
    unlabeled = False
    clients = set()
    cash_sources = []
    for source in sources:
        fields = source.fields
        if "net_sales" in fields:
            market_dates.add(_date(_field(source, "date")))
            exports.add(source.path)
            if location := (fields.get("location") or "").strip():
                market_names.add(location)
            else:
                unlabeled = True
            clients.add(_market_client(source.path))
            gross = _number(_field(source, "net_sales"))
            card += gross
            if fields["category"] == "Hot Drinks":
                hot_card += gross
            elif fields["category"] != "Coffee Beans":
                raise ValueError("unexpected TillPoint category")
        else:
            cash_sources.append(source)
    if len(market_dates) != 1 or len(market_names) > 1 or len(clients) != 1 or len(cash_sources) > 1:
        raise ValueError("market calculation needs one market and day's TillPoint rows and at most one cash source")
    if unlabeled and (len(exports) != 1 or next(iter(clients)).name != "larkhall"):
        raise ValueError("cannot determine a single market for unlabeled TillPoint rows")
    if kind in {"market_fee", "market_bean_fee"}:
        if cash_sources:
            raise ValueError("market fee calculation accepts only TillPoint item rows")
        fee = _pennies(card * Decimal("0.0175"))
        return fee * (card - hot_card) / card if kind == "market_bean_fee" and card else fee
    if cash_sources:
        [source], [market_day], [client] = cash_sources, market_dates, clients
        market = next(iter(market_names), "Brixton Saturday Market")
        if _market_client(source.path) != client:
            raise ValueError("cash source belongs to a different market client")
        description = source.fields.get("transaction_description", "").strip().upper()
        if description == "CASH DEPOSIT BRANCH MARKET" and market == "Brixton Saturday Market":
            calendar_path = client.parent.parent / "reference/bank-holidays.json"
            events = json.loads(calendar_path.read_text(encoding="utf-8"))["england-and-wales"]["events"]
            holidays = {_date(event["date"]) for event in events}
            settlement = market_day + timedelta(days=1)
            while settlement.weekday() >= 5 or settlement in holidays:
                settlement += timedelta(days=1)
            due = max(market_day + timedelta(days=3), settlement)
            if _date(_field(source, "transaction_date")) != due:
                raise ValueError("cash deposit date does not match the cited market day")
            cash = _number(_field(source, "bank_amount"))
        elif source.market_title.startswith(market + " "):
            if _date(_field(source, "A")) != market_day:
                raise ValueError("cash-tin date does not match the cited market day")
            cash = _number(_field(source, "C"))
        else:
            raise ValueError("cash source does not identify the cited market")
    hot_cash = _pennies(cash * hot_card / card) if card else Decimal(0)
    vat = _pennies((hot_card + hot_cash) / 6)
    return vat if kind == "market_vat" else card + cash - vat


def _loan_part(period, sources, kind):
    schedule = [source for source in sources if "loan_rows" in source.fields]
    bank = [source for source in sources if source not in schedule]
    matched = [(opening, payment, interest, capital, closing)
               for source in schedule
               for when, opening, payment, interest, capital, closing in source.fields["loan_rows"]
               if _iso_date(when)[:7] == period]
    if len(matched) != 1 or not bank:
        raise ValueError("loan calculation needs one schedule row for the month and a bank repayment")
    opening, payment, interest, capital, closing = matched[0]
    if opening - capital != closing or interest + capital != payment:
        raise ValueError("loan schedule figures do not reconcile")
    if any(not _field(source, "transaction_description").upper().startswith("ALDERWAY BUSINESS FIN")
           or _iso_date(_field(source, "transaction_date"))[:7] != period for source in bank):
        raise ValueError("bank repayment is not for the cited loan and month")
    if any(source.path.parent.parent != schedule[0].path.parent.parent for source in bank):
        raise ValueError("loan schedule and repayment are for different clients")
    if sum((_number(_field(source, "bank_amount")) for source in bank), Decimal(0)) != -payment:
        raise ValueError("loan payment does not match the bank repayment")
    return -interest if kind == "loan_interest" else -capital


def _bag_counts(description):
    counts = Counter()
    for count, weight, unit in re.findall(r"(?:(\d+)\s*[x×]\s*)?([\d.]+)\s*(kg|g)\b", description, re.I):
        kg = _number(weight) / (1000 if unit.lower() == "g" else 1)
        if kg <= 0:
            raise ValueError("bag weight must be positive")
        counts[kg] += int(count or 1)
    if not counts:
        raise ValueError("no bag weights in the cited description")
    return counts


def _pressmark(source, sku):
    pattern = rf"^{re.escape(sku)}[ \t]*\n([^\n]+)\n[ \t]*£([\d,.]+)"
    rows = re.findall(pattern, _field(source, "text"), re.M)
    if len(rows) != 1:
        raise ValueError("Pressmark price list must cite exactly one matching SKU")
    description, price = rows[0]
    lot = re.search(r"\bper ([\d,]+)\b", description)
    weights = _bag_counts(description)
    if not lot or len(weights) != 1:
        raise ValueError("Pressmark SKU must have a bag size and pack count")
    return next(iter(weights)), _number(price) / _number(lot[1])


def _bag_cost(description, source, proxy):
    sizes = dict(_pressmark(source, sku) for sku in ("PM-1KG-VLV", "PM-250G-VLV"))
    if proxy == "2x250g":
        sizes[Decimal(".5")] = 2 * sizes[Decimal(".25")]
    elif proxy is not None:
        raise ValueError("unsupported packaging proxy")
    return sum((count * sizes[kg] for kg, count in _bag_counts(description).items()), Decimal(0))


def _stripe_fees(sources):
    fees = Decimal(0)
    identities = set()
    for source in sources:
        ident = _field(source, "balance_transaction_id")
        fields = source.fields
        if (ident in identities or "automatic_payout_id" in fields
                or fields.get("currency", "").lower() != "gbp"
                or fields.get("reporting_category") not in {"charge", "refund", "dispute"}):
            raise ValueError("Stripe fees need unique GBP activity rows, not payouts")
        fee = _number(_field(source, "fee"))
        if _number(_field(source, "gross")) - fee != _number(_field(source, "net")):
            raise ValueError("Stripe fee does not reconcile to gross less net")
        identities.add(ident)
        fees += fee
    return fees


def _cash_minimum(opening, first, last, flows):
    start, end = _date(first), _date(last)
    if start > end:
        raise ValueError("cash forecast starts after its end")
    deltas = {}
    for when, amount in flows:
        if start <= when <= end:
            deltas[when] = deltas.get(when, Decimal(0)) + amount
    balance = _number(opening)
    low = None
    for when in sorted({start, *deltas}):
        balance += deltas.get(when, Decimal(0))
        if low is None or balance < low[0]:
            low = (balance, when.isoformat())
    return low


def _literal(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    raise ValueError("expected a quoted name or ISO date")


def _source_index(node):
    if isinstance(node, ast.Name) and (match := re.fullmatch(r"r([1-9]\d*)", node.id)):
        return int(match[1]) - 1
    raise ValueError("expected a source position, such as r1")


def _evaluate_arithmetic(node, evaluate):
    pending = [(node, False)]
    values = []
    while pending:
        current, combine = pending.pop()
        if combine:
            right, left = values.pop(), values.pop()
            values.append(ARITHMETIC[type(current.op)](left, right))
        elif isinstance(current, ast.BinOp) and type(current.op) in ARITHMETIC:
            pending.extend(((current, True), (current.right, False), (current.left, False)))
        else:
            values.append(_number(evaluate(current)))
    return values[0]


def _evidenced_literal(sources, expected, normalize):
    for source in sources:
        for value in source.fields.values():
            try:
                if normalize(value) == expected:
                    return expected
            except (ArithmeticError, TypeError, ValueError):
                continue
    raise ValueError("date() or zero() literal requires a matching cited field; use assumption: for declared inputs")


def _calculate(node, sources, lookup):
    def evaluate(expr):
        return _calculate(expr, sources, lookup)

    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        return _field(sources[_source_index(node.value)], node.attr)
    if isinstance(node, ast.BinOp) and type(node.op) in ARITHMETIC:
        return _evaluate_arithmetic(node, evaluate)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_number(evaluate(node.operand))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        operation = node.func.id
        if operation == "zero" and not node.args:
            return _evidenced_literal(sources, Decimal(0), _number)
        if operation == "count" and not node.args:
            return Decimal(len(sources))
        if operation in {"market_net", "market_vat", "market_fee", "market_bean_fee"} and node.args:
            indexes = [_source_index(arg) for arg in node.args]
            if len(set(indexes)) != len(indexes):
                raise ValueError("market calculation cannot count a source twice")
            return _market([sources[index] for index in indexes], operation)
        if operation in {"loan_interest", "loan_capital"} and len(node.args) >= 3:
            period, *inputs = node.args
            indexes = [_source_index(arg) for arg in inputs]
            if len(indexes) != len(set(indexes)):
                raise ValueError("loan calculation cannot count a source twice")
            return _loan_part(_literal(period), [sources[index] for index in indexes], operation)
        if operation == "stripe_fees" and node.args:
            return _stripe_fees([sources[_source_index(arg)] for arg in node.args])
        if operation == "bag_cost" and len(node.args) in {2, 3}:
            description, catalog, *proxy = node.args
            return _bag_cost(evaluate(description), sources[_source_index(catalog)],
                             evaluate(proxy[0]) if proxy else None)
        if operation in {"cash_min", "cash_min_date", "cash_delta"} and len(node.args) >= 3:
            opening, start, end, *flows = [evaluate(arg) for arg in node.args]
            if operation == "cash_delta":
                start, end = _date(start), _date(end)
                return sum((amount for when, amount in flows if start <= when <= end), _number(opening))
            return _cash_minimum(opening, start, end, flows)[operation == "cash_min_date"]
        if operation in {"cash_in", "cash_out"} and len(node.args) >= 2:
            start, end, *flows = [evaluate(arg) for arg in node.args]
            start, end = _date(start), _date(end)
            sign = 1 if operation == "cash_in" else -1
            return sum((sign * amount for when, amount in flows
                        if start <= when <= end and sign * amount > 0), Decimal(0))
        if operation in {"min", "max"} and node.args:
            values = [_number(evaluate(arg)) for arg in node.args]
            return min(values) if operation == "min" else max(values)
        if len(node.args) == 2:
            first, second = node.args
            if operation == "pressmark":
                return _pressmark(sources[_source_index(first)], _literal(second))[1]
            if operation == "wire_fee":
                bank, waybill = (sources[_source_index(arg)] for arg in node.args)
                invoice = _field(waybill, "shipment_invoice")
                description = _field(bank, "transaction_description").upper()
                if invoice not in re.findall(r"\bLCR-\d+\b", description) or _field(bank, "bank_amount") <= 0:
                    raise ValueError("wire receipt does not match the cited waybill invoice")
                return _field(bank, "fx_fee")
            if operation == "days_between":
                return (_date(evaluate(first)) - _date(evaluate(second))).days
            if operation == "add_days":
                return (_date(evaluate(first)) + timedelta(days=_days(evaluate(second)))).isoformat()
            if operation == "flow":
                return _date(evaluate(first)), _number(evaluate(second))
            if operation == "next_annual":
                month_day = datetime.strptime(f"{evaluate(first)} 2000", "%d %B %Y")
                anchor = _date(evaluate(second))
                year = anchor.year + ((month_day.month, month_day.day) < (anchor.month, anchor.day))
                return date(year, month_day.month, month_day.day).isoformat()
        if len(node.args) == 1:
            arg = node.args[0]
            if operation == "bag_kg":
                return sum((kg * count for kg, count in _bag_counts(evaluate(arg)).items()), Decimal(0))
            if operation == "price_kg":
                if match := re.fullmatch(r"£([\d,.]+)/kg", evaluate(arg)):
                    return _number(match[1])
                raise ValueError("expected a quoted GBP/kg price")
            if operation == "percent":
                return _number(evaluate(arg)) / 100
            if operation == "bacs_fee":
                if re.search(r"\bpaid by Faster Payment or BACS\b", evaluate(arg), re.I):
                    return Decimal(0)
                raise ValueError("cited source does not identify payment via Faster Payment or BACS")
            if operation == "fact":
                return lookup(_literal(arg))
            if operation == "date":
                expected = date.fromisoformat(_literal(arg)).isoformat()
                return _evidenced_literal(sources, expected, _iso_date)
            if operation == "sum" and isinstance(arg, ast.Name):
                return sum((_number(_field(source, arg.id)) for source in sources), Decimal(0))
            if operation == "iso_date":
                return _iso_date(evaluate(arg))
            if operation == "month_weekday_count":
                when = _date(evaluate(arg))
                return sum(bool(week[when.weekday()]) for week in
                           calendar.Calendar().monthdayscalendar(when.year, when.month))
            if operation in {"abs", "pennies", "ceil_penny", "remaining", "positive"}:
                value = _number(evaluate(arg))
                return {
                    "abs": abs, "pennies": _pennies,
                    "ceil_penny": lambda n: _pennies(n, ROUND_CEILING),
                    "remaining": lambda n: Decimal(1) - n,
                    "positive": lambda n: max(Decimal(0), n),
                }[operation](value)
    raise ValueError("unsupported calculation; use cited fields and documented operations")


def _recompute(fact, sources, lookup, raw):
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
    if method == "bank.vat_paid":
        paths = {source.path for source in sources}
        if len(paths) != 1:
            raise ValueError("VAT payment check needs citations from one monthly bank file")
        path = paths.pop()
        if path.parent.name != "bank" or path.suffix.lower() != ".csv" or path.stem != fact["period"]:
            raise ValueError("bank file does not match the VAT payment month")
        rows = raw.csv_rows(path, strict=True)
        if not rows:
            raise ValueError("bank statement has no transaction rows")
        total = Decimal(0)
        columns = ("transaction_date", "transaction_description", "credit_amount", "debit_amount")
        for row, fields in rows.items():
            if any(fields.get(column) is None for column in columns) or None in fields:
                raise ValueError(f"incomplete or malformed bank statement row {row}")
            month = _iso_date(fields["transaction_date"])[:7]
            amount = _field(Source(path, fields), "bank_amount")
            if fields["transaction_description"].strip().upper() == "HMRC VAT" and month == fact["period"]:
                total += min(Decimal(0), amount)
        return total
    if isinstance(method, str):
        if match := re.fullmatch(r"days:\s*(\d{4}-\d\d-\d\d)\s*-\s*(r[1-9]\d*\.date)(?:\s*#.*)?", method):
            if fact["unit"] != "days":
                raise ValueError("days method requires unit 'days'")
            value = _calculate(ast.parse(match[2], mode="eval").body, sources, lookup)
            return (date.fromisoformat(match[1]) - _date(value)).days
        if match := re.fullmatch(r"assumption:\s*(r[1-9]\d*\.[A-Za-z_][A-Za-z_0-9]*)(?:\s*#.*)?", method):
            return _calculate(ast.parse(match[1], mode="eval").body, sources, lookup)
        if method.startswith("calc:"):
            tree = ast.parse(method.removeprefix("calc:").strip(), mode="eval")
            return _calculate(tree.body, sources, lookup)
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
    close_records.update(raw.supplemental_locations())
    flags = []
    index_by_id = {}
    for index, fact in enumerate(facts):
        if isinstance(fact, dict) and isinstance(fact.get("id"), str):
            index_by_id.setdefault(fact["id"], []).append(index)
    prepared = {}
    for index, fact in enumerate(facts, 1):
        fact_id = str(fact.get("id", f"row {index}")) if isinstance(fact, dict) else f"row {index}"
        refs = fact.get("sources") if isinstance(fact, dict) else None
        if not isinstance(refs, list) or not refs or not all(isinstance(ref, str) and ref for ref in refs):
            evidence = [ref for ref in refs if isinstance(ref, str) and ref] if isinstance(refs, list) else []
            prepared[index - 1] = (fact_id, evidence, [], ["fact has missing or invalid source refs"])
            continue
        reasons = []
        sources = []
        seen = {}
        for ref in refs:
            try:
                source = raw.read(*_location(ref, close_records, ingest_records, close_errors))
                location = (source.path, source.locator)
                if location in seen:
                    reasons.append(f"duplicate source refs {seen[location]!r} and {ref!r} cite the same location")
                    continue
                seen[location] = ref
                sources.append(source)
            except READ_ERRORS as error:
                reasons.append(f"source {ref!r}: {error}")
        prepared[index - 1] = (fact_id, refs, sources, reasons)

    verified = {}
    active = set()

    def verify(index):
        if index in verified:
            return verified[index]
        if index in active:
            raise ValueError("cyclic fact dependency")
        if index not in prepared or prepared[index][3]:
            raise ValueError("fact does not have valid, readable sources")
        fact = facts[index]
        _, refs, sources, _ = prepared[index]

        def lookup(key):
            matches = index_by_id.get(key, [])
            if len(matches) != 1:
                raise ValueError(f"missing or ambiguous fact dependency {key!r}")
            target = matches[0]
            if target not in prepared or not set(prepared[target][1]).issubset(refs):
                raise ValueError(f"fact dependency {key!r} needs its sources cited here, too")
            return verify(target)

        active.add(index)
        try:
            expected = _recompute(fact, sources, lookup, raw)
            actual = fact["value"]
            if isinstance(actual, str):
                matches = isinstance(expected, str) and expected == actual
                result = expected
            else:
                assumption = fact["method"].startswith("assumption:")
                tolerance = PENNY if fact["unit"] == "GBP" and not assumption else Decimal(0)
                result = _number(expected)
                matches = abs(result - _number(actual)) <= tolerance
            if not matches:
                raise ValueError(f"reported {actual!r}, recomputed {expected!r}")
            verified[index] = result
            return result
        finally:
            active.remove(index)

    for index, (fact_id, refs, _, reasons) in prepared.items():
        if not reasons:
            try:
                verify(index)
            except READ_ERRORS + (ArithmeticError, SyntaxError, RecursionError) as error:
                reasons.append(f"cannot recompute: {error}")
        if reasons:
            flags.append(_flag(fact_id, refs, reasons))
    return flags
