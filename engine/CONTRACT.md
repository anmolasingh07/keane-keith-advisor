# Engine contract

Use `load_close("open")` for September–November 2026 and `load_close("worked")` for June–August 2026. Both use `data/pack/` when `data/pack/clients/` exists, otherwise `data/`. Pass `data=` to override the default. The loader shares one `Close` per resolved pack path and period in each process. Treat it as read-only and use a fresh process to read new files.

The [root contract](../CONTRACT.md) defines when to use ingest records. Both Facts and Flags cite `Close.records` keys in `sources`.

## Facts

`Fact`: `{id, label, period, value, unit, sources, method}`.

- Use a stable, module-prefixed `id`, a human-readable `label` and an explicit `period` (for example, `2026-09` or `2026-09/2026-11`).
- `value` is a number or string (such as an ISO date), and `unit` names the measurement (for example, `GBP`, `kg` or `date`). Keep money as `Decimal` during computation and round as the calculation requires; the writer emits JSON numbers.
- `sources` is a list of keys in the matching `Close.records`. Each key resolves to `(file, locator, content)`, where the locator identifies the source row, page or cell. Cite the records behind each number; `method` describes how to recompute it and distinguishes assumptions from observations.

## Flags

`Flag`: `{key, title, detail, sources, priority, decision}`. Use `flag_from_issue(issue)` to convert an existing `Close.issues` entry to a Flag without modifying the original issue. New flags begin with `decision: "pending"`. Use `detail` to explain the evidence and, when asking for review, name Fiona or Maya and state one question.

## Writing outputs

Call `write_outputs(facts, flags)` with the combined module results. It replaces `out/facts.json` and `out/flags.json` with UTF-8 JSON arrays, including empty arrays when there are no results. Modules return their own results to the caller rather than replacing each other's outputs. `out/stubs/` contains valid empty arrays for consumers before the engine has run.
