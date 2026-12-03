#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["pyarrow==26.0.1"]
# ///
"""Assess a kdb+ export and write the migration manifest.

Input: a directory of exported tables, one entry per table:
  <table>/                 directory of Parquet or q CSV files; a path part
                           like date=2026-07-01, 2026.07.01 or 2026-07-01 gives
                           each file its partition date (kdb HDB layout)
  <table>.parquet|.csv     single file
plus, optionally, the output of `meta <table>` for each table in --meta DIR
(<table>.txt in q console form, or <table>.csv with columns c,t,f,a).
Without meta, q types are inferred from Arrow types (Parquet) or from q text
(CSV).

Output:
  manifest.json   tables, files, column plans, designated timestamp,
                  partitioning; input to stage.py, load.py, verify_load.py,
                  replay.py. Edits go in overrides.json (kept across runs).
  assessment.md   human and agent readable schema report

Usage: uv run assess.py --source DIR --copy-root DIR --out DIR
          [--meta DIR] [--overrides FILE] [--date YYYY-MM-DD]
          [--stage-dir DIR] [--sample-rows N]
--copy-root is the local path of QuestDB's cairo.sql.copy.root (read_parquet
paths are relative to it). The source and stage dirs must be inside it.
"""
import argparse
import csv
import datetime as dt
import json
import re
import sys
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kdbmig import journal  # noqa: E402
from kdbmig.plan import plan_column, q_from_arrow  # noqa: E402
from kdbmig.qtypes import Q_NAMES, TIME_OF_DAY, infer_q_type, parse_meta  # noqa: E402

RE_DATE = re.compile(r"(?:^|/)(?:date=)?(\d{4})[-.](\d\d)[-.](\d\d)(?:/|$)")
TS_NAMES = ("time", "ts", "timestamp", "eventtime", "exchtime", "datetime", "date_time")
# Exports not in time order (an HDB parted on sym) with at least this many rows on a date are
# rewritten in time order by stage: QuestDB merges every out-of-order file into the whole day
# (TAQ small: 104M quotes in 20 sym-sorted files took 38 minutes to apply)
TIME_ORDER_MIN_ROWS = 5_000_000

PARTITION_RULES = [(1_000_000_000, "HOUR"), (30_000_000, "DAY"), (5_000_000, "WEEK"),
                   (1_000_000, "MONTH"), (0, "YEAR")]

# Arrow type a staged q CSV column gets (stage.py writes it)
Q_TO_ARROW = {
    "b": pa.bool_(), "g": pa.string(), "x": pa.int16(), "h": pa.int16(), "i": pa.int32(),
    "j": pa.int64(), "e": pa.float32(), "f": pa.float64(), "c": pa.string(), "s": pa.string(),
    "C": pa.string(), "p": pa.timestamp("ns"), "d": pa.date32(), "m": pa.date32(),
    "z": pa.timestamp("ns"), "n": pa.duration("ns"), "t": pa.duration("ns"),
    "u": pa.duration("ns"), "v": pa.duration("ns"),
    # nested columns in q CSV text (kdbmig_capture.q writes them as text):
    "H": pa.list_(pa.int64()), "I": pa.list_(pa.int64()), "J": pa.list_(pa.int64()),
    "E": pa.list_(pa.float64()), "F": pa.list_(pa.float64()), "S": pa.list_(pa.string()),
}


def file_date(rel: str):
    m = RE_DATE.search(rel)
    return dt.date(*map(int, m.groups())).isoformat() if m else None


def discover(source: Path) -> dict:
    tables = {}
    for entry in sorted(source.iterdir()):
        if entry.name.startswith((".", "_")):
            continue
        if entry.is_dir():
            files = [p for p in entry.rglob("*") if p.suffix in (".parquet", ".csv") and p.is_file()]
            if files:
                tables[entry.name] = files
        elif entry.suffix in (".parquet", ".csv"):
            tables[entry.stem] = [entry]
    for name, files in tables.items():
        fmts = {f.suffix for f in files}
        if len(fmts) > 1:
            sys.exit(f"table {name}: mixed file formats {fmts}")
        files.sort(key=lambda p: (file_date(str(p.relative_to(source))) or "", natural(str(p))))
    return tables


