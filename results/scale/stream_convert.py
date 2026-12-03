"""Streaming driver around the taqToParquet converter functions of KX's
NYSETAQBenchmarks (Apache License 2.0, github.com/KxSystems/NYSETAQBenchmarks),
imported, not copied, and used unchanged:
same schemas, same conversions, same date=YYYY-MM-DD layout, but PSVs are
read in chunks so a quote file larger than RAM converts. Each chunk is a
part-N.parquet file; row groups are not one per symbol.

Usage: python3 stream_convert.py VENDOR_PYSRC_DIR SRC DST YYYYMMDD LETTERS
"""
import sys
from datetime import datetime
from functools import partial
from pathlib import Path

sys.path.insert(0, sys.argv[1])
import pyarrow as pa  # noqa: E402
import pyarrow.compute as pc  # noqa: E402
import pyarrow.csv as csv  # noqa: E402
import pyarrow.dataset as ds  # noqa: E402
import pyarrow.parquet as pq  # noqa: E402
from toolz import pipe  # noqa: E402

import table_converters as conv  # noqa: E402
from main import PARSE_OPTIONS, get_convert_options, get_write_options  # noqa: E402
from schemas import (EXNAMES, MASTER_SCHEMA, MASTERRENAME, QUOTE_SCHEMA, QUOTERENAME,  # noqa: E402
                     TRADE_SCHEMA, TRADERENAME)

CHUNK_ROWS = 5_000_000


def chunks(path: Path, schema):
    r = csv.open_csv(path, parse_options=PARSE_OPTIONS, convert_options=get_convert_options(schema),
                     read_options=csv.ReadOptions(encoding="latin1", block_size=64 << 20))
    buf, n = [], 0
    for b in r:
        buf.append(b)
        n += b.num_rows
        if n >= CHUNK_ROWS:
            yield pa.Table.from_batches(buf)
            buf, n = [], 0
    if buf:
        yield pa.Table.from_batches(buf)


def write(table, out: Path, k: int, opts):
    if len(table) == 0:
        return k
    date = table.column("date")[0].as_py().strftime("%Y-%m-%d")
    d = out / f"date={date}"
    d.mkdir(parents=True, exist_ok=True)
    pq.write_table(table.drop(["date"]), d / f"part-{k}.parquet", **opts)
    print(f"  {out.name} part-{k}: {len(table):,} rows", flush=True)
    return k + 1


def main():
    src, dst, datestr, letters = Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4], sys.argv[5]
    date = datetime.strptime(datestr, "%Y%m%d")
    start, end = letters.split("-")
    letter_filter = partial(conv.letter_filter, start, end)
    dst.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.table({"ex": EXNAMES.keys(), "name": EXNAMES.values()}), dst / "exnames.parquet",
                   compression="NONE")

    master = csv.read_csv(src / f"EQY_US_ALL_REF_MASTER_{datestr}.psv", parse_options=PARSE_OPTIONS,
                          convert_options=get_convert_options(MASTER_SCHEMA),
                          read_options=csv.ReadOptions(encoding="latin1"))
    master = letter_filter(master)
    test_symbols = master["Symbol"].filter(master["Test_Symbol_Flag"])
    extra_conv = partial(conv.test_symbol_filter, test_symbols)
    master = pipe(master, lambda t: t.filter(pc.invert(t["Test_Symbol_Flag"])), conv.symbol_conv,
                  partial(conv.convert_date_strings_to_date32, ["Effective_Date"]),
                  partial(conv.add_date_column, date), partial(conv.rename, MASTERRENAME))
    ds.write_dataset(master, base_dir=dst / "master", format="parquet",
                     partitioning=ds.partitioning(pa.schema([("date", pa.date32())]), flavor="hive"),
                     existing_data_behavior="overwrite_or_ignore",
                     file_options=ds.ParquetFileFormat().make_write_options(compression="NONE"))
    print(f"master: {len(master)} rows", flush=True)

    quote_conv = [extra_conv, conv.symbol_conv, partial(conv.trim_dict_encode, ["FINRA_BBO_Indicator"]),
                  partial(conv.convert_time_strings_to_duration_ns,
                          ["Time", "Participant_Timestamp", "FINRA_ADF_Timestamp"]),
                  partial(conv.add_date_column, date), partial(conv.rename, QUOTERENAME)]
    qopts = get_write_options(QUOTE_SCHEMA.get_field_index("Time"))
    k = 0
    for f in sorted(src.glob(f"SPLITS_US_ALL_BBO_[{start}-{end}]_{datestr}.psv")):
        print(f"quote file {f.name}", flush=True)
        for t in chunks(f, QUOTE_SCHEMA):
            k = write(pipe(t, *quote_conv), dst / "quote", k, qopts)

    trade_conv = [letter_filter, extra_conv, conv.symbol_conv, partial(conv.trim_dict_encode, ["Sale Condition"]),
                  partial(conv.convert_time_strings_to_duration_ns,
                          ["Time", "Participant Timestamp", "Trade Reporting Facility TRF Timestamp"]),
                  partial(conv.add_date_column, date), partial(conv.rename, TRADERENAME)]
    topts = get_write_options(TRADE_SCHEMA.get_field_index("Time"))
    k = 0
    for t in chunks(src / f"EQY_US_ALL_TRADE_{datestr}.psv", TRADE_SCHEMA):
        k = write(pipe(t, *trade_conv), dst / "trade", k, topts)
    print("done", flush=True)


if __name__ == "__main__":
    main()
