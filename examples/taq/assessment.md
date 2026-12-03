# Assessment

Source: `/data/taq/tiny/parquet/rowgroup`. Tables: 4.

## exnames

- rows: 19 in 1 parquet file(s)
- designated timestamp: as_of, PARTITION BY YEAR
- source row order: table
- no time column of its own: as_of (the load time) added as the designated timestamp, so the table is WAL and partitioned like the others. Translations never return as_of; a reload with --append adds a snapshot, read the latest with LATEST ON as_of PARTITION BY <key>. Give dedup_keys [as_of, <key>] in overrides.json to make reloading the same snapshot replace rows

| column | q type | attr | QuestDB | load | notes |
|---|---|---|---|---|---|
| ex | c (char) |  | SYMBOL | cast |  |
| name | s (symbol) |  | SYMBOL | cast |  |
| as_of | (added) |  | TIMESTAMP | load_time | added by the migration (not in q): when this snapshot was loaded |

## master

- rows: 87 in 1 parquet file(s)
- partition dates: 2026-07-01 to 2026-07-01 (1)
- designated timestamp: as_of, PARTITION BY YEAR
- source row order: table
- no time column of its own: as_of (the load time) added as the designated timestamp, so the table is WAL and partitioned like the others. Translations never return as_of; a reload with --append adds a snapshot, read the latest with LATEST ON as_of PARTITION BY <key>. Give dedup_keys [as_of, <key>] in overrides.json to make reloading the same snapshot replace rows
- restaged to Parquet before load: columns ['specialistPostNumber']

| column | q type | attr | QuestDB | load | notes |
|---|---|---|---|---|---|
| sym | s (symbol) |  | SYMBOL | cast |  |
| description | s (symbol) |  | SYMBOL | cast |  |
| cusip | s (symbol) |  | SYMBOL | cast |  |
| securityType | s (symbol) |  | SYMBOL | cast |  |
| SIPSymbol | s (symbol) |  | SYMBOL | cast |  |
| oldSym | s (symbol) |  | SYMBOL | cast |  |
| testSymFlag | b (boolean) |  | BOOLEAN | copy |  |
| ex | c (char) |  | SYMBOL | cast |  |
| tap | c (char) |  | SYMBOL | cast |  |
| unit | h (short) |  | SHORT | cast |  |
| roundLot | h (short) |  | SHORT | cast |  |
| NYSEIndustryCode | s (symbol) |  | SYMBOL | cast |  |
| sharesOutstanding | f (float) |  | DOUBLE | copy |  |
| haltDelayReason | s (symbol) |  | SYMBOL | cast |  |
| specialistClearingAgent | s (symbol) |  | SYMBOL | cast |  |
| specialistClearingNumber | s (symbol) |  | SYMBOL | cast |  |
| specialistPostNumber | h (short) |  | INT | copy, restage int32 | 74 nulls: SHORT is not nullable, loaded as INT |
| specialistPanel | c (char) |  | SYMBOL | cast |  |
| tradedOnNYSEMKT | b (boolean) |  | BOOLEAN | copy |  |
| tradedOnNASDAQBX | b (boolean) |  | BOOLEAN | copy |  |
| tradedOnNSX | b (boolean) |  | BOOLEAN | copy |  |
| tradedOnFINRA | b (boolean) |  | BOOLEAN | copy |  |
| tradedOnISE | b (boolean) |  | BOOLEAN | copy |  |
| tradedOnEdgeA | b (boolean) |  | BOOLEAN | copy |  |
| tradedOnEdgeX | b (boolean) |  | BOOLEAN | copy |  |
| tradedOnNYSETexas | b (boolean) |  | BOOLEAN | copy |  |
| tradedOnNYSE | b (boolean) |  | BOOLEAN | copy |  |
| tradedOnArca | b (boolean) |  | BOOLEAN | copy |  |
| tradedOnNasdaq | b (boolean) |  | BOOLEAN | copy |  |
| tradedOnCBOE | b (boolean) |  | BOOLEAN | copy |  |
| tradedOnPSX | b (boolean) |  | BOOLEAN | copy |  |
| tradedOnBATSY | b (boolean) |  | BOOLEAN | copy |  |
| tradedOnBATS | b (boolean) |  | BOOLEAN | copy |  |
| tradedOnIEX | b (boolean) |  | BOOLEAN | copy |  |
| tickPilotIndicator | s (symbol) |  | SYMBOL | cast |  |
| effectiveDate | p (timestamp) |  | TIMESTAMP_NS | cast |  |
| tradedOnLTSE | b (boolean) |  | BOOLEAN | copy |  |
| tradedOnMEMX | b (boolean) |  | BOOLEAN | copy |  |
| tradedOnMIAX | b (boolean) |  | BOOLEAN | copy |  |
| as_of | (added) |  | TIMESTAMP | load_time | added by the migration (not in q): when this snapshot was loaded |

