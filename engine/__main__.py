"""python -m engine: run every engine module on the real pack and write out/facts.json and out/flags.json."""
from engine import advice_flags, cash_bridge, receivables, scenario
from engine.base import flag_from_issue, load_close, write_outputs

MODULES = (cash_bridge, receivables, scenario, advice_flags)


def main():
    close = load_close()
    facts, flags = [], [flag_from_issue(issue) for issue in close.issues.values()]
    for module in MODULES:
        more_facts, more_flags = module.run(close)
        facts += more_facts
        flags += more_flags
    write_outputs(facts, flags)
    print(f"Wrote {len(facts)} facts and {len(flags)} flags to out/")


if __name__ == "__main__":
    main()