def natural(s: str) -> list:
    """Sort key with numbers compared as numbers: part-2 before part-10, so
    files load in the order they were written (row order decides ties)."""
    return [(0, int(x), "") if x.isdigit() else (1, 0, x) for x in re.split(r"(\d+)", s) if x]


def read_meta(meta_dir, table):
    if not meta_dir:
        return None
    for ext in (".txt", ".meta", ".csv"):
        p = meta_dir / f"{table}{ext}"
        if p.exists():
            return parse_meta(p.read_text())
    return None


def to_int_stats(arr: pa.ChunkedArray):
    t = arr.type
    if pa.types.is_dictionary(t):
        return None, None
    if pa.types.is_time(t) or pa.types.is_duration(t) or pa.types.is_timestamp(t) or pa.types.is_date(t):
        arr = arr.cast(pa.int32() if pa.types.is_date32(t) or pa.types.is_time32(t) else pa.int64())
    elif not (pa.types.is_integer(arr.type) or pa.types.is_floating(arr.type)):
        return None, None
    mm = pc.min_max(arr)
    lo, hi = mm["min"].as_py(), mm["max"].as_py()
    return lo, hi


def sample_parquet(path: Path, n: int) -> pa.Table:
    f = pq.ParquetFile(path)
    batches, got = [], 0
    for b in f.iter_batches(batch_size=min(n, 1 << 20)):
        batches.append(b)
        got += b.num_rows
        if got >= n:
            break
    if not batches:
        return f.schema_arrow.empty_table()
    return pa.Table.from_batches(batches).slice(0, n)


def sample_csv(path: Path, n: int, qtypes: dict):
    """Read a q CSV sample as text, infer missing q types, return an Arrow
    table in the staged types plus the q types."""
    opts = pacsv.ConvertOptions(strings_can_be_null=False, column_types=None)
    tbl = pacsv.read_csv(path, convert_options=opts,
                         read_options=pacsv.ReadOptions(block_size=1 << 24))
    tbl = tbl.slice(0, n)
    cols, types = {}, {}
    from kdbmig.qtypes import parse_q_value
    for name in tbl.column_names:
        text = [str(v) if v is not None else "" for v in tbl.column(name).cast(pa.string()).to_pylist()]
        q = qtypes.get(name) or infer_q_type(text)
        types[name] = q
        cols[name] = pa.array([parse_q_value(v, q) for v in text], Q_TO_ARROW.get(q, pa.string()))
    return pa.table(cols), types


def is_sorted(arr) -> bool:
    if len(arr) < 2:
        return True
    t = arr.type
    if pa.types.is_date32(t) or pa.types.is_time32(t):  # these cast to int32 only
        a = arr.cast(pa.int32()).cast(pa.int64())
    else:
        a = arr.cast(pa.int64()) if not pa.types.is_integer(t) else arr
    a = a.combine_chunks() if isinstance(a, pa.ChunkedArray) else a
    d = pc.subtract(a.slice(1), a.slice(0, len(a) - 1))
    return pc.min(d).as_py() is None or pc.min(d).as_py() >= 0


def sorted_by(tbl: pa.Table, keys: list) -> bool:
    """True if the rows are already in (keys...) ascending order."""
    cols = {}
    for k in keys:
        c = tbl.column(k)
        if pa.types.is_dictionary(c.type):
            c = c.cast(c.type.value_type)
        cols[k] = c
    t = pa.table(cols)
    idx = pc.sort_indices(t, sort_keys=[(k, "ascending") for k in keys])
    return pc.all(pc.equal(idx, pa.array(range(len(t)), pa.uint64()))).as_py()