## quote

- rows: 9,168,839 in 1 parquet file(s)
- partition dates: 2026-07-01 to 2026-07-01 (1)
- designated timestamp: time, PARTITION BY DAY
- source row order: sym,time
- export is sorted by sym, then time (an HDB parted on sym): a plain q select returns sym-major order; translations that keep table order need ORDER BY sym, time
- export not in time order (sym,time), up to 9,168,839 rows a date: stage rewrites each date sorted by time (stable), so the load appends in time order instead of merging every file into the whole day (the order of rows with equal timestamps is kept; q's table order still needs the ORDER BY noted above)
- restaged to Parquet before load: time order

| column | q type | attr | QuestDB | load | notes |
|---|---|---|---|---|---|
| time | n (timespan) |  | TIMESTAMP_NS | date_plus |  |
| ex | c (char) |  | SYMBOL | cast |  |
| sym | s (symbol) |  | SYMBOL INDEX | cast |  |
| bid | e (real) |  | FLOAT | copy |  |
| bsize | i (int) |  | INT | copy |  |
| ask | e (real) |  | FLOAT | copy |  |
| asize | i (int) |  | INT | copy |  |
| cond | c (char) |  | SYMBOL | cast |  |
| seq | i (int) |  | INT | copy |  |
| nationalBBOIndicator | c (char) |  | SYMBOL | cast |  |
| finraBBOIndicator | s (symbol) |  | SYMBOL | cast |  |
| finraADFMpidIndicator | s (symbol) |  | SYMBOL | cast |  |
| corr | s (symbol) |  | SYMBOL | cast |  |
| source | c (char) |  | SYMBOL | cast |  |
| retailInterestIndicator | c (char) |  | SYMBOL | cast |  |
| shortSaleRestrictionIndicator | c (char) |  | SYMBOL | cast |  |
| LULDBBOIndicator | s (symbol) |  | SYMBOL | cast |  |
| SIPGeneratedMessageIdentifier | c (char) |  | SYMBOL | cast |  |
| nationalBBOLULDIndicator | c (char) |  | SYMBOL | cast |  |
| participantTimestamp | n (timespan) |  | TIMESTAMP_NS | date_plus |  |
| FINRAADFTimestamp | n (timespan) |  | TIMESTAMP_NS | date_plus |  |
| FINRAADFMarketParticipantQuoteIndicator | s (symbol) |  | SYMBOL | cast |  |
| securityStatusIndicator | c (char) |  | SYMBOL | cast |  |

## trade

- rows: 759,435 in 1 parquet file(s)
- partition dates: 2026-07-01 to 2026-07-01 (1)
- designated timestamp: time, PARTITION BY DAY
- source row order: sym,time
- export is sorted by sym, then time (an HDB parted on sym): a plain q select returns sym-major order; translations that keep table order need ORDER BY sym, time
- restaged to Parquet before load: columns ['tradeId']

| column | q type | attr | QuestDB | load | notes |
|---|---|---|---|---|---|
| time | n (timespan) |  | TIMESTAMP_NS | date_plus |  |
| ex | c (char) |  | SYMBOL | cast |  |
| sym | s (symbol) |  | SYMBOL INDEX | cast |  |
| cond | s (symbol) |  | SYMBOL | cast |  |
| size | e (real) |  | FLOAT | copy |  |
| price | e (real) |  | FLOAT | copy |  |
| stop | c (char) |  | SYMBOL | cast |  |
| corr | h (short) |  | SHORT | cast |  |
| seq | i (int) |  | INT | copy |  |
| tradeId | j (long) |  | LONG | copy, restage int64 | uint64 restaged as int64; values above 2^63-1 would overflow |
| source | c (char) |  | SYMBOL | cast |  |
| tradeReportingFacility | c (char) |  | SYMBOL | cast |  |
| participantTimestamp | n (timespan) |  | TIMESTAMP_NS | date_plus |  |
| tradeReportingFacilityTRFTimestamp | n (timespan) |  | TIMESTAMP_NS | date_plus |  |
| tradeThroughExemptIndicator | b (boolean) |  | BOOLEAN | copy |  |
