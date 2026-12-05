"""Per-question calculation ledger. Pass the question's fact mapping to Ledger.

register returns a derived ID; get returns an entry (or None), and resolve
returns a stored or derived value (or raises KeyError). to_list exports rows
in registration order, encoding Decimal values as lossless JSON strings.
"""
from decimal import Decimal

from agent import narrator


class Ledger:
    def __init__(self, facts=None):
        self.facts = narrator.load_facts() if facts is None else facts
        self._derived = {}
        self._next = 1

    def register(self, value, op, input_ids, sources=(), *, unit=None):
        """Keep the union of record sources and any sources inherited from inputs."""
        input_ids, sources = list(input_ids), list(sources)
        for input_id in input_ids:
            entry = self.get(input_id)
            if entry is not None:
                sources.extend(entry.get("sources", ()))
        while True:
            fact_id = f"d{self._next}"
            self._next += 1
            if fact_id not in self.facts:
                break
        entry = {"id": fact_id, "value": value, "op": op, "input_ids": input_ids,
                 "sources": list(dict.fromkeys(sources))}
        if unit is not None:
            entry["unit"] = unit
        self._derived[fact_id] = entry
        return fact_id

    def add(self, entry):
        """Register a derived entry under its own stable id (used by agent.query tools)."""
        self._derived[entry["id"]] = entry
        return entry["id"]

    def get(self, fact_id):
        return self._derived.get(fact_id, self.facts.get(fact_id))

    def resolve(self, fact_id):
        entry = self.get(fact_id)
        if entry is None:
            raise KeyError(fact_id)
        return entry["value"]

    def to_list(self):
        return [{**entry, "value": str(entry["value"]) if isinstance(entry["value"], Decimal) else entry["value"]}
                for entry in self._derived.values()]
