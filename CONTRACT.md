# CONTRACT.md

The only formats allowed.

| File | Shape | Written by |
|------|-------|------------|
| `out/records.jsonl` | Starter transaction shape, every row has `source.file` and `source.row` | ingest |
| `out/documents.jsonl` | Pack `schema/document.schema.json` | ingest |
| `out/messages.jsonl` | Pack `schema/message.schema.json` | ingest |
| `out/facts.json` | `{id, label, period, value, sources: [record ids], method}` | engine |
| `out/flags.json` | `{id, title, evidence: [ids], rule, question, ask: Fiona or Maya, status}` | engine |
| `out/decisions.json` | `{flag_id, decision, by, at}` | app |
