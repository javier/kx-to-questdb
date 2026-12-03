""".risk.eod each 2026.07.01 2026.07.02; select from riskEod

End of day job (write-back). For each trade date d, in order:
  t:`ts xasc select ts, user, notional:qty*price from executions where tradeDate=d;
  r:0!select breaches:sum expo=0f, expo:last expo by user from .risk.expo t;
  `riskEod upsert `date`user`breaches`expo xcols update date:d from r;
where .risk.expo lj's accounts.limit as lim and runs, per user in table order,
  {[l;x;y] $[l<x+y; 0f; x+y]}[first lim]\\[0f; notional]
riskEod starts empty (date d, user s, breaches j, expo f) and upsert on an
unkeyed table appends, so `select from riskEod` is the 2026.07.01 rows sorted
by user, then the 2026.07.02 rows sorted by user.

q semantics reproduced here:
- Each date is a separate call: the scan restarts from 0f per user per date.
- `ts xasc` is stable and executions is already in ts order: rows are read in
  table order (designated timestamp, ties in load order).
- notional: real * float is a float (DOUBLE in SQL).
- lj: users without an account get a null limit; a null is below every
  value, so a null limit always resets to 0f; `l < null` is false, so a null
  running value is kept and propagates. 0w limit is +infinity: never resets.
- breaches counts expo = 0f (null is not 0f) as a long; expo is the last one.

QuestDB target: riskEod with `date` as the designated TIMESTAMP (midnight of
the trade date; a q date has no time) and DEDUP UPSERT KEYS(date, user), the
identity of a q row here, so a rerun replaces rather than duplicates.
RESULT_SQL orders by date, user, which is q's append order.
Reads bind the date ($1); rows are written with the QWP sender, never as
values formatted into SQL.
"""
import datetime as dt
import math

TABLE = "riskEod"
DATES = ["2026-07-01", "2026-07-02"]

RESULT_SQL = f"SELECT date, user, breaches, expo FROM {TABLE} ORDER BY date, user"

CREATE_SQL = (
    f"CREATE TABLE IF NOT EXISTS {TABLE} ("
    "date TIMESTAMP, user SYMBOL, breaches LONG, expo DOUBLE"
    ") TIMESTAMP(date) PARTITION BY DAY WAL DEDUP UPSERT KEYS(date, user)"
)
READ_SQL = ("SELECT user, qty * price AS notional FROM executions "
            "WHERE tradeDate = $1::date")
LIMIT_SQL = "SELECT user, \"limit\" AS lim FROM accounts"
WAIT_SQL = f"SELECT wait_wal_table('{TABLE}')"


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


def eod(db, d, lims):
    t = db.query(READ_SQL, [d]).to_arrow()
    state = {}
    for user, notional in zip(t.column("user").to_pylist(), t.column("notional").to_pylist()):
        x, n = state.get(user, (0.0, 0))
        e = step(lims.get(user), x, notional)
        state[user] = (e, n + (1 if (not is_null(e) and e == 0.0) else 0))
    users = sorted(state, key=lambda u: "" if u is None else u)
    return [(d, u, state[u][1], state[u][0]) for u in users]


def run(db, params):
    db.execute(CREATE_SQL)
    lims = limits(db)
    rows = []
    for d in DATES:
        rows.extend(eod(db, d, lims))
    with db.sender() as s:
        for d, u, b, e in rows:
            at = dt.datetime.fromisoformat(d).replace(tzinfo=dt.timezone.utc)
            s.row(TABLE, symbols={"user": u},
                  columns={"breaches": int(b), "expo": None if is_null(e) else float(e)}, at=at)
        s.flush(wait=True)
    db.query(WAIT_SQL).to_arrow()  # a table name, not a value: wait_wal_table takes no bind
    return None
