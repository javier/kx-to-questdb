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
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

TODO = re.compile(r"SELECT 'TODO\(translate\): ([^']+)' AS todo")


def run(host: str, sql: str):
    url = f"http://{host}/exec?" + urllib.parse.urlencode({"query": sql, "count": "true"})
    try:
        with urllib.request.urlopen(url, timeout=120) as r:
            body = json.load(r)
    except urllib.error.HTTPError as e:
        body = json.load(e)
    if "error" in body:
        return None, body["error"]
    return body.get("count", len(body.get("dataset", []))), None


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("translations", type=Path)
    p.add_argument("apply", type=Path, nargs="+")
    p.add_argument("--host", default="localhost:9000")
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
            cell["value"] = text
        out = (a.outdir or path.parent) / path.name.replace(".apply.json", ".translated.apply.json")
        out.write_text(json.dumps(nb, indent=1) + "\n")
        print(f"wrote {out}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
