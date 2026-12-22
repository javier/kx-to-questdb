#!/usr/bin/env python3
"""Write a synthetic week of NYSE Daily TAQ files for the TAQ desk dashboard.

The files follow the layout of NYSE's Daily TAQ PSVs as KX's TAQ tooling
reads them (EQY_US_ALL_REF_MASTER_<date>.psv, EQY_US_ALL_TRADE_<date>.psv,
SPLITS_US_ALL_BBO_<letter>_<date>.psv, without the END trailer), with every
column of the TAQ example's tables. They go through the same path as the
TAQ migration in examples/taq: KX's taqToParquet converter, then the
plugin's assess, stage, load and verify_load with examples/taq/overrides.json.
Only the values are made up: eight fictional tickers, five trading days.

- prices: a per-second random walk per symbol, carried from day to day, with
  a drift per day, so names close up or down and the last day has movers;
- trades: about 120,000 a day, U-shaped through the session, on the US
  venues with off-exchange reports (D, with a TRF and its timestamp) the
  largest share; sale conditions regular, odd lot and ISO; sizes heavy
  tailed, larger for cheaper names; volume per day varies around each
  name's level, so the last day runs ahead of or behind the average;
- quotes: each lit venue's best bid and offer, at or a few ticks behind the
  national best, spreads wider just after the open.

  python3 -I make_taq_psv.py OUTDIR
"""
import math
import random
import sys
from pathlib import Path

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
DATES = ["20261214", "20261215", "20261216", "20261217", "20261218"]
OPEN_S, CLOSE_S = 9 * 3600 + 1800, 16 * 3600
SESSION = CLOSE_S - OPEN_S
TRADES_PER_DAY = 120_000
QUOTES_PER_TRADE = 2.5

# symbol: (description, listing exchange, tape, weight, price level, spread factor, volume level by day)
SYMS = {
    "ACME": ("Acme Industrial Holdings", "N", "A", 0.17, 182.4, 1.0, 1.0),
    "GLBX": ("Globex Logistics Corp", "N", "A", 0.10, 47.6, 2.6, 1.0),
    "NOVA": ("Nova Systems Inc", "Q", "C", 0.20, 311.2, 0.8, 1.0),
    "ORBT": ("Orbit Communications Inc", "Q", "C", 0.11, 88.9, 1.7, 1.0),
    "PYRA": ("Pyramid Resources Co", "N", "A", 0.07, 23.15, 4.2, 1.0),
    "QNTM": ("Quantum Devices Inc", "Q", "C", 0.12, 142.7, 1.3, 1.0),
    "RIVR": ("River Health Partners", "P", "B", 0.09, 64.3, 2.1, 1.0),
    "SOLR": ("Solar Grid Energy Corp", "Q", "C", 0.14, 215.8, 0.9, 1.0),
}
# drift over the day, per symbol and date: the last day has clear movers
DRIFT_LAST = {"NOVA": 0.026, "ACME": 0.012, "SOLR": 0.016, "QNTM": -0.023, "ORBT": -0.007,
              "GLBX": -0.018, "RIVR": 0.004, "PYRA": 0.009}
# last day's volume against the week's level: some names busy, some quiet
VOL_LAST = {"NOVA": 1.05, "ACME": 0.85, "SOLR": 0.95, "QNTM": 1.22, "ORBT": 0.91,
            "GLBX": 0.80, "RIVR": 1.28, "PYRA": 0.76}
VENUES = {"D": 0.37, "Q": 0.16, "N": 0.13, "P": 0.10, "Z": 0.09, "K": 0.08, "V": 0.04, "X": 0.03}
LIT = [v for v in VENUES if v != "D"]
CONDS = [("@", 0.70), ("@ I", 0.14), ("@F", 0.12), ("@F I", 0.04)]

MASTER_COLS = ["Symbol", "Security_Description", "CUSIP", "Security_Type", "SIP_Symbol", "Old_Symbol",
               "Test_Symbol_Flag", "Listed_Exchange", "Tape", "Unit_Of_Trade", "Round_Lot",
               "NYSE_Industry_Code", "Shares_Outstanding", "Halt_Delay_Reason", "Specialist_Clearing_Agent",
               "Specialist_Clearing_Number", "Specialist_Post_Number", "Specialist_Panel", "TradedOnNYSEMKT",
               "TradedOnNASDAQBX", "TradedOnNSX", "TradedOnFINRA", "TradedOnISE", "TradedOnEdgeA",
               "TradedOnEdgeX", "TradedOnNYSETexas", "TradedOnNYSE", "TradedOnArca", "TradedOnNasdaq",
               "TradedOnCBOE", "TradedOnPSX", "TradedOnBATSY", "TradedOnBATS", "TradedOnIEX",
               "Tick_Pilot_Indicator", "Effective_Date", "TradedOnLTSE", "TradedOnMEMX", "TradedOnMIAX"]
