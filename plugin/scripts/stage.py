#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["pyarrow==26.0.1"]
# ///
"""Restage export files that QuestDB's read_parquet cannot load as they are.

For every manifest file entry with a `staged` path: q CSV sources are parsed
with their q types into Parquet, and Parquet columns with a `stage` step are
rewritten (guid bytes to text, nullable small ints widened, integer lists
to double lists, unsigned 64-bit to signed). Streams in batches; the source
is never modified.

Usage: uv run stage.py --manifest manifest.json [--tables a,b] [--force]
"""
import argparse
import json
import sys
import uuid
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent))
from assess import Q_TO_ARROW  # noqa: E402
from kdbmig import journal  # noqa: E402
from kdbmig.qtypes import parse_q_value  # noqa: E402

BATCH = 1 << 18


def stage_array(arr: pa.Array, kind: str) -> pa.Array:
    if kind == "int32":
        return arr.cast(pa.int32())
    if kind == "int64":
        return arr.cast(pa.int64())
    if kind == "list":
        return arr.cast(pa.list_(pa.float64()))
    if kind == "uuid_string":
        return pa.array([None if b is None else str(uuid.UUID(bytes=b)) for b in arr.to_pylist()], pa.string())
    if kind == "sym_list":
        return pa.array([None if v is None else "".join("`" + s for s in v) for v in arr.to_pylist()],
                        pa.string())
    if kind == "to_string":
        try:
            return arr.cast(pa.string())
        except (pa.ArrowNotImplementedError, pa.ArrowInvalid):
            return pa.array([None if v is None else str(v) for v in arr.to_pylist()], pa.string())
    raise ValueError(f"unknown stage kind {kind}")


def restage_batch(b: pa.RecordBatch, steps: dict) -> pa.RecordBatch:
    """Apply the column rewrites; integer lists also get a length column."""
    cols = [stage_array(b.column(i), steps[nm]) if nm in steps else b.column(i)
            for i, nm in enumerate(b.schema.names)]
    names = list(b.schema.names)
    for nm in [n for n in names if steps.get(n) == "list"]:
        cols.append(pc.list_value_length(b.column(names.index(nm))).cast(pa.int32()))
        names.append(f"{nm}__len")
    return pa.RecordBatch.from_arrays(cols, names=names)


HOUR_NS = 3600 * 10**9


def key_ns(arr: pa.Array) -> pa.Array:
    """A designated-timestamp column as int64 nanoseconds (of the day for a
    time-of-day type, since 1970 for a timestamp): a sort and bucket key."""
    t = arr.type
    if pa.types.is_timestamp(t):
        return arr.cast(pa.timestamp("ns")).cast(pa.int64())
    unit = {"s": 10**9, "ms": 10**6, "us": 10**3, "ns": 1}[t.unit]
    ints = arr.cast(pa.int32() if pa.types.is_time32(t) else pa.int64()).cast(pa.int64())
    return pc.multiply(ints, unit)


def time_order_date(name, entries, root, batches_of, designated, force):
    """Rewrite one date's files in time order. Rows are bucketed by hour into
    temporary files (in export order), each bucket is sorted by the designated
    timestamp with a stable sort (rows with equal timestamps keep export
    order), and the sorted rows are written into the date's staged files in
    entry order, each with as many rows as its source: the manifest's files
    and row counts stay valid, and loading them in order appends in time
    order instead of merging every file into the whole day."""
    dsts = [root / e["staged"] for e in entries]
    if all(d.exists() for d in dsts) and not force:
        return 0, len(entries)
    tmpdir = dsts[0].parent / f".{name}.hours"
    tmpdir.mkdir(parents=True, exist_ok=True)
    buckets, schema = {}, None
    try:
        for e in entries:
            for b in batches_of(e):
                schema = b.schema
                hour = pc.divide(key_ns(b.column(designated)), HOUR_NS).cast(pa.int64())
                hour = pc.if_else(pc.less(hour, 0), 0, hour)
                for h in pc.unique(hour).to_pylist():
                    part = b.filter(pc.equal(hour, h))
                    if h not in buckets:
                        buckets[h] = pq.ParquetWriter(tmpdir / f"{h:06d}.parquet", schema)
                    buckets[h].write_batch(part)
        for w in buckets.values():
            w.close()
        writers = [None] * len(entries)
        i, filled = 0, 0
        for d in dsts:
            d.parent.mkdir(parents=True, exist_ok=True)

        def put(rb):
            nonlocal i, filled
            while rb.num_rows:
                while i < len(entries) and filled == entries[i]["rows"]:
                    if writers[i] is None:
                        writers[i] = pq.ParquetWriter(dsts[i].with_suffix(".tmp"), schema)
                    i, filled = i + 1, 0
                take = min(rb.num_rows, entries[i]["rows"] - filled)
                if writers[i] is None:
                    writers[i] = pq.ParquetWriter(dsts[i].with_suffix(".tmp"), schema)
                writers[i].write_table(rb.slice(0, take))
                filled += take
                rb = rb.slice(take)
        for h in sorted(buckets):
            tbl = pq.read_table(tmpdir / f"{h:06d}.parquet")
            order = pc.sort_indices(key_ns(tbl.column(designated)))  # stable
            put(tbl.take(order))
        for j in range(len(entries)):  # files left empty (more files than rows)
            if writers[j] is None:
                writers[j] = pq.ParquetWriter(dsts[j].with_suffix(".tmp"), schema)
                writers[j].write_table(schema.empty_table())
        for j, w in enumerate(writers):
            w.close()
            dsts[j].with_suffix(".tmp").rename(dsts[j])
    finally:
        for f in tmpdir.glob("*.parquet"):
            f.unlink()
        tmpdir.rmdir()
    return len(entries), 0


