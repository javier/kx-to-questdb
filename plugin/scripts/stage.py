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
                cols = [stage_array(b.column(i), steps[nm]) if nm in steps else b.column(i)
                        for i, nm in enumerate(b.schema.names)]
                names = list(b.schema.names)
                for nm in [n for n in names if steps.get(n) == "list"]:
                    cols.append(pc.list_value_length(b.column(names.index(nm))).cast(pa.int32()))
                    names.append(f"{nm}__len")
                b = pa.RecordBatch.from_arrays(cols, names=names)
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
