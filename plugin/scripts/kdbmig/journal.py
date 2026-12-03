"""The migration journal: an append-only record of everything a migration
did, one JSON object per line in journal.jsonl in the migration directory.

Scripts call record(); the agent and the user's decisions go through
`kdbmig journal add`; `kdbmig journal render` turns the file into
MIGRATION_LOG.md. A record says what was acted on (subject), what went in
(input), what came out (output), who decided (actor: script, agent or user)
and why, when the result is more than a direct translation (note).

Where records go, in order:
  KDBMIG_JOURNAL_STDOUT=1   printed as `@@kdbmig-journal {json}` lines;
                            `kdbmig run` strips them from the output and
                            appends them to the local journal, so a script
                            run on a remote host still writes to the one
                            journal next to kdbmig.json
  KDBMIG_JOURNAL=path       appended to that file
  neither                   not recorded (a script run by hand)
"""
import datetime as dt
import hashlib
import json
import os
import sys
from pathlib import Path

MARK = "@@kdbmig-journal "
ACTORS = ("script", "agent", "user")
SUBJECT_KINDS = ("table", "query", "function", "dashboard", "permission", "view", "client", "run", "migration")
HEADINGS = {"table": "Tables", "query": "Queries", "function": "q functions", "dashboard": "Dashboards",
            "permission": "Permissions", "view": "Views", "client": "Clients", "run": "Script runs",
            "migration": "Migration"}


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def file_ref(path) -> dict:
    """A file named in a record: its path and content hash, so a later
    reader can tell whether it changed."""
    p = Path(path)
    if not p.is_file():
        return {"path": str(path), "missing": True}
    return {"path": str(path), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()[:16]}


def entry(step: str, action: str, *, actor: str = "script", subject=None, input=None, output=None,
          note: str = None, status: str = None, evidence=None) -> dict:
    if actor not in ACTORS:
        raise ValueError(f"actor must be one of {ACTORS}")
    e = {"ts": now(), "step": step, "action": action, "actor": actor}
    if subject is not None:
        kind, _, ident = subject.partition(":") if isinstance(subject, str) else (subject[0], "", subject[1])
        if kind not in SUBJECT_KINDS:
            raise ValueError(f"subject kind must be one of {SUBJECT_KINDS}")
        e["subject"] = f"{kind}:{ident}"
    for k, v in (("input", input), ("output", output), ("note", note), ("status", status), ("evidence", evidence)):
        if v is not None:
            e[k] = v
    for k in ("KDBMIG_RUN", "KDBMIG_SCRIPTS"):
        if os.environ.get(k):
            e[k[7:].lower()] = os.environ[k]
    if os.environ.get("KDBMIG_SCRIPT"):
        e["script"] = os.environ["KDBMIG_SCRIPT"]
    return e


def write(e: dict) -> None:
    line = json.dumps(e, ensure_ascii=False, default=str)
    if os.environ.get("KDBMIG_JOURNAL_STDOUT") == "1":
        sys.stdout.write(MARK + line + "\n")
        sys.stdout.flush()
    elif os.environ.get("KDBMIG_JOURNAL"):
        with open(os.environ["KDBMIG_JOURNAL"], "a", encoding="utf-8") as f:
            f.write(line + "\n")


def record(step: str, action: str, **kw) -> dict:
    e = entry(step, action, **kw)
    write(e)
    return e


def append(path, e: dict) -> None:
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(e, ensure_ascii=False, default=str) + "\n")


def read(path) -> list:
    p = Path(path)
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


# ------------------------------------------------------------------ render

def _is_sql(text: str) -> bool:
    """QuestDB SQL as the plugin writes it: upper-case keywords after any
    -- note lines (q is lower case)."""
    body = [l for l in text.strip().splitlines() if l.strip() and not l.lstrip().startswith("--")]
    return bool(body) and body[0].lstrip().startswith(
        ("CREATE ", "INSERT ", "SELECT ", "DROP ", "WITH ", "DECLARE ", "ALTER ", "GRANT "))


def _block(v) -> str:
    if isinstance(v, dict) and isinstance(v.get("sql"), str):
        rest = {k: x for k, x in v.items() if k != "sql"}
        if set(rest) == {"file"}:
            head = _block(rest["file"])
        else:
            head = _block(rest).rstrip("\n") if rest else ""
        return f"{head}\n\n```sql\n{v['sql'].rstrip()}\n```\n"
    if isinstance(v, dict) and set(v) <= {"path", "sha256", "missing"}:
        return f" `{v['path']}`" + (f" (sha256 {v['sha256']})" if v.get("sha256") else " (missing)")
    if isinstance(v, str) and _is_sql(v):
        return f"\n\n```sql\n{v.rstrip()}\n```\n"
    if isinstance(v, str):
        fence = "q" if v.lstrip().startswith(("select", "{", "exec", "update")) else ""
        if "\n" in v or len(v) > 100:
            return f"\n\n```{fence}\n{v.rstrip()}\n```\n"
        return f" `{v}`" if len(v) < 100 else f" {v}"
    return f"\n\n```json\n{json.dumps(v, indent=1, ensure_ascii=False, default=str)}\n```\n"


def render(entries: list) -> str:
    """MIGRATION_LOG.md: a summary, then every subject with its history in
    order, then decisions not tied to one subject."""
    out = ["# Migration log", "",
           "Generated from `journal.jsonl` by `kdbmig journal render`; edit the journal, not this file.", ""]
    if not entries:
        return "\n".join(out + ["No entries yet.", ""])
    runs = {e.get("run") for e in entries if e.get("run")}
    by_actor = {a: sum(e["actor"] == a for e in entries) for a in ACTORS}
    out += [f"- {len(entries)} entries from {entries[0]['ts']} to {entries[-1]['ts']}, "
            f"{len(runs)} script run{'s' if len(runs) != 1 else ''}",
            f"- by scripts {by_actor['script']}, by the agent {by_actor['agent']}, user decisions {by_actor['user']}",
            f"- with notes (more than a direct translation): {sum(1 for e in entries if e.get('note'))}", ""]

    statuses = {}
    for e in entries:
        if e.get("subject") and e.get("status"):
            statuses[e["subject"]] = e["status"]
    if statuses:
        out += ["## Latest status per object", "", "| Object | Status |", "|---|---|"]
        out += [f"| `{s}` | {st} |" for s, st in sorted(statuses.items())]
        out.append("")

    subjects = {}
    for e in entries:
        subjects.setdefault(e.get("subject") or "", []).append(e)
    for kind in SUBJECT_KINDS:
        group = sorted(s for s in subjects if s.startswith(kind + ":"))
        if not group:
            continue
        out += [f"## {HEADINGS[kind]}", ""]
        for s in group:
            out += [f"### `{s.split(':', 1)[1]}`", ""]
            for e in subjects[s]:
                out.append(_line(e))
            out.append("")
    if subjects.get(""):
        out += ["## Other", ""] + [_line(e) for e in subjects[""]] + [""]
    return "\n".join(out)


def _line(e: dict) -> str:
    who = {"script": e.get("script", "script"), "agent": "agent", "user": "**user decision**"}[e["actor"]]
    s = f"- {e['ts'][:19].replace('T', ' ')} · {e['step']} · {e['action']} ({who})"
    if e.get("status"):
        s += f" → **{e['status']}**"
    if e.get("note"):
        s += f"\n  - note: {e['note']}"
    for k in ("input", "output", "evidence"):
        if k in e:
            s += f"\n  - {k}:" + _block(e[k]).replace("\n", "\n    ")
    return s
