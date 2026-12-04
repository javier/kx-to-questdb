"""Python ports of q code that SQL cannot express.

A port is a file translations/<id>.py next to the SQL translations. It is
plain Python run in the harness's process with an open QWP connection:

    def run(db, params):
        # db: questdb.connect(...) handle (db.query(sql).to_arrow(),
        #     .to_pandas(), db.execute(sql), db.sender())
        # params: params.json as parsed JSON (raw values, not SQL literals)
        return table   # pyarrow.Table, pandas or polars DataFrame,
                       # list of dicts or dict of lists

Read and compute: run() returns the result q would return (q's column
names, q's row order). The harness compares it with the reference.

Write-back: the module also sets RESULT_SQL, a SELECT that reads back what
the q code leaves behind (the table it writes). run() must be safe to run
twice (a target table with DEDUP UPSERT KEYS, or a replace of exactly the
rows it owns) and must make its writes visible before returning
(flush(wait=True), then SELECT wait_wal_table('<table>')). The harness runs
it twice, then compares RESULT_SQL's result with the reference, so a port
that duplicates rows on rerun fails.
"""
import importlib.util
import time
from pathlib import Path

import pyarrow as pa

from .qwp import table_csv

RUNS_FOR_WRITES = 2


def load(path: Path):
    spec = importlib.util.spec_from_file_location(f"port_{Path(path).stem}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not callable(getattr(mod, "run", None)):
        raise ValueError(f"{path}: a port must define run(db, params)")
    return mod


def is_write(mod) -> bool:
    return bool(getattr(mod, "RESULT_SQL", None))


def to_table(x) -> pa.Table:
    """Accept the shapes a port may return."""
    if isinstance(x, pa.Table):
        return x
    if hasattr(x, "to_arrow") and not hasattr(x, "to_pandas_dtype"):  # polars
        return x.to_arrow()
    if hasattr(x, "to_records") and hasattr(x, "columns"):  # pandas
        return pa.Table.from_pandas(x, preserve_index=False)
    if isinstance(x, dict):
        return pa.Table.from_pydict(x)
    if isinstance(x, list):
        return pa.Table.from_pylist(x)
    raise TypeError(f"run() returned {type(x).__name__}; return a pyarrow Table, "
                    "a pandas or polars DataFrame, a list of dicts or a dict of lists")


def result(db, mod, params):
    """Run a port and return its result as an Arrow table (for write ports,
    after RUNS_FOR_WRITES runs, the table RESULT_SQL reads back)."""
    if is_write(mod):
        for _ in range(RUNS_FOR_WRITES):
            mod.run(db, params)
        return db.query(mod.RESULT_SQL).to_arrow()
    return to_table(mod.run(db, params))


def run_to_csv(db, path: Path, params: dict, out: Path) -> float:
    """Run a port for the harness and write its result as CSV. Seconds of the
    port's own work: loading its module and one-off imports are not counted."""
    _warm_imports()
    mod = load(path)
    t0 = time.perf_counter()
    table_csv(result(db, mod, params), out)
    return time.perf_counter() - t0


_warm = False


def _warm_imports():
    """pyarrow imports pandas on first use of some conversions; on a cold start
    that takes seconds, which would be counted against whichever port came
    first and flag it as slow."""
    global _warm
    if not _warm:
        _warm = True
        try:
            import pandas  # noqa: F401
        except ImportError:
            pass
