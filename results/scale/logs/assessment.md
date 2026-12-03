# Assessment

Source: `/data/taq/small/src`. Tables: 4.

## sm_exnames

- rows: 19 in 1 parquet file(s)
- designated timestamp: none (plain table)
- source row order: table

| column | q type | attr | QuestDB | load | notes |
|---|---|---|---|---|---|
| ex | c (char) |  | SYMBOL | cast |  |
| name | s (symbol) |  | SYMBOL | cast |  |

## sm_master

- rows: 411 in 1 parquet file(s)
- partition dates: 2026-07-01 to 2026-07-01 (1)
- designated timestamp: none (plain table)
- source row order: table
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
| specialistPostNumber | h (short) |  | INT | copy, restage int32 | 363 nulls: SHORT is not nullable, loaded as INT |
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

## sm_quote

- rows: 104,291,293 in 20 parquet file(s)
- partition dates: 2026-07-01 to 2026-07-01 (1)
- designated timestamp: time, PARTITION BY DAY
- source row order: sym,time
- export is sorted by sym, then time (an HDB parted on sym): a plain q select returns sym-major order; translations that keep table order need ORDER BY sym, time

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

## sm_trade

- rows: 3,458,057 in 1 parquet file(s)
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
