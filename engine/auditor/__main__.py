import argparse
import json
import sys
from decimal import Decimal
from pathlib import Path

from engine.base import ROOT

from . import AUDIT_PREFIX, audit_facts


def _array(path):
    result = json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)
    if not isinstance(result, list):
        raise ValueError(f"{path} must contain a JSON array")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="Recompute engine facts from cited raw source files.")
    parser.add_argument("--data", type=Path, help="extracted data pack root")
    parser.add_argument("--out", type=Path, default=ROOT / "out", help="facts/flags/records directory")
    args = parser.parse_args(argv)
    try:
        facts_path = args.out / "facts.json"
        if not facts_path.is_file():
            facts_path = args.out / "stubs/facts.json"
        facts = _array(facts_path)
        flags = audit_facts(facts, data=args.data, records=args.out / "records.jsonl")
        flags_path = args.out / "flags.json"
        previous = _array(flags_path) if flags_path.exists() else []
        others = [flag for flag in previous if not flag["key"].startswith(AUDIT_PREFIX)]
        # This CLI owns only auditor flags, not the fact input or other modules' flags.
        flags_path.write_text(json.dumps(others + flags, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"Audit could not run: {error}", file=sys.stderr)
        return 2
    print(f"Audited {len(facts)} fact(s): {len(flags)} flagged.")
    return int(bool(flags))


if __name__ == "__main__":
    sys.exit(main())
