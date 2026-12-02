""".risk.breaches[]: per user running notional with a reset, then a summary.

q:
  t:`ts xasc select ts, user, notional:qty*price from executions;
  t:t lj `user xkey select user, lim:limit from accounts;
  update expo:{[l;x;y] $[l<x+y; 0f; x+y]}[first lim]\\[0f; notional] by user from t
  select breaches:sum expo=0f, expo:last expo by user from t

q semantics reproduced here:
- `ts xasc` is a stable sort; executions is already in ts order (attr s), so
  table order is read as is (QuestDB returns designated timestamp order, ties
  in load order, which is the export's ts order).
- notional is real * float, a float: qty (FLOAT) widened to double times
  price, computed in SQL as a DOUBLE.
- lj: one lim per user from accounts (user is unique there, attr u); a user
  with no account gets a null limit. A 0w limit loads as +infinity.
- The scan is a binary scan with seed 0f, per user in table order:
  s = x + y; result 0f if l < s else s. q null comparison rules: a null is
  less than any value, so a null limit makes `l < s` true (always reset to 0);
  and `l < null` is false for any l, so a null s (null notional) is kept and
  then propagates (null + y is null).
- breaches: count of rows whose expo equals 0f (a null expo is not 0f), as a
  long; expo: last expo of the user (null stays null).
- `select ... by user` is keyed by user, sorted by user.
"""
import math

READ_SQL = "SELECT user, qty * price AS notional FROM executions"
LIMIT_SQL = "SELECT user, \"limit\" AS lim FROM accounts"


def is_null(v):
    return v is None or (isinstance(v, float) and math.isnan(v))


def step(lim, x, y):
    """{[l;x;y] $[l<x+y; 0f; x+y]} with q's null ordering."""
    s = math.nan if is_null(x) or is_null(y) else x + y
    if is_null(s):
        less = False  # nothing is below a null, a null limit included
    elif is_null(lim):
        less = True  # a null limit is below every value
    else:
        less = lim < s
    return 0.0 if less else s


def limits(db):
    out = {}
    for row in db.query(LIMIT_SQL).to_arrow().to_pylist():
        out.setdefault(row["user"], row["lim"])  # first row per key, as lj
    return out


def breaches(rows, lims):
    """rows: (user, notional) in table order. Returns {user: (breaches, expo)}."""
    state = {}
    for user, notional in rows:
        x, n = state.get(user, (0.0, 0))
        e = step(lims.get(user), x, notional)
        state[user] = (e, n + (1 if (not is_null(e) and e == 0.0) else 0))
    return {u: (n, e) for u, (e, n) in state.items()}


def summarize(res):
    users = sorted(res, key=lambda u: "" if u is None else u)
    return {
        "user": users,
        "breaches": [int(res[u][0]) for u in users],
        "expo": [None if is_null(res[u][1]) else float(res[u][1]) for u in users],
    }


def run(db, params):
    t = db.query(READ_SQL).to_arrow()
    rows = zip(t.column("user").to_pylist(), t.column("notional").to_pylist())
    out = summarize(breaches(rows, limits(db)))
    import pyarrow as pa
    return pa.table({
        "user": pa.array(out["user"], pa.string()),
        "breaches": pa.array(out["breaches"], pa.int64()),
        "expo": pa.array(out["expo"], pa.float64()),
    })
