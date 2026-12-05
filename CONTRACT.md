# CONTRACT.md

The only formats allowed.

| File | Shape | Written by |
|------|-------|------------|
| `out/records.jsonl` | Starter transaction shape, every row has `source.file` and `source.row` | ingest |
| `out/documents.jsonl` | Pack `schema/document.schema.json` | ingest |
| `out/messages.jsonl` | Pack `schema/message.schema.json` | ingest |
| `out/facts.json` | Array of [engine Facts](engine/CONTRACT.md#facts) | engine |
| `out/flags.json` | Array of [engine Flags](engine/CONTRACT.md#flags) | engine |
| `out/decisions.json` | `{flag_id, decision, by, at}` | app |

engine Facts and Flags cite close.py source refs (Close.records keys) in `sources`; out/records.jsonl from ingest is only for sources close.py does not read yet (payroll, loan schedule, Cafes tab, messages).
