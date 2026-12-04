"""KX's kdb.psv (idx|tags|query|parameter) -> queries.jsonl for capture.py reference.

  python3 -I make_queries.py KDB_PSV OUT_JSONL
"""
import json
import sys

lines = open(sys.argv[1], encoding="utf-8").read().splitlines()
head = lines[0].split("|")
with open(sys.argv[2], "w") as f:
    for line in lines[1:]:
        if not line.strip():
            continue
        cols = line.split("|")
        # the query itself may not contain '|'; check rather than assume
        if len(cols) != len(head):
            sys.exit(f"unexpected '|' in: {line[:80]}")
        r = dict(zip(head, cols))
        f.write(json.dumps({"id": r["idx"], "q": r["query"].strip()}) + "\n")
print("wrote", sys.argv[2])
