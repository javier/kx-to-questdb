/ TAQ cut into memory the way KX's in-memory benchmark holds it: column types
/ and names from KX's taq schemas, sym spaces to dots, test symbols dropped,
/ sorted by time (stable, from file order), g# on sym; exnames as symbols;
/ the benchmark's query parameters and .pvt helpers loaded.
/ q serve.q SRC YYYYMMDD PARAMDIR BENCHSRC -p PORT
src:.z.x 0; ds:.z.x 1; pdir:.z.x 2; bsrc:.z.x 3;
path:{hsym `$src,"/",x};
ncols:{count "|" vs first read0 path x};

/ master: only what the test symbol filter needs
mf:"EQY_US_ALL_REF_MASTER_",ds,".psv";
mt:@[ncols[mf]#" ";0 6;:;"*B"];
mst:(mt;enlist"|") 0: path mf;
tst:exec `$"."^Symbol from mst where Test_Symbol_Flag;
/ master as KX's parser keeps it: its 39 columns (newer trailing columns
/ ignored), letters Z only, test symbols dropped, sym spaces to dots
mn:`sym`description`cusip`securityType`SIPSymbol`oldSym`testFlag`ex`tape`unit`roundLot`NYSEIndustryCode`sharesOutstanding`haltDelayReason`specialistClearingAgent`specialistClearingNumber`specialistPostNumber`specialistPanel`tradedOnNYSEMKT`tradedOnNASDAQBX`tradedOnNSX`tradedOnFINRA`tradedOnISE`tradedOnEdgeA`tradedOnEdgeX`tradedOnNYSETexas`tradedOnNYSE`tradedOnArca`tradedOnNasdaq`tradedOnCBOE`tradedOnPSX`tradedOnBATSY`tradedOnBATS`tradedOnIEX`tickPilotIndicator`effectiveDate`tradedOnLTSE`tradedOnMEMX`tradedOnMIAX;
mty:"**SSSSBCCHHSFCSSHC","BBBBBBBBBBBBBBBB","CDBBB";
master:mn xcol (ncols[mf]#mty,ncols[mf]#" ";enlist"|") 0: path mf;
master:update `$"."^sym from select from master where sym[;0]="Z", not testFlag;
conv:{[t] t:update `$"."^sym from t; select from t where not sym in tst};

tf:"EQY_US_ALL_TRADE_",ds,".psv";
tn:`time`ex`sym`cond`size`price`stop`corr`seq`tradeId`source`tradeReportingFacility`participantTimestamp`tradeReportingFacilityTRFTimestamp`tradeThroughExemptIndicator;
trade:conv tn xcol ("NC*SEESHIJCSNNB";enlist"|") 0: path tf;

qf:"SPLITS_US_ALL_BBO_Z_",ds,".psv";
qn:`time`ex`sym`bid`bsize`ask`asize`cond`seq`nationalBBOIndicator`finraBBOIndicator`finraADFMpidIndicator`corr`source`retailInterestIndicator`shortSaleRestrictionIndicator`LULDBBOIndicator`SIPGeneratedMessageIdentifier`nationalBBOLULDIndicator`participantTimestamp`FINRAADFTimestamp`FINRAADFMarketParticipantQuoteIndicator`securityStatusIndicator;
quote:conv qn xcol ("NC*EIEICICCCCCCCCCCNNCC";enlist"|") 0: path qf;

trade:update `g#sym from `time xasc trade;
quote:update `g#sym from `time xasc quote;

exnames:"ABCDIJKLMNPSTQVWXYZ"!`$("NYSE American";"NASDAQ OMX BX";"NYSE National";"FINRA Alternative Display Facility";
  "International Securities Exchange";"Cboe EDGA Exchange";"Cboe EDGX Exchange";
  "Long-Term Stock Exchange";"Chicago Stock Exchange";
  "New York Stock Exchange";"NYSE Arca";"Consolidated Tape System";"NASDAQ Stock Market";
  "NASDAQ Stock Exchange";"The Investors' Exchange";"Chicago Broad Options Exchange";
  "NASDAQ OMX PSX";"Cboe BYX Exchange";"Cboe BZX Exchange");

system "l ",bsrc,"/getQueryParameters.q";
system "l ",bsrc,"/pivot.q";
getQueryParameters hsym `$pdir;
-1 "loaded master ",string[count master],", trade ",string[count trade],", quote ",string[count quote],", test symbols ",string count tst;
