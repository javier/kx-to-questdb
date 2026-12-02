---
name: load
description: Load a planned kdb+ export into QuestDB and verify it column by column against the export files. Second step of a kdb+ to QuestDB migration, after assess.
argument-hint: "[tables] [--replace]"
---

# Load and verify

Run from the migration directory, in this order. Each step is a script; do
not move or edit data any other way.

1. Restage files QuestDB cannot read as they are (q CSV, guid bytes,
   nullable small ints, integer lists). Skips files already staged:

   ```
   kdbmig run stage --manifest manifest.json [--tables a,b]
   ```

2. Create and fill the tables with server-side SQL (`INSERT ... SELECT FROM
   read_parquet`), in partition date and file order so rows with equal
   timestamps keep the export's order. `--replace` drops existing tables.
   `--dry-run` prints the SQL to review first.

   ```
   kdbmig run load --manifest manifest.json [--tables a,b] [--replace]
   ```

3. Verify: recomputes per-column statistics from the export with the same
   conversions and compares them with QuestDB (exact checksums for integers
   and temporals, row counts, null counts, distinct symbols, string
   lengths, float sums):

   ```
   kdbmig run verify_load --manifest manifest.json --json verify.json
   ```

`VERIFY OK` is the gate for the next step. On a mismatch, find the cause in
the conversion (load.py `expr`, verify_load.py `convert`, or the plan in
manifest.json) and fix the script or the override, then reload. Never patch
data in QuestDB to make verification pass.

Record row counts and the verify result in STATUS.md.

For very large exports, load a few dates first (`--tables`, or a manifest
from a smaller export directory), verify, then load the rest.