TRADE_COLS = ["Time", "Exchange", "Symbol", "Sale Condition", "Trade Volume", "Trade Price",
              "Trade Stop Stock Indicator", "Trade Correction Indicator", "Sequence Number", "Trade Id",
              "Source of Trade", "Trade Reporting Facility", "Participant Timestamp",
              "Trade Reporting Facility TRF Timestamp", "Trade Through Exempt Indicator"]
QUOTE_COLS = ["Time", "Exchange", "Symbol", "Bid_Price", "Bid_Size", "Offer_Price", "Offer_Size",
              "Quote_Condition", "Sequence_Number", "National_BBO_Ind", "FINRA_BBO_Indicator",
              "FINRA_ADF_MPID_Indicator", "Quote_Cancel_Correction", "Source_Of_Quote",
              "Retail_Interest_Indicator", "Short_Sale_Restriction_Indicator", "LULD_BBO_Indicator",
              "SIP_Generated_Message_Identifier", "National_BBO_LULD_Indicator", "Participant_Timestamp",
              "FINRA_ADF_Timestamp", "FINRA_ADF_Market_Participant_Quote_Indicator",
              "Security_Status_Indicator"]

rng = random.Random(20261218)


def taq_time(ns_of_day):
    """HHMMSSNNNNNNNNN, the time of day format of Daily TAQ."""
    s, ns = divmod(ns_of_day, 1_000_000_000)
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h:02d}{m:02d}{sec:02d}{ns:09d}"


def pick(weights):
    u, acc = rng.random(), 0.0
    for k, w in weights:
        acc += w
        if u < acc:
            return k
    return weights[-1][0]


def intraday_offset():
    """Seconds after the open, U-shaped: busy open and close, quiet middle."""
    while True:
        t = rng.random() * SESSION
        dens = 1 + 2 * math.exp(-t / 1800) + 1.5 * math.exp(-(SESSION - t) / 1800)
        if rng.random() * 4.5 < dens:
            return t


def master_rows():
    rows = []
    for i, (s, (desc, ex, tape, *_)) in enumerate(SYMS.items()):
        flags = {v: "N" for v in MASTER_COLS if v.startswith("TradedOn")}
        for v in ("TradedOnNYSE", "TradedOnArca", "TradedOnNasdaq", "TradedOnCBOE", "TradedOnIEX",
                  "TradedOnFINRA", "TradedOnEdgeX", "TradedOnBATS", "TradedOnPSX", "TradedOnMEMX"):
            flags[v] = "Y"
        r = {"Symbol": s, "Security_Description": desc, "CUSIP": f"9{i:02d}{s}0X"[:9],
             "Security_Type": "A" if i % 3 else "AB", "SIP_Symbol": s, "Old_Symbol": "",
             "Test_Symbol_Flag": "N", "Listed_Exchange": ex, "Tape": tape, "Unit_Of_Trade": "100",
             "Round_Lot": "100", "NYSE_Industry_Code": "" if ex != "N" else f"{1000 + 37 * i}",
             "Shares_Outstanding": f"{rng.randint(80, 2400) * 1e6:.0f}", "Halt_Delay_Reason": "",
             "Specialist_Clearing_Agent": "" if ex != "N" else "DMM1",
             "Specialist_Clearing_Number": "" if ex != "N" else f"0{150 + i}",
             "Specialist_Post_Number": "" if ex != "N" else str(10 + i),
             "Specialist_Panel": "" if ex != "N" else "ABCD"[i % 4],
             "Tick_Pilot_Indicator": "", "Effective_Date": "20260105" if i == 2 else ""}
        r.update(flags)
        rows.append([r[c] for c in MASTER_COLS])
    return rows


def write_psv(path, cols, rows):
    with open(path, "w", encoding="latin1", newline="") as f:
        f.write("|".join(cols) + "\n")
        for r in rows:
            f.write("|".join(r) + "\n")


