#!/usr/bin/env python3
"""Fill translated SQL into notebook payloads produced by convert.py, and
validate every translated read query against a QuestDB instance.

Each `SELECT 'TODO(translate): <source>' AS todo` statement whose source has
a translation is replaced by that SQL; the comment header is kept and its
TODO marker becomes "translated". Sources without a translation stay TODO.

Validation runs each SELECT over REST with a DECLARE block built from the
notebook variables, with --set overrides (how the console applies notebook
variables). --set values also become the notebook's defaults: its
variables, the Parameters note cell and the import file all show them
(the KX defaults often name dates or symbols with no data in QuestDB).
Writes (INSERT/UPDATE) are not executed. A column that a highlight rule,
a column format, the click binding or a panel role names, and the query
does not return, is fixed when the SQL aliases it or only the case differs
(the translation renamed it), in the payload and in the import file, and is
an error otherwise.

The console import file of the same dashboard (<stem>.export.json next to
the payloads) is filled the same way, as <stem>.translated.export.json, so
the import route gets working cells too.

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
WRITE = re.compile(r"(?is)\s*(insert|update|create|drop|alter)")


def run(host, sql: str):
    """(rows, column names, error)."""
    try:
        body = exec_sql(host, sql, timeout=120, count="true")
    except QdbError as e:
        return None, [], str(e)
    cols = [c["name"] for c in body.get("columns", [])]
    return body.get("count", len(body.get("dataset", []))), cols, None


def fill(text: str, tr: dict):
    """The cell text with every translated placeholder replaced: (text, names filled, names left)."""
    done, left = [], []
    for name in TODO.findall(text):
        if name not in tr:
            left.append(name)
            continue
        text = text.replace(f"SELECT 'TODO(translate): {name}' AS todo", tr[name])
        text = text.replace(f'TODO(translate) data source "{name}"', f'translated data source "{name}"')
        done.append(name)
    return text, done, left


ALIAS = re.compile(r'\b([A-Za-z_]\w*)\s+AS\s+(?:"([^"]+)"|([A-Za-z_]\w*))', re.I)


def fix_highlight(hc, cols, sql=""):
    """Point highlight rules at the columns the query returns: the column itself,
    else the alias the SQL gives it (`ex AS "Exch"`), else a match differing only
    in case. Returns (changes, missing)."""
    return fix_columns({"highlight_config": hc}, cols, sql)


def fix_columns(cell, cols, sql=""):
    """Point every column a cell names at the columns its query returns: highlight
    rules, column formats, the click binding and the panel's roles (10.3 console).
    Returns (changes, missing)."""
    if not cols:
        return [], []
    hc = cell.get("highlight_config") or {}
    by_lower = {}
    for c in cols:
        by_lower.setdefault(c.lower(), []).append(c)
    aliases = {}
    for src, quoted, plain in ALIAS.findall(sql):
        alias = quoted or plain
        if alias in cols:
            aliases.setdefault(src, set()).add(alias)
    changes, missing = [], []

    def resolve(name):
        if name is None or name in cols:
            return name
        if len(aliases.get(name, ())) == 1:
            a = next(iter(aliases[name]))
            changes.append(f"{name} -> {a}")
            return a
        cand = by_lower.get(name.lower(), [])
        if len(cand) == 1:
            changes.append(f"{name} -> {cand[0]}")
            return cand[0]
        missing.append(name)
        return name
    for r in hc.get("rules") or []:
        r["column"] = resolve(r.get("column"))
    if hc.get("identity_columns"):
        hc["identity_columns"] = [resolve(c) for c in hc["identity_columns"]]
    for f in cell.get("formats") or []:
        f["column"] = resolve(f.get("column"))
    click = (cell.get("interactions") or {}).get("click")
    if click:
        click["column"] = resolve(click.get("column"))
    visual = (cell.get("chart_config") or {}).get("visual")
    if visual:
        for role, col in (visual.get("columns") or {}).items():
            if isinstance(col, list):
                visual["columns"][role] = [resolve(c) for c in col]
            else:
                visual["columns"][role] = resolve(col)
    return sorted(set(changes)), sorted(set(missing))


LEVEL = re.compile(r"level(\d+)$")


def fix_tree_path(cc, cols):
    """A converted KX TreeView draws an ECharts tree from a constant column root and one column
    per level (level1, level2, ...). Point the tree's path at the level columns the translation
    returns, however deep. cc is chart_config (apply) or chartConfig (import file).
    Returns the new path, [] when the query lacks root or level columns, None when the cell is
    not such a tree."""
    if not cc:
        return None
    raw = cc.get("custom_option_json")
    option = json.loads(raw) if isinstance(raw, str) else (cc.get("custom") or {}).get("option")
    if not isinstance(option, dict):
        return None
    changed = None
    for s in option.get("series") or []:
        rows = (s.get("data") or {}).get("$rows") if isinstance(s.get("data"), dict) else None
        if s.get("type") != "tree" or not rows or rows.get("shape") != "tree" or (rows.get("path") or [None])[0] != "root":
            continue
        levels = sorted((c for c in cols if LEVEL.match(c)), key=lambda c: int(LEVEL.match(c).group(1)))
        if "root" in cols and levels:
            rows["path"] = ["root"] + levels
            changed = rows["path"]
        elif changed is None:
            changed = []
    if changed:
        if isinstance(raw, str):
            cc["custom_option_json"] = json.dumps(option, separators=(",", ":"))
        else:
            cc["custom"]["option"] = option
    return changed


def set_defaults(variables: list, cells: list, overrides: dict):
    """Make --set values the notebook's defaults: its variables and the
    Parameters note cell, which lists each variable with its value."""
    for v in variables:
        if v["name"] in overrides:
            v["value"] = overrides[v["name"]]
    for cell in cells:
        if cell.get("type") == "markdown" and (cell.get("value") or "").startswith("**Parameters**"):
            for name, value in overrides.items():
                cell["value"] = re.sub(rf"(`@{re.escape(name)}` = )`[^`]*`",
                                       lambda m: m.group(1) + f"`{value}`", cell["value"])


def rename_export_cell(cell, renames: dict):
    """Apply the column renames found for the payload cell to the import file's cell
    (camelCase: formats keyed by column, interactions.click, highlightConfig rule targets and
    identity columns, chartConfig.visual.columns)."""
    if not renames:
        return
    if isinstance(cell.get("formats"), dict):
        cell["formats"] = {renames.get(k, k): v for k, v in cell["formats"].items()}
    click = (cell.get("interactions") or {}).get("click")
    if click and click.get("column") in renames:
        click["column"] = renames[click["column"]]
    hc = cell.get("highlightConfig") or {}
    for r in hc.get("rules") or []:
        target = r.get("target") or {}
        if target.get("name") in renames:
            target["name"] = renames[target["name"]]
    if hc.get("identityColumns"):
        hc["identityColumns"] = [renames.get(c, c) for c in hc["identityColumns"]]
    cols = ((cell.get("chartConfig") or {}).get("visual") or {}).get("columns") or {}
    for role, col in cols.items():
        cols[role] = [renames.get(c, c) for c in col] if isinstance(col, list) else renames.get(col, col)


def fill_export(path: Path, tr: dict, outdir, overrides=None, renames=None, trees=None):
    exp = json.loads(path.read_text())
    filled = 0
    for table in exp.get("data", {}).get("data", []):
        for row in table.get("rows", []):
            state = row.get("notebookViewState") or {}
            if overrides:
                set_defaults((state.get("settings") or {}).get("variables", []), state.get("cells", []), overrides)
            for cell in state.get("cells", []):
                if cell.get("type") == "markdown" or not cell.get("value"):
                    continue
                cell["value"], done, _ = fill(cell["value"], tr)
                filled += len(done)
                rename_export_cell(cell, (renames or {}).get(cell.get("name")))
                if cell.get("name") in (trees or {}):
                    fix_tree_path(cell.get("chartConfig"), trees[cell["name"]])
    out = (outdir or path.parent) / path.name.replace(".export.json", ".translated.export.json")
    out.write_text(json.dumps(exp, indent=1) + "\n")
    print(f"wrote {out} ({filled} placeholders filled)")
    left = len(TODO.findall(out.read_text()))
    if left:
        print(f"  {left} placeholders left TODO in the import file (no translation)")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("translations", type=Path)
    p.add_argument("apply", type=Path, nargs="+")
    p.add_argument("--host", help="host:port or connect string (default $QDB_CLIENT_CONF, else localhost:9000)")
    p.add_argument("--set", action="append", default=[],
                   help="name=value: the variable's value for validation and the notebook's new default "
                        "(variables, Parameters note, import file)")
    p.add_argument("-o", "--outdir", type=Path)
    a = p.parse_args()

    if a.outdir:
        a.outdir.mkdir(parents=True, exist_ok=True)
    tr = {k: v for k, v in json.loads(a.translations.read_text()).items() if not k.startswith("_")}
    overrides = dict(s.split("=", 1) for s in a.set)
    failures = 0
    exports = set()
    renames = {}   # export file -> cell name -> {column: query's column}
    trees = {}     # export file -> cell name -> the query's columns (TreeView trees)
    for path in a.apply:
        if path.name.endswith(".translated.apply.json"):
            continue  # an output of an earlier run
        stem = path.name.split(".")[0]
        exports.add(path.parent / f"{stem}.export.json")
        nb = json.loads(path.read_text())
        set_defaults(nb.get("variables", []), nb["cells"], overrides)
        variables = {v["name"]: v["value"] for v in nb.get("variables", [])}
        variables.update(overrides)
        declare = "DECLARE " + ", ".join(f"@{k} := {v}" for k, v in variables.items()) + " "
        for cell in nb["cells"]:
            if cell.get("type") != "sql" or not cell.get("value"):
                continue
            text, done, left = fill(cell["value"], tr)
            for name in left:
                print(f"[{path.name}] {cell['name']}: {name} left TODO (no translation)")
            for name in done:
                sql = tr[name]
                if WRITE.match(sql):
                    print(f"[{path.name}] {cell['name']}: {name} is a write, not executed")
                    continue
                n, cols, err = run(a.host, declare + sql)
                status = f"ERROR {err}" if err else f"{n} rows"
                failures += bool(err)
                print(f"[{path.name}] {cell['name']}: {name}: {status}")
                changes, missing = fix_columns(cell, cols, sql)
                tree = fix_tree_path(cell.get("chart_config"), cols)
                if tree:
                    trees.setdefault(path.parent / f"{stem}.export.json", {})[cell["name"]] = cols
                    print(f"  tree levels from the query: {', '.join(tree)}")
                    if "size" not in cols:
                        missing.append("size (tree)")
                elif tree == [] and not err:
                    missing.append("root and level1..levelN (tree)")
                for ch in changes:
                    old, new = ch.split(" -> ", 1)
                    renames.setdefault(path.parent / f"{stem}.export.json", {}).setdefault(
                        cell["name"], {})[old] = new
                if changes:
                    print(f"  columns renamed to the query's (highlight, formats, click, panel): {', '.join(changes)}")
                if missing:
                    failures += 1
                    print(f"  ERROR highlight rules, formats, click or panel roles name columns the query "
                          f"does not return: {', '.join(missing)}")
                journal.record("dashboards", "fill translated SQL into a notebook cell",
                               subject=f"dashboard:{stem}",
                               input={"cell": cell["name"], "data_source": name}, output=sql,
                               status="error" if err or missing else "filled and runs",
                               evidence=err or {"rows": n, "highlight_renamed": changes,
                                                "highlight_missing": missing})
            cell["value"] = text
        out = (a.outdir or path.parent) / path.name.replace(".apply.json", ".translated.apply.json")
        out.write_text(json.dumps(nb, indent=1) + "\n")
        print(f"wrote {out}")
    for e in sorted(exports):
        if e.exists():
            fill_export(e, tr, a.outdir, overrides, renames.get(e), trees.get(e))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
