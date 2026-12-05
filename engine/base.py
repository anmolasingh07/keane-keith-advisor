import json
from decimal import Decimal
from functools import cache
from pathlib import Path
from threading import Lock
from typing import Literal, TypedDict

from close import Close


ROOT = Path(__file__).resolve().parents[1]
Period = Literal["open", "worked"]
_close_lock = Lock()


class Fact(TypedDict):
    id: str
    label: str
    period: str
    value: Decimal | int | float | str
    unit: str
    sources: list[str]
    method: str


class Flag(TypedDict):
    key: str
    title: str
    detail: str
    sources: list[str]
    priority: str
    decision: str


def flag_from_issue(issue: dict) -> Flag:
    return Flag(key=issue["key"], title=issue["title"], detail=issue["detail"],
                sources=list(issue["refs"]), priority=issue["priority"], decision=issue["decision"])


@cache
def _load_close(data: Path, period: Period) -> Close:
    return Close(data, period)


def load_close(period: Period = "open", *, data: str | Path | None = None) -> Close:
    if data is None:
        flat = ROOT / "data"
        nested = flat / "pack"
        data = nested if (nested / "clients").is_dir() else flat
    with _close_lock:
        return _load_close(Path(data).resolve(), period)


def _json_value(value):
    if isinstance(value, Decimal):
        return float(value)
    raise TypeError(f"Unsupported output type: {type(value).__name__}")


def write_outputs(facts: list[Fact], flags: list[Flag], *, out: str | Path = ROOT / "out") -> None:
    files = {
        name: json.dumps(rows, default=_json_value, allow_nan=False, indent=2) + "\n"
        for name, rows in (("facts.json", facts), ("flags.json", flags))
    }
    folder = Path(out)
    folder.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (folder / name).write_text(content, encoding="utf-8")
