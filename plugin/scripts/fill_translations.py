#!/usr/bin/env python3
"""Fill translated SQL into notebook payloads produced by convert.py, and
validate every translated read query against a QuestDB instance.

Each `SELECT 'TODO(translate): <source>' AS todo` statement whose source has
a translation is replaced by that SQL; the comment header is kept and its
TODO marker becomes "translated". Sources without a translation stay TODO.

Validation runs each SELECT over REST with a DECLARE block built from the
notebook variables, with --set overrides (how the console applies notebook
variables). Writes (INSERT/UPDATE) are not executed.

Usage: python3 fill_translations.py TRANSLATIONS.json APPLY.json [APPLY.json ...]
          [--host H:P] [--set name=value ...] [-o OUTDIR]
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kdbmig import journal  # noqa: E402
from kdbmig.qdb import QdbError, exec_sql  # noqa: E402

TODO = re.compile(r"SELECT 'TODO\(translate\): ([^']+)' AS todo")


def run(host, sql: str):
    try:
        body = exec_sql(host, sql, timeout=120, count="true")
    except QdbError as e:
        return None, str(e)
    return body.get("count", len(body.get("dataset", []))), None


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("translations", type=Path)
    p.add_argument("apply", type=Path, nargs="+")
    p.add_argument("--host", help="host:port or connect string (default $QDB_CLIENT_CONF, else localhost:9000)")
    p.add_argument("--set", action="append", default=[], help="name=value variable override")
    p.add_argument("-o", "--outdir", type=Path)
    a = p.parse_args()

    tr = {k: v for k, v in json.loads(a.translations.read_text()).items() if not k.startswith("_")}
    overrides = dict(s.split("=", 1) for s in a.set)
    failures = 0
    for path in a.apply:
        nb = json.loads(path.read_text())
        variables = {v["name"]: v["value"] for v in nb.get("variables", [])}
        variables.update(overrides)
        declare = "DECLARE " + ", ".join(f"@{k} := {v}" for k, v in variables.items()) + " "
        for cell in nb["cells"]:
            if cell.get("type") != "sql" or not cell.get("value"):
                continue
            text = cell["value"]
            for name in TODO.findall(text):
                if name not in tr:
                    print(f"[{path.name}] {cell['name']}: {name} left TODO (no translation)")
                    continue
                sql = tr[name]
                text = text.replace(f"SELECT 'TODO(translate): {name}' AS todo", sql)
                text = text.replace(f'TODO(translate) data source "{name}"',
                                    f'translated data source "{name}"')
                if re.match(r"(?is)\s*(insert|update|create|drop|alter)", sql):
                    print(f"[{path.name}] {cell['name']}: {name} is a write, not executed")
                    continue
                n, err = run(a.host, declare + sql)
                status = f"ERROR {err}" if err else f"{n} rows"
                failures += bool(err)
                print(f"[{path.name}] {cell['name']}: {name}: {status}")
                journal.record("dashboards", "fill translated SQL into a notebook cell",
                               subject=f"dashboard:{path.name.split('.')[0]}",
                               input={"cell": cell["name"], "data_source": name}, output=sql,
                               status="error" if err else "filled and runs",
                               evidence=err or {"rows": n})
            cell["value"] = text
        out = (a.outdir or path.parent) / path.name.replace(".apply.json", ".translated.apply.json")
        out.write_text(json.dumps(nb, indent=1) + "\n")
        print(f"wrote {out}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
