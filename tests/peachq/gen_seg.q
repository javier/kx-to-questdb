/ A segmented HDB: the root holds the sym file and par.txt, and the date
/ partitions are spread over two segment directories (q/kb/partition).
/ q gen_seg.q ROOT SEG1 SEG2
/ Table seg_trade, four dates alternating between the segments, p#sym.

root:hsym `$.z.x 0;
segs:(hsym `$.z.x 1;hsym `$.z.x 2);
(` sv root,`par.txt) 0: (1_string segs 0;1_string segs 1);
syms:`AAPL`IBM`MSFT;
mk:{[d;k] `sym`time xasc ([]sym:syms k mod 3;time:09:30:00.000000000+`timespan$1000000000*k;price:100+(k mod 7)%10;size:100*1+k mod 5)};
dates:2026.07.01 2026.07.02 2026.07.03 2026.07.06;
{[i;d]
  t:@[.Q.en[root] mk[d;til 100+i];`sym;`p#];
  (` sv (segs i mod 2),(`$string d),`seg_trade,`) set t;
  }'[til count dates;dates];
-1 "segmented: ",string[count dates]," dates over 2 segments in ",1_string root;
exit 0
