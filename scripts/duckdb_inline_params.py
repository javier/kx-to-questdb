#!/usr/bin/env python3
"""Write a copy of KX's duckdb.psv with the parameters of selected queries
inlined as SQL literals.

DuckDB rejects bound parameters in statements that expand into several
(dynamic PIVOT), so KX's queries 24-29 fail with "parameters are not supported
for a statement that expands into several". Inlining the same values the
runner would bind gives the reference output without changing the query.

Usage: python3 duckdb_inline_params.py SRC_PSV PARAM_DIR DST_PSV IDX[,IDX...]
"""
import sys
from pathlib import Path


def sql_str(v: str) -> str:
    return "'" + v.replace("'", "''") + "'"


def load_params(param_dir: Path) -> dict:
    # Same reading rules as NYSETAQBenchmarks load_parameters().
    def single(name):
        return (param_dir / name).read_text(encoding="utf-8").strip()

    def lst(name):
        text = (param_dir / name).read_text(encoding="utf-8")
        return [line.strip() for line in text.splitlines() if line.strip()]

    return {
        "freqInstr": single("freqInstr.txt"),
        "infreqInstr": single("infreqInstr.txt"),
        "fiftyInstrs": lst("fiftyInstrs.txt"),
        "thousandInfreqInstrs": lst("thousandInfreqInstrs.txt"),
    }


def literal(v) -> str:
    if isinstance(v, list):
        return "(" + ", ".join(sql_str(x) for x in v) + ")"
    return sql_str(v)


def main() -> None:
    src, param_dir, dst, idxs = sys.argv[1:5]
    wanted = {int(i) for i in idxs.split(",")}
    params = load_params(Path(param_dir))
    out = []
    lines = Path(src).read_text(encoding="utf-8").splitlines()
    header = lines[0].split("|")
    assert header == ["idx", "tags", "query", "parameter"], header
    for line in lines:
        cols = line.split("|")
        if cols[0].isdigit() and int(cols[0]) in wanted:
            names = [p.strip() for p in cols[3].split(",") if p.strip()]
            query = cols[2]
            # Replace highest placeholder first so $1 does not clobber $10.
            for n in range(len(names), 0, -1):
                token = f"${n}"
                if token not in query:
                    sys.exit(f"idx {cols[0]}: {token} not found in query")
                query = query.replace(token, literal(params[names[n - 1]]))
            cols[2], cols[3] = query, ""
            wanted.discard(int(cols[0]))
        out.append("|".join(cols))
    if wanted:
        sys.exit(f"idx not found: {sorted(wanted)}")
    Path(dst).write_text("\n".join(out) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