def main():
    level = {s: v[4] for s, v in SYMS.items()}
    seq = 1000
    trade_id = 52_983_525_000_000
    for di, date in enumerate(DATES):
        last = di == len(DATES) - 1
        write_psv(OUT / f"EQY_US_ALL_REF_MASTER_{date}.psv", MASTER_COLS, master_rows())
        trades, quotes = [], {}
        for s, (_, _, _, w, _, spread_f, _) in SYMS.items():
            drift = DRIFT_LAST[s] if last else rng.gauss(0, 0.012)
            vol_f = VOL_LAST[s] if last else rng.uniform(0.85, 1.15)
            p0 = level[s]
            # per-second mid path for the session
            sigma = 0.012 / math.sqrt(SESSION)
            mid, x = [], 0.0
            for k in range(SESSION + 1):
                x += rng.gauss(0, sigma)
                mid.append(p0 * (1 + x + drift * k / SESSION))
            tick = 0.01

            def half_spread(t):
                return max(tick, round(p0 * spread_f * 1.6e-4 * (1 + 1.2 * math.exp(-t / 1500)) / 2, 2))

            n = int(TRADES_PER_DAY * w * vol_f)
            ts = sorted(intraday_offset() for _ in range(n))
            for t in ts:
                k = int(t)
                ex = pick(list(VENUES.items()))
                cond = pick(CONDS)
                side = 1 if rng.random() < 0.5 else -1
                px = round(mid[k] + side * half_spread(t), 2)
                lots = math.ceil(-math.log(1 - rng.random()) * 2.5 * (150.0 / p0) ** 0.6)
                size = rng.randint(1, 99) if cond.endswith("I") else 100 * lots
                ns = OPEN_S * 1_000_000_000 + int(t * 1e9)
                part = ns - rng.randint(20_000, 900_000)
                seq += 1
                trade_id += rng.randint(1, 50)
                trf = ex == "D"
                trades.append((s, ns, [taq_time(ns), ex, s, cond, str(size), f"{px:.2f}",
                                       "N" if rng.random() < 0.001 else "", "0", str(seq), str(trade_id),
                                       "N" if ex in ("N", "P") else "C", rng.choice("TQ") if trf else "",
                                       taq_time(part), taq_time(ns - rng.randint(1_000, 50_000)) if trf else "",
                                       "1" if cond.startswith("@F") else "0"]))
            level[s] = mid[-1]
            # quotes: each lit venue's BBO, at the national best or a few ticks behind
            qn = int(n * QUOTES_PER_TRADE)
            # random venues through the day, then each venue refreshes its quote in the last seconds
            qs = [(rng.random() * SESSION, rng.choice(LIT)) for _ in range(qn)]
            qs += [(SESSION - 0.9 + 0.8 * rng.random(), v) for v in LIT]
            for t, ex in sorted(qs):
                k = int(t)
                hs = half_spread(t)
                bid = round(mid[k] - hs - tick * rng.choice((0, 0, 0, 1, 2, 3)), 2)
                ask = round(mid[k] + hs + tick * rng.choice((0, 0, 0, 1, 2, 3)), 2)
                scale = (150.0 / p0) ** 0.6
                bsz = 100 * max(1, int(rng.expovariate(1 / (6 * scale))))
                asz = 100 * max(1, int(rng.expovariate(1 / (6 * scale))))
                ns = OPEN_S * 1_000_000_000 + int(t * 1e9)
                seq += 1
                quotes.setdefault(s[0], []).append((s, ns, [
                    taq_time(ns), ex, s, f"{bid:.2f}", str(bsz), f"{ask:.2f}", str(asz), "R", str(seq),
                    rng.choice("0124"), "", "", "", "N" if ex in ("N", "P") else "C",
                    "A" if rng.random() < 0.02 else "", "0" if rng.random() < 0.01 else "", "",
                    "E" if rng.random() < 0.002 else "", "A" if rng.random() < 0.05 else "",
                    taq_time(ns - rng.randint(20_000, 900_000)), "", "", "E" if rng.random() < 0.001 else ""]))
        # Daily TAQ files are sorted by symbol, then time
        trades.sort(key=lambda r: (r[0], r[1]))
        write_psv(OUT / f"EQY_US_ALL_TRADE_{date}.psv", TRADE_COLS, [r[2] for r in trades])
        for letter, rows in quotes.items():
            rows.sort(key=lambda r: (r[0], r[1]))
            write_psv(OUT / f"SPLITS_US_ALL_BBO_{letter}_{date}.psv", QUOTE_COLS, [r[2] for r in rows])
        print(date, f"{len(trades):,} trades", f"{sum(len(v) for v in quotes.values()):,} quotes")


main()