def csv_batches(path: Path, qtypes: dict):
    names = list(qtypes)
    reader = pacsv.open_csv(
        path,
        read_options=pacsv.ReadOptions(block_size=1 << 24),
        convert_options=pacsv.ConvertOptions(column_types={n: pa.string() for n in names},
                                             strings_can_be_null=False))
    for b in reader:
        cols = []
        for n in names:
            q = qtypes[n]
            cols.append(pa.array([parse_q_value(v or "", q) for v in b.column(n).to_pylist()],
                                 Q_TO_ARROW.get(q, pa.string())))
        yield pa.RecordBatch.from_arrays(cols, names=names)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--manifest", type=Path, required=True)
    p.add_argument("--tables")
    p.add_argument("--force", action="store_true", help="rewrite staged files that exist")
    a = p.parse_args()
    m = json.loads(a.manifest.read_text())
    root = Path(m["copy_root"])
    only = set(a.tables.split(",")) if a.tables else None
    for name, t in m["tables"].items():
        if (only and name not in only) or t.get("skip"):
            continue
        steps = {c["name"]: c["stage"] for c in t["columns"] if c.get("stage")}
        qtypes = {c["name"]: c["q"] for c in t["columns"] if not c.get("synthetic")}  # as_of: not in the source
        written = kept = 0
        if t.get("time_order"):
            def batches_of(e, t=t, steps=steps, qtypes=qtypes):
                src = root / e["path"]
                it = (csv_batches(src, qtypes) if t["format"] == "csv"
                      else pq.ParquetFile(src).iter_batches(batch_size=BATCH))
                for b in it:
                    yield restage_batch(b, steps)
            dates = {}
            for f in t["files"]:
                dates.setdefault(f.get("date"), []).append(f)
            for d, entries in dates.items():
                w, k = time_order_date(name, entries, root, batches_of, t["designated"], a.force)
                written, kept = written + w, kept + k
                print(f"{name}: {d or 'table'}: {sum(e['rows'] for e in entries):,} rows "
                      f"{'kept' if k else 'staged in time order'} -> {len(entries)} file(s)", flush=True)
            journal.record("stage", "rewrite in time order", subject=f"table:{name}",
                           output={"files_written": written, "files_kept": kept, "column_rewrites": steps or None},
                           note="the export is not in time order: each date is rewritten sorted by the designated "
                                "timestamp (stable: equal timestamps keep export order), so the load appends "
                                "instead of merging every file into the whole day", status="staged")
            continue
        for f in t["files"]:
            if not f.get("staged"):
                continue
            src, dst = root / f["path"], root / f["staged"]
            if dst.exists() and not a.force:
                print(f"{name}: {f['staged']} exists, kept")
                kept += 1
                continue
            written += 1
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_suffix(".tmp")
            batches = (csv_batches(src, qtypes) if t["format"] == "csv"
                       else pq.ParquetFile(src).iter_batches(batch_size=BATCH))
            writer, n = None, 0
            for b in batches:
                b = restage_batch(b, steps)
                if writer is None:
                    writer = pq.ParquetWriter(tmp, b.schema)
                writer.write_batch(b)
                n += b.num_rows
            if writer is None and f["rows"] == 0:  # an empty table: keep its columns and types
                if t["format"] == "csv":
                    schema = pa.schema([(n, Q_TO_ARROW.get(q, pa.string())) for n, q in qtypes.items()])
                else:
                    schema = pq.ParquetFile(src).schema_arrow
                cols = [stage_array(pa.array([], fld.type), steps[fld.name]) if fld.name in steps
                        else pa.array([], fld.type) for fld in schema]
                names = [fld.name for fld in schema]
                for nm in [n for n in names if steps.get(n) == "list"]:
                    cols.append(pa.array([], pa.int32()))
                    names.append(f"{nm}__len")
                b = pa.RecordBatch.from_arrays(cols, names=names)
                writer = pq.ParquetWriter(tmp, b.schema)
                writer.write_batch(b)
            if writer is None:
                sys.exit(f"{name}: {src} is empty")
            writer.close()
            tmp.rename(dst)
            if n != f["rows"]:
                sys.exit(f"{name}: staged {n} rows from {src}, manifest says {f['rows']}")
            print(f"{name}: staged {n:,} rows -> {f['staged']}", flush=True)
        if written or kept:
            journal.record("stage", "restage to Parquet", subject=f"table:{name}",
                           input="q CSV" if t["format"] == "csv" else "Parquet",
                           output={"files_written": written, "files_kept": kept,
                                   "column_rewrites": steps or None},
                           note="QuestDB's read_parquet cannot load these as exported; rewritten into a "
                                "separate directory, the export is untouched", status="staged")


if __name__ == "__main__":
    main()
