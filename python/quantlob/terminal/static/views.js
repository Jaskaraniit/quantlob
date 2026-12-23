// @ts-check
"use strict";
// What is on every screen. A screen is [title, group, rows, whole, call sign]; a row is a list of columns
// [width in twelfths, [panel, height in % of the main area], ...]. `whole`: the screen is about the session, not the moment.
// Panels live in *-panels.js. Each one answers a question; the question is its tooltip.

QL.sections = ["UNIVERSE", "MARKET", "EXECUTION", "STRATEGY", "CROSS-MARKET", "RESEARCH", "PERFORMANCE", "SYSTEM"];
QL.replayGroups = new Set(["MARKET", "EXECUTION", "STRATEGY", "PERFORMANCE"]);
/** Groups that need no market to be loaded. */
QL.freeGroups = new Set(["UNIVERSE", "CROSS-MARKET"]);
QL.views = {
  center: ["Command Center", "UNIVERSE", [[[12, ["grid", 0]]]], true, "CC"],
  watch: ["Watchlist", "UNIVERSE", [[[12, ["watchTable", 50]]], [[3, ["watchPrice", 50]], [3, ["watchSpread", 50]], [3, ["watchFlow", 50]], [3, ["cmpProfile", 50]]]], true, "WL"],
  compare: ["Comparison", "UNIVERSE", [[[8, ["cmpHeat", 62]], [4, ["cmpRank", 62]]], [[4, ["cmpCorr", 38]], [4, ["cmpSpread", 38]], [4, ["cmpProfile", 38]]]], true, "CMP"],
  map: ["Microstructure Map", "UNIVERSE", [[[8, ["mapPlot", 100]], [4, ["mapSide", 32], ["fpStrips", 41], ["fpSpread", 27]]]], true, "MAP"],
  prints: ["Fingerprints", "UNIVERSE", [[[5, ["fpStrips", 43], ["fpFacts", 21], ["fpSpread", 36]], [7, ["fpIntraday", 34], ["fpDays", 33], ["xaBand", 33]]]], true, "FP"],
  datacenter: ["Data Center", "UNIVERSE", [[[8, ["dcTable", 78], ["dcPath", 22]], [4, ["dcChecks", 66], ["dcMinutes", 34]]]], true, "DC"],

  overview: ["Overview", "MARKET", [[[12, ["kpis", 0]]], [[8, ["price", 34], ["heatmap", 37]], [4, ["ladder", 48], ["tape", 23]]], [[2, ["queueImb", 21]], [2, ["ofi", 21]], [2, ["volume", 21]], [2, ["spreadLine", 21]], [2, ["intensity", 21]], [2, ["depthLine", 21]]]], false, "OV"],
  book: ["Order Book", "MARKET", [[[5, ["ladder", 100]], [7, ["orders", 17], ["heatmap", 35], ["depthNow", 22], ["eventLog", 26]]]], false, "OB"],
  depth: ["Depth Heatmap", "MARKET", [[[9, ["heatmap", 68]], [3, ["profile", 34], ["region", 34]]], [[5, ["depthNow", 32]], [7, ["depthTime", 32]]]], false, "HM"],
  tape: ["Trade Tape", "MARKET", [[[7, ["tape", 100]], [5, ["price", 30], ["volume", 24], ["signedVol", 22], ["tradeSizes", 24]]]], false, "TT"],
  flow: ["Order Flow", "MARKET", [[[9, ["volume", 26], ["signedVol", 22], ["flowRates", 26], ["ofi", 26]], [3, ["flowSplit", 50], ["region", 50]]]], false, "OF"],
  liquidity: ["Liquidity", "MARKET", [[[8, ["liqMap", 40], ["liqNet", 28], ["liqScore", 32]], [4, ["churn", 40], ["depthTime", 28], ["cancelAdd", 32]]]], true, "LQ"],
  micro: ["Microstructure", "MARKET", [[[5, ["price", 22], ["microDev", 15], ["ofi", 15], ["queueImb", 16], ["signedVol", 16], ["tradeImb", 16]], [5, ["spreadLine", 16], ["depthLine", 17], ["volLine", 17], ["intensity", 17], ["cancelAdd", 16], ["retLine", 17]], [2, ["region", 100]]]], false, "MS"],

  execution: ["Execution Monitor", "EXECUTION", [[[8, ["quoteChart", 46], ["ordersBlotter", 54]], [4, ["execStats", 54], ["fillReasons", 18], ["waitHist", 28]]]], false, "EX"],
  queue: ["Queue Position", "EXECUTION", [[[8, ["queueHero", 34], ["queueChart", 36], ["queueLog", 30]], [4, ["queueFacts", 46], ["queueValue", 28], ["fillCalib", 26]]]], false, "QP"],
  fills: ["Fill Investigation", "EXECUTION", [[[12, ["chain", 19]]], [[5, ["around", 38], ["fillsBlotter", 43]], [4, ["queueChart", 38], ["why", 43]], [3, ["ladder", 81]]]], false, "FI"],
  latency: ["Latency Lab", "EXECUTION", [[[12, ["latControl", 14]]], [[12, ["pipeline", 13]]], [[6, ["latPnl", 37]], [6, ["latSharpe", 37]]], [[3, ["latFill", 31]], [3, ["latAdverse", 31]], [3, ["latCapture", 31]], [3, ["latInv", 31]]]], false, "LT"],
  adverse: ["Adverse Selection", "EXECUTION", [[[6, ["markCurve", 50]], [6, ["markSides", 50]]], [[3, ["markHist", 50]], [3, ["markPassive", 50]], [3, ["spreadSplit", 50]], [3, ["realOrders", 50]]]], false, "AS"],
  markout: ["Markout", "EXECUTION", [[[7, ["markCurve", 46], ["markViolin", 54]], [5, ["markScatter", 46], ["markEcdf", 27], ["markReasons", 27]]]], false, "MK"],

  quotes: ["Why This Quote", "STRATEGY", [[[8, ["quoteChart", 46]], [4, ["whyText", 46]]], [[5, ["why", 54]], [3, ["contrib", 54]], [4, ["adjust", 27], ["halfSpread", 27]]]], false, "WQ"],
  lab: ["Strategy Lab", "STRATEGY", [[[5, ["labRun", 40], ["stratTable", 26], ["spreadFacts", 34]], [7, ["labCurve", 34], ["labTrials", 26], ["stratCurves", 40]]]], true, "SL"],
  inventory: ["Inventory", "STRATEGY", [[[9, ["invChart", 40], ["price", 30], ["invPnl", 30]], [3, ["invFacts", 44], ["invHist", 28], ["invVol", 28]]]], true, "IV"],
  signals: ["Signals", "STRATEGY", [[[5, ["icHeat", 54]], [4, ["corr", 54]], [3, ["weights", 54]]], [[7, ["alphaLine", 46]], [5, ["contrib", 46]]]], false, "SG"],
  hawkes: ["Hawkes", "STRATEGY", [[[8, ["hkTrades", 34], ["hkFlow", 34], ["hkRaster", 32]], [4, ["hkMatrix", 62], ["hkTable", 38]]]], false, "HK"],
  regimes: ["Regimes", "STRATEGY", [[[9, ["rgLine", 17], ["price", 19], ["pnlCurve", 19], ["invChart", 17], ["rgPerf", 27]], [3, ["rgNow", 15], ["rgFilter", 31], ["rgSwitch", 17], ["region", 36]]]], true, "RG"],

  question: ["Does It Generalize?", "CROSS-MARKET", [[[12, ["xAnswer", 0]]], [[7, ["xBehaviors", 45], ["xDrivers", 30]], [5, ["xForest", 43], ["xAgree", 32]]]], true, "GQ"],
  matrix: ["Strategy Matrix", "CROSS-MARKET", [[[12, ["mxHeat", 20]]], [[4, ["xForest", 80]], [4, ["mxBars", 80]], [4, ["mxCount", 80]]]], true, "SM"],
  xlatency: ["Latency by Market", "CROSS-MARKET", [[[7, ["xlLines", 56]], [5, ["xlRank", 56]]], [[12, ["xlHeat", 44]]]], true, "XL"],
  xqueue: ["Queue Dynamics", "CROSS-MARKET", [[[6, ["xqFill", 52]], [6, ["xqMap", 52]]], [[6, ["xqDeplete", 48]], [6, ["xqWait", 48]]]], true, "XQ"],
  xadverse: ["Adverse Selection Map", "CROSS-MARKET", [[[7, ["xaHeat", 56]], [5, ["xaBand", 56]]], [[6, ["xaSpread", 44]], [6, ["xaHist", 44]]]], true, "XA"],
  xfees: ["Fee Sensitivity", "CROSS-MARKET", [[[7, ["xfLines", 54]], [5, ["xfBreak", 54]]], [[12, ["xfTable", 46]]]], true, "XF"],
  xrobust: ["Robustness by Market", "CROSS-MARKET", [[[12, ["xrHeat", 61]]], [[7, ["xrShare", 39]], [5, ["xrSpan", 39]]]], true, "XR"],
  xcapacity: ["Capacity Map", "CROSS-MARKET", [[[12, ["xcHeat", 61]]], [[6, ["xcLines", 39]], [6, ["xcDepth", 39]]]], true, "XC"],
  xmonte: ["Monte Carlo by Market", "CROSS-MARKET", [[[6, ["xmPnl", 50]], [6, ["xmSharpe", 50]]], [[6, ["xmDraw", 50]], [6, ["xmProb", 50]]]], true, "XM"],
  transfer: ["Settings Transfer", "CROSS-MARKET", [[[8, ["xtHeat", 60], ["xtSpread", 40]], [4, ["xtOwn", 68], ["xtNote", 32]]]], true, "ST"],
  rolls: ["Roll Forward", "CROSS-MARKET", [[[7, ["xwHeat", 60]], [5, ["xwPath", 60]]], [[6, ["xwScatter", 40]], [6, ["xwStab", 40]]]], true, "RF"],

  experiments: ["Experiments", "RESEARCH", [[[9, ["expTable", 50]], [3, ["expDetail", 50]]], [[5, ["cmpMatrix", 50]], [4, ["cmpCurves", 50]], [3, ["cmpDiff", 50]]]], true, "EP"],
  sweep: ["Parameter Sweep", "RESEARCH", [[[6, ["sweepHeat", 48]], [6, ["pareto", 48]]], [[4, ["gridHeat", 52]], [5, ["sweepRank", 52]], [3, ["sweepFacts", 52]]]], true, "PS"],
  walkforward: ["Walk Forward", "RESEARCH", [[[8, ["wfBars", 40], ["wfCurve", 32]], [4, ["wfFacts", 72]]], [[12, ["wfTable", 28]]]], true, "WF"],
  montecarlo: ["Monte Carlo", "RESEARCH", [[[8, ["mcFan", 52]], [4, ["mcFacts", 52]]], [[6, ["mcHist", 48]], [6, ["mcScatter", 48]]]], true, "MC"],
  robustness: ["Robustness", "RESEARCH", [[[12, ["robPick", 0]]], [[3, ["rob_latency", 28]], [3, ["rob_spread", 28]], [3, ["rob_quote_size", 28]], [3, ["rob_inventory_limit", 28]]], [[3, ["rob_impact", 28]], [3, ["rob_risk_aversion", 28]], [3, ["rob_queue", 28]], [3, ["robFees", 28]]], [[4, ["robBox", 40]], [4, ["robTornado", 40]], [4, ["gridHeat", 40]]]], true, "RB"],
  capacity: ["Capacity", "RESEARCH", [[[12, ["robPick", 0]]], [[8, ["capSharpe", 50]], [4, ["capPnl", 50]]], [[3, ["capReturn", 44]], [3, ["capFill", 44]], [3, ["capImpact", 44]], [3, ["capInv", 44]]]], true, "CP"],
  models: ["Queue Models", "RESEARCH", [[[5, ["modelTest", 50], ["modelDefs", 50]], [7, ["modelHeat", 44], ["modelAll", 56]]]], true, "QM"],
  verdict: ["Verdict", "RESEARCH", [[[5, ["verdict", 33], ["openings", 16], ["weak", 51]], [7, ["evidence", 38], ["modelAll", 62]]]], true, "VD"],

  pnl: ["P&L", "PERFORMANCE", [[[9, ["pnlCurve", 56], ["pnlBars", 44]], [3, ["perfFacts", 54], ["waterfall", 46]]]], true, "PL"],
  risk: ["Risk", "PERFORMANCE", [[[5, ["minuteHist", 50], ["invVol", 50]], [4, ["riskFacts", 50], ["invHist", 50]], [3, ["worst", 52], ["sharpeRoll", 48]]]], true, "RK"],
  attribution: ["Attribution", "PERFORMANCE", [[[5, ["waterfall", 52]], [7, ["drill", 52]]], [[4, ["breakdown", 48]], [4, ["attrStrategies", 48]], [4, ["attrMarkets", 48]]]], true, "AT"],
  drawdown: ["Drawdown", "PERFORMANCE", [[[9, ["ddCurve", 34], ["pnlCurve", 33], ["price", 33]], [3, ["ddTable", 36], ["region", 64]]]], true, "DD"],
  sharpe: ["Sharpe", "PERFORMANCE", [[[7, ["sharpeDist", 50], ["sharpeRoll", 50]], [5, ["sharpeMarkets", 68], ["sweepFacts", 32]]]], true, "SH"],
  quality: ["Execution Quality", "PERFORMANCE", [[[7, ["execCompare", 50], ["execScatter", 50]], [5, ["spreadSplit", 32], ["execStats", 68]]]], true, "EQ"],

  engine: ["Engine", "SYSTEM", [[[7, ["benchBars", 52], ["v1v2", 48]], [5, ["diag", 52], ["engineTest", 24], ["reproduce", 24]]]], true, "EN"],
  tests: ["Checks", "SYSTEM", [[[7, ["tests", 100]], [5, ["golden", 100]]]], true, "CK"],
  data: ["Data Quality", "SYSTEM", [[[7, ["audit", 100]], [5, ["perMinute", 34], ["gapHist", 33], ["typeMix", 33]]]], true, "DQ"],
  assumptions: ["Assumptions", "SYSTEM", [[[7, ["assume", 32], ["xfTable", 68]], [5, ["modelDefs", 26], ["weak", 74]]]], true, "AM"],
};
