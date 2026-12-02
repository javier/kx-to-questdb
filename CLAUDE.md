# kx-to-questdb

A kdb+ to QuestDB migration agent: a Claude Code plugin with skills, a
translator agent and deterministic scripts, validated by a shadow query
harness.

If `CLAUDE.local.md` exists, read it too (local notes, not in git).

## Hard rules

- Everything committed here is public: file contents, commit messages and
  authors. Internal notes, infrastructure details (accounts, instance ids,
  keys, addresses) and anything not cleared for public reading stay in
  `local/` or `CLAUDE.local.md`, both gitignored. `INFRA.example.md` is the
  template for `local/INFRA.md`.
- Do not install or run KDB-X or PyKX.
- Never vendor or copy code from unlicensed repos (for example
  `KxSystems/kdb-tick`, `kxkdb`). Read them for idioms only, then write
  original code.
- Apache 2.0 and CC-BY KxSystems repos (`kx-skills`, `docs`, `wiki`,
  `javakdb`, `arrowkdb`, `taq`, `datagen`, `kdb-x-mcp-server`) may be used,
  with attribution as their licences require.
- Never publish kdb+ vs QuestDB performance comparisons.
- The model never moves data itself; mechanical work goes in deterministic
  scripts.

## QuestDB target conventions

- Ingest and query with QWP clients (`ws::addr=host:9000;`). Do not propose
  ILP or PGWire as the target path; they only describe a customer's current
  setup.
- Only port 9000 is needed (console, REST, QWP). Skip 8812 unless a
  PG-compatible tool is involved, and 9003 unless a health check endpoint is;
  metrics come from SQL (`sys.metrics`).
- QuestDB returns rows in designated timestamp order, ties in arrival order.
  Plain translated selects need no ORDER BY. kdb tables are usually sorted
  `sym, time` on disk (`parted` sym), so add `ORDER BY sym, ts` only where
  the source order matters. Load fixtures in source row order so ties match.