def plan_table(name, files, source, copy_root, meta, args, overrides):
    rel = lambda p: str(p.relative_to(copy_root))  # noqa: E731
    fmt = files[0].suffix[1:]
    entries = [{"path": rel(f), "date": file_date(str(f.relative_to(source)))} for f in files]
    has_dates = all(e["date"] for e in entries)
    if not has_dates and args.date:
        for e in entries:
            e["date"] = e["date"] or args.date
        has_dates = True
    meta_types = {m["c"]: m for m in (meta or [])}
    if fmt == "parquet":
        sample = sample_parquet(files[0], args.sample_rows)
        for e, f in zip(entries, files):
            e["rows"] = pq.ParquetFile(f).metadata.num_rows
        qtypes = {}
        schema = pq.ParquetFile(files[0]).schema_arrow
        for f in files[1:]:
            s = pq.ParquetFile(f).schema_arrow
            if not s.equals(schema):
                sys.exit(f"table {name}: {f} has a different schema from {files[0]}")
    else:
        sample, qtypes = sample_csv(files[0], args.sample_rows,
                                    {c: m["t"] for c, m in meta_types.items()})
        for e, f in zip(entries, files):
            with open(f, newline="") as fh:
                e["rows"] = sum(1 for _ in csv.reader(fh)) - 1
    total = sum(e["rows"] for e in entries)
    tov = overrides.get(name, {})
    cov = tov.get("columns", {})

    columns, notes = [], []
    if meta and [m["c"] for m in meta if m["c"] in sample.column_names] != [
            c for c in sample.column_names if c in meta_types]:
        notes.append("column order differs between meta and the export; export order kept")
    missing = [m["c"] for m in (meta or []) if m["c"] not in sample.column_names]
    if missing:
        notes.append(f"in meta but not in the export (HDB virtual partition column or dropped): {missing}")
    for cname in sample.column_names:
        arr = sample.column(cname)
        m = meta_types.get(cname)
        q = (m["t"] if m else None) or qtypes.get(cname) or q_from_arrow(arr.type)
        attr = m["a"] if m else ""
        lo, hi = to_int_stats(arr)
        stats = {"nulls": arr.null_count, "min": lo, "max": hi, "rows": len(arr)}
        if pa.types.is_floating(arr.type):
            stats["inf"] = pc.sum(pc.is_inf(arr).cast(pa.int64())).as_py() or 0
        if pa.types.is_string(arr.type) or pa.types.is_large_string(arr.type) or pa.types.is_dictionary(arr.type):
            plain = arr.cast(arr.type.value_type) if pa.types.is_dictionary(arr.type) else arr
            stats["distinct"] = pc.count_distinct(plain).as_py()
            if not m and q == "s" and stats["distinct"] and stats["rows"]:
                lens = pc.utf8_length(plain.cast(pa.string()))
                if pc.max(lens).as_py() == 1:
                    q = "c"
        col = plan_column(cname, arr.type, q, attr, stats, has_dates)
        col.update({k: v for k, v in cov.get(cname, {}).items()})
        if m and m.get("f"):
            col["foreign_key"] = m["f"]
        columns.append(col)

    # designated timestamp
    designated = tov.get("designated", "auto")
    if designated in (None, "none"):
        designated = None
        notes.append("no designated timestamp (overrides.json): a plain table is not WAL, has no "
                     "partitions and no DEDUP; QuestDB discourages it")
    if designated == "auto":
        def pick(cands):
            # QuestDB rejects rows with a null designated timestamp: never pick one
            cands = [c for c in cands if not sample.column(c["name"]).null_count]
            for n in TS_NAMES:
                for c in cands:
                    if c["name"].lower() == n:
                        return c["name"]
            return cands[0]["name"] if cands else None
        designated = (pick([c for c in columns if c["q"] == "p" and c["target"] == "TIMESTAMP_NS"])
                      or pick([c for c in columns if c["conv"] == "date_plus"])
                      or pick([c for c in columns if c["target"] in ("TIMESTAMP_NS", "TIMESTAMP")]))
        if not designated:
            # reference and state tables: QuestDB wants every table WAL, partitioned and
            # dedup-capable, which needs a designated timestamp. Add one: when this
            # snapshot was loaded. One load = one value, so rows keep the export's order.
            names = {c["name"] for c in columns}
            designated = "as_of" if "as_of" not in names else "kdbmig_as_of"
            columns.append({"name": designated, "q": "", "attr": "", "target": "TIMESTAMP",
                            "conv": "load_time", "synthetic": True,
                            "notes": ["added by the migration (not in q): when this snapshot was loaded"]})
            notes.append(f"no time column of its own: {designated} (the load time) added as the designated "
                         f"timestamp, so the table is WAL and partitioned like the others. Translations never "
                         f"return {designated}; a reload with --append adds a snapshot, read the latest with "
                         f"LATEST ON {designated} PARTITION BY <key>. Give dedup_keys [{designated}, <key>] in "
                         f"overrides.json to make reloading the same snapshot replace rows")
    synthetic = any(c.get("synthetic") and c["name"] == designated for c in columns)
    if designated and synthetic:
        order = "table"
    elif designated:
        dcol = next(c for c in columns if c["name"] == designated)
        if dcol["target"] not in ("TIMESTAMP_NS", "TIMESTAMP"):
            sys.exit(f"table {name}: designated column {designated} is {dcol['target']}")
        if sample.column(designated).null_count:
            notes.append(f"designated {designated} has nulls in the sample: QuestDB rejects those rows")
        # source order: QuestDB returns rows in designated order, ties in arrival
        # order, so q's table order is reproducible only if it is (key, ts) order
        if is_sorted(sample.column(designated)):
            order = designated
        else:
            parted = [c["name"] for c in columns if c["attr"] == "p"]
            cands = parted or [c["name"] for c in columns if c["target"] == "SYMBOL"]
            key = next((k for k in cands if sorted_by(sample, [k, designated])), None)
            if key:
                order = f"{key},{designated}"
                notes.append(f"export is sorted by {key}, then {designated} (an HDB parted on {key}): "
                             f"a plain q select returns {key}-major order; translations that keep "
                             f"table order need ORDER BY {key}, {designated}")
            else:
                order = "unsorted"
                notes.append(f"export is sorted neither by {designated} nor by a symbol column then "
                             f"{designated}: q's table order for plain selects cannot be rebuilt with "
                             f"ORDER BY; decide per query which order the consumers rely on")
    else:
        order = "table"

    partition_by = tov.get("partition_by")
    live = bool(tov.get("live", name in args.live))
    if live and designated and partition_by and partition_by not in ("DAY", "HOUR"):
        notes.append(f"WARNING: fed live by the bridge but PARTITION BY {partition_by} (overrides.json): "
                     f"a refill after an outage drops and reloads one day, which needs DAY or HOUR")
    if designated and synthetic and not partition_by:
        partition_by = "YEAR"
    if designated and not partition_by:
        ndays = len({e["date"] for e in entries if e["date"]}) or None
        if ndays is None:
            lo, hi = to_int_stats(sample.column(designated))
            span_days = max(1, ((hi or 0) - (lo or 0)) / 86_400e9) if lo is not None else 1
            per_day = len(sample) / span_days
        else:
            per_day = total / ndays
        partition_by = next(p for lim, p in PARTITION_RULES if per_day >= lim)
        if live and partition_by not in ("DAY", "HOUR"):
            notes.append(f"about {per_day:,.0f} rows per day would mean PARTITION BY {partition_by}, but the "
                         f"table is fed live by the bridge: PARTITION BY DAY, so a refill can drop and reload "
                         f"one day (a tickerplant's rows have no unique key for DEDUP to merge an overlap)")
            partition_by = "DAY"
        else:
            notes.append(f"about {per_day:,.0f} rows per day: PARTITION BY {partition_by}")

    stage_cols = [c["name"] for c in columns if c.get("stage")]
    per_date = {}
    for e in entries:
        per_date[e["date"]] = per_date.get(e["date"], 0) + e["rows"]
    time_order = tov.get("time_order")
    if time_order is None:
        time_order = bool(designated and not synthetic and order not in (designated, "table")
                          and max(per_date.values(), default=0) >= TIME_ORDER_MIN_ROWS)
    time_order = bool(time_order and designated and not synthetic)
    if time_order:
        notes.append(f"export not in time order ({order}), up to {max(per_date.values()):,} rows a date: "
                     f"stage rewrites each date sorted by {designated} (stable), so the load appends in time "
                     f"order instead of merging every file into the whole day (the order of rows with equal "
                     f"timestamps is kept; q's table order still needs the ORDER BY noted above)")
    if fmt == "csv" or stage_cols or time_order:
        for e in entries:
            # mirror the source path: file names repeat across partitions
            e["staged"] = str(Path(args.stage_dir_rel) / Path(e["path"]).with_suffix(".parquet"))
        notes.append("restaged to Parquet before load: "
                     + ("q CSV source" if fmt == "csv" else f"columns {stage_cols}" if stage_cols
                        else "time order"))
    return {
        "format": fmt,
        "files": entries,
        "rows": total,
        "designated": designated,
        "partition_by": partition_by if designated else None,
        "live": live,
        "source_order": order,
        "time_order": time_order,
        "dedup_keys": tov.get("dedup_keys"),
        "skip": tov.get("skip", False),
        "columns": columns,
        "notes": notes,
    }


