"""Run the available engine producers on the Larkhall data pack."""
from importlib import import_module

from engine.base import ROOT, flag_from_issue, load_close, write_outputs
from engine.headline import write_headline


PRODUCERS = (
    ("cash_bridge", "run", "pair"),
    ("cash_bridge", "build_bridge", "bridge"),
    ("receivables", "build_receivables", "pair"),
    ("pnl", "build", "pair"),
    ("unit_economics", "build", "pair"),
    ("scenario", "run", "pair"),
    ("advice_flags", "build_flags", "flags"),
)


def main(*, out=ROOT / "out"):
    close = load_close()
    facts, flags = [], [flag_from_issue(issue) for issue in close.issues.values()]
    for name, entry_point, result_type in PRODUCERS:
        module_name = f"engine.{name}"
        try:
            module = import_module(module_name)
        except ModuleNotFoundError as error:
            if error.name != module_name:
                raise
            print(f"Skipping {module_name}: module not available.")
            continue
        build = getattr(module, entry_point, None)
        if not callable(build):
            print(f"Skipping {module_name}: no {entry_point} entry point.")
            continue
        result = build(close)
        if result_type == "flags":
            flags.extend(result)
        elif result_type == "bridge":
            facts.extend(result.facts)
            flags.extend(result.flags)
        else:
            more_facts, more_flags = result
            facts.extend(more_facts)
            flags.extend(more_flags)
    write_outputs(facts, flags, out=out)
    write_headline(out=out)
    print(f"Wrote {len(facts)} facts, {len(flags)} flags and headline.json to {out}/")


if __name__ == "__main__":
    main()
