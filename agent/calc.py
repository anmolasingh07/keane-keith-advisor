"""Deterministic arithmetic over fact and derived IDs, recorded in a Ledger."""
from decimal import Decimal, ROUND_HALF_UP


OPS = ("sum", "difference", "ratio", "share", "growth", "rank", "max", "min", "average")
CALC_TOOL = {
    "name": "calc",
    "description": (
        "Calculate over stored or derived fact IDs. Difference subtracts second from first; ratio divides first by "
        "second; share is first as a percentage of second; growth is percentage change from first to second. "
        "Rank returns input IDs in descending value order. Numeric results have two decimal places."
    ),
    "input_schema": {
        "type": "object",
        "properties": {"op": {"type": "string", "enum": list(OPS)},
                       "ids": {"type": "array", "items": {"type": "string"}, "minItems": 1}},
        "required": ["op", "ids"],
        "additionalProperties": False,
    },
}


def calc(op, ids, ledger):
    """Return the registered entry; rank is stable for ties and its value is an ID list."""
    if op not in OPS:
        raise ValueError(f"Unknown calculation: {op}")
    if not isinstance(ids, (list, tuple)) or not ids or any(not isinstance(i, str) for i in ids):
        raise ValueError("Calculation requires a nonempty list of fact IDs")
    if op in ("difference", "ratio", "share", "growth") and len(ids) != 2:
        raise ValueError(f"{op} requires exactly two fact IDs")
    entries = [ledger.get(i) for i in ids]
    values = []
    for i in ids:
        raw = ledger.resolve(i)
        if not isinstance(raw, (int, float, Decimal)) or isinstance(raw, bool):
            raise ValueError(f"{i} is not numeric")
        value = Decimal(str(raw))
        if not value.is_finite():
            raise ValueError(f"{i} is not finite")
        values.append(value)

    units = {entry.get("unit", "") for entry in entries}
    unit = units.pop() if len(units) == 1 else ""
    if op == "rank":
        value = [i for i, _ in sorted(zip(ids, values), key=lambda pair: pair[1], reverse=True)]
        unit = None
    else:
        if op == "sum":
            value = sum(values)
        elif op == "difference":
            value = values[0] - values[1]
        elif op in ("ratio", "share", "growth"):
            numerator, denominator = values
            if op == "growth":
                numerator, denominator = values[1] - values[0], values[0]
            if not denominator:
                raise ValueError(f"{op} has a zero denominator")
            value = numerator / denominator * (1 if op == "ratio" else 100)
            unit = "" if op == "ratio" else "%"
        elif op == "max":
            value = max(values)
        elif op == "min":
            value = min(values)
        else:
            value = sum(values) / len(values)
        value = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return ledger.get(ledger.register(value, op, ids, unit=unit))