def report(manifest: dict) -> str:
    out = ["# Assessment", "",
           f"Source: `{manifest['source']}`. Tables: {len(manifest['tables'])}.", ""]
    for name, t in manifest["tables"].items():
        out += [f"## {name}", ""]
        out.append(f"- rows: {t['rows']:,} in {len(t['files'])} {t['format']} file(s)")
        dates = sorted({f['date'] for f in t['files'] if f['date']})
        if dates:
            out.append(f"- partition dates: {dates[0]} to {dates[-1]} ({len(dates)})")
        out.append(f"- designated timestamp: {t['designated'] or 'none (plain table)'}"
                   + (f", PARTITION BY {t['partition_by']}" if t['designated'] else "")
                   + (" (fed live by the bridge)" if t.get("live") else ""))
        out.append(f"- source row order: {t['source_order']}")
        if t["skip"]:
            out.append("- SKIPPED by override")
        for n in t["notes"]:
            out.append(f"- {n}")
        out += ["", "| column | q type | attr | QuestDB | load | notes |", "|---|---|---|---|---|---|"]
        for c in t["columns"]:
            q = "(added)" if c.get("synthetic") else f"{c['q']} ({Q_NAMES.get(c['q'], '?')})"
            load = c["conv"] + (f" x{c['mult']}" if c.get("mult", 1) != 1 else "")
            if c.get("stage"):
                load += f", restage {c['stage']}"
            idx = " INDEX" if c.get("index") else ""
            out.append(f"| {c['name']} | {q} | {c['attr']} | {c['target']}{idx} | {load} | "
                       + "; ".join(c.get("notes", [])) + " |")
        out.append("")
    return "\n".join(out)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--copy-root", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--meta", type=Path)
    p.add_argument("--overrides", type=Path)
    p.add_argument("--date", help="partition date for tables without one (YYYY-MM-DD)")
    p.add_argument("--live", type=lambda s: set(s.split(",")), default=set(),
                   help="tables a tickerplant feeds, which the bridge will write (comma-separated)")
    p.add_argument("--stage-dir", type=Path, help="default: <copy-root>/kdbmig_stage")
    p.add_argument("--sample-rows", type=int, default=2_000_000)
    a = p.parse_args()

    source, copy_root = a.source.resolve(), a.copy_root.resolve()
    if copy_root not in source.parents and source != copy_root:
        sys.exit(f"--source {source} is not inside --copy-root {copy_root}")
    stage_dir = (a.stage_dir or copy_root / "kdbmig_stage").resolve()
    if copy_root not in stage_dir.parents:
        sys.exit(f"--stage-dir {stage_dir} is not inside --copy-root {copy_root}")
    a.stage_dir_rel = str(stage_dir.relative_to(copy_root))
    overrides = json.loads(a.overrides.read_text()).get("tables", {}) if a.overrides else {}

    tables = {}
    for name, files in discover(source).items():
        if name.endswith(".meta"):
            continue
        t = tables[name] = plan_table(name, files, source, copy_root, read_meta(a.meta, name), a, overrides)
        print(f"{name}: {t['rows']:,} rows, designated {t['designated']}, "
              f"{len(t['columns'])} columns", flush=True)
        notes = list(t["notes"])
        if name in overrides:
            notes.insert(0, f"overrides.json applied (user decisions): {json.dumps(overrides[name])}")
        journal.record("assess", "planned table", subject=f"table:{name}",
                       input={"format": t["format"], "files": len(t["files"]), "rows": t["rows"],
                              "q_columns": {c["name"]: c["q"] + (f" {c['attr']}#" if c["attr"] else "")
                                            for c in t["columns"]}},
                       output={"designated": t["designated"], "partition_by": t["partition_by"],
                               "source_order": t["source_order"], "skip": t["skip"],
                               "columns": {c["name"]: f"{c['target']} ({c['conv']})" for c in t["columns"]}},
                       note="; ".join(notes) or None, status="skipped" if t["skip"] else "planned")
    manifest = {"version": 1, "source": str(source), "copy_root": str(copy_root),
                "stage_dir": a.stage_dir_rel,
                "created": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                "tables": tables}
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")
    (a.out / "assessment.md").write_text(report(manifest))
    print(f"wrote {a.out / 'manifest.json'} and {a.out / 'assessment.md'}")


if __name__ == "__main__":
    main()
