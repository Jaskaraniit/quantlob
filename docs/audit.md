# Audit of the terminal

Every screen of version 4 was opened on real data, looked at, used, and measured: how much of each panel is empty, what is cut off, what shows the same thing twice, what a reader has to guess. This is what was found and what became of it. The second part says for every screen of version 5 what it is for.

## What was found, and what was done

| Finding in version 4 | What version 5 does |
|---|---|
| The first screen was a wall of tiles. It answered nothing about the market that was open | The Command Center starts with the open market: eight states with their reasons, price with our orders, book, order flow, strategy state, position, P&L, adverse selection, delay, and a list of what is wrong. The tiles stand below |
| 64 entries in the menu. Many answered a question that another screen answered too: once per market and once for all markets, once in replay and once live | One entry per question: 47, although 12 views are new. The other view of the same question is a variant, one click away. No view was removed. A test checks that no two of the 76 state the same question |
| Two screens for one order, Queue Position and Fill Investigation, and neither showed an order that was never filled | Order Inspector: any order by number, from its creation to its P&L, with its queue as second view |
| Nobody could see why a word like "high volatility" was chosen | Market State shows the value, the rule and the share of the past half hour behind every word. No rule looks ahead; a test replaces the future by noise and gets the same words |
| Events, orders and P&L were spread over six screens | Event Timeline: ten lanes on one axis, from the market event to the P&L. A click moves clock, order and all other screens |
| The strategy had no visible state | Nine states, derived from orders, queue and best prices, each change with its reason. A test compares them with the orders at 400 moments |
| The models were used, but their forecasts were only checked inside the study files | Model Validation, Fill Calibration and Markout Calibration hold each forecast against what happened, with intervals, on time the models had not seen. Live, the same check runs every minute |
| The Liquidity score was a solid green block: 21,600 points on 1,000 pixels | Over long windows noisy series are drawn as median and middle half of equal pieces of time |
| Up to 86% of a panel was empty (Drawdown table, Reproduce, Lab trials, Attribution by strategy, Walk-forward table) | Panels got the height of their content, or were put together. Nothing decorative was added to fill space |
| Execution statistics stood on two screens, the Sharpe search facts on two | Each number has one place |
| "Net P&L" in the header was the P&L at the clock, but did not say so | The Command Center says "P&L at the clock", the session result stands under P&L and Provenance |
| "Adverse selection" meant two things: with and without the half spread | One definition everywhere: the move of the mid within one second after the fill. With the spread it is called the value of a fill |
| ACTUAL, ASSUMED, SCENARIO, simulation, live and real were used side by side | Thirteen words with one meaning each, listed under Assumptions. Fees and delays are MODELED, places on price-level data are ESTIMATED |
| Session, delay, queue model and strategy were in three different corners | One line under the header on every screen |
| A halted paper strategy was noticed only while somebody looked at the page | The server looks once a second and raises an alert |
| Feed problems were a list of texts | One row per second of measured health, drawn as lanes; alerts with time, severity, cause, value, threshold and action |
| "Different: 3 of 540" did not say where | Replay fidelity names the first difference: moment, field, both values |
| A paper strategy used the parameters of a study, and one had to believe it | The deployment record holds both configurations and every difference with its reason. A strategy parameter that nobody validated stops the start |
| Recordings could only be deleted by hand in the file system | Put aside after typing the name, into `data/live/.trash`, and brought back with one click. Source data of the studies cannot be reached from there |

One helper of the old tests was made exact, no old test was changed: the recorded exchange in `tests/live_fixture.py` sometimes damaged a message of a market that the test had not subscribed to, so that a correct program failed about one time in four at that moment of the recording.

The comparison of live and replay counted a buy and a sell in the same millisecond as one trade, and called a correct replay different. It happened on a real session and has a test now.

Found while testing the new parts, and repaired: the search for the first difference took missing values for differences; the session panel could be overwritten by an answer that came late; the palette no longer knew the old names of screens; a panel that needed an experiment failed during a change of market.

## What the model check says

22 studied sessions. The models were fitted on the training session and judged on the validation session. The locked test session was not touched, no parameter was changed, and no conclusion of a study depends on this table.

| Forecast | Markets where it is unbiased | Too high | Too low | Better than always saying the average (median of the markets) |
|---|---|---|---|---|
| Fill within 10 s | 5 | 15 | 2 | +3.2% |
| Value of a fill after 1 s | 12 | 4 | 6 | +0.2% |
| Spread earned at the fill (half the spread) | 0 | 22 | 0 | -66% |
| Volatility of the next minute | 5 | 8 | 9 | +44% |
| Queue ahead that is gone after 10 s, seen from sizes only | 5 | 4 | 13 | +78% |
| Mid move after 1 s | 18 | 2 | 2 | +0.4% |
| Mid move after 10 s | 20 | 2 | 0 | 0.0% |
| Usual spread | 16 | 5 | 1 | |

- The fill model is well calibrated on stocks (median calibration error 1.9 percentage points) and poor on Ether (10.6 points). It hardly tells one order from another: Brier score 0.215 against 0.220 for the average alone.
- **A fill earns less than half the spread on every market.** The price has often moved before the fill. Whoever expects half the spread per fill expects too much. The simulator does not use this forecast; it books what really happened.
- The signals are unbiased and almost worthless: they explain half a percent of the next second at best. That is why the studies end where they do.
- Queue models that see only sizes agree with the real queue in 97.6% to 99.9% of the orders placed at the best price.

## What every screen is for

The same table is in the program (`nav.js`); the question stands next to the tabs, and the SRC button of every panel names its source.

| Screen | View | Question it answers | Primary metric | Primary picture | Second | What can be done | Source |
|---|---|---|---|---|---|---|---|
| COMMAND: Command Center |  (`center`) | What is going on in this market, and is anything wrong? | market state and strategy state | price with our orders and the book | health list, all markets | click a tile to change the market, a word to open its screen | events, orders, checks |
| COMMAND: Event Timeline |  (`timeline`) | What happened, in which order, and what did it lead to? | time between cause and effect | ten lanes from market event to P&L | event list, life of the order | click moves everything to that moment | events and orders |
| COMMAND: Watchlist | Studied (`watch`) | Which of the studied markets behaves how today? | any column, sortable | table with lines | price, spread, flow against others | sort, select | one-second series and events of the session |
| COMMAND: Watchlist | Live (`markets`) | Which live markets are healthy and active? | events per second | table with lines | none | open a market | live feed through the local server |
| MARKET: Market State | State (`state`) | What state is the market in, and why? | eight states with their rule | states through time | rules and values, unusual events | click a change to go there | one-second series and events of the session |
| MARKET: Market State | All series (`micro`) | How did every microstructure series move? | one line per series | twelve lines on one time axis | none | zoom, choose a region | one-second series and events of the session |
| MARKET: Market State | Regimes and P&L (`regimes`) | Does the strategy depend on the regime? | P&L per minute by regime | regimes above price and P&L | filter, transitions | filter all screens by regime | one-second series and events of the session |
| MARKET: Market View |  (`overview`) | What do price, book and trades look like right now? | price and spread | price and depth heatmap | ladder, tape, six lines | zoom, step, click a fill | events |
| MARKET: Order Book |  (`book`) | Who stands where in the book, and where do we stand? | size and queue at each price | ladder with queues | orders at a price, event log | select a price or an event | events |
| MARKET: Depth | Heatmap (`depth`) | Where does size rest, and how did it move? | size by price and time | heatmap | profile, depth now | layers, zoom | events |
| MARKET: Depth | Liquidity (`liquidity`) | How much can be traded, and who takes it away? | size in five levels per tick of spread | liquidity map | score, adds and cancels | zoom | one-second series and events of the session |
| MARKET: Trade Tape |  (`tape`) | Who traded, how much, and what did it move? | size and price move | tape | volume, trade sizes | filter, select | events |
| MARKET: Order Flow | Through time (`flow`) | Which side is pushing? | signed volume and OFI | flow through time | split by type | choose a region | one-second series and events of the session |
| MARKET: Order Flow | Rolling windows (`liveflow`) | Which side is pushing in the last seconds? | imbalance per rolling window | table of windows | delta, OFI, tape | choose the windows | live feed through the local server |
| EXECUTION: Execution Monitor | Now (`execution`) | What are our orders doing now? | fill rate | quotes against the market | orders, how fills happened | select an order | orders and fills of the chosen run |
| EXECUTION: Execution Monitor | Quality (`quality`) | Is execution good, and does the queue pay? | value of a fill by queue place | strategies side by side | spread decomposition | none | orders and fills of the chosen run |
| EXECUTION: Order Inspector | Life of an order (`fills`) | What happened to this order, from decision to P&L? | the ten stages of an order | chain and life of the order | queue path, book around the fill | previous, next, by number, click a stage | orders and fills of the chosen run |
| EXECUTION: Order Inspector | Queue (`queue`) | What moved our place in the queue? | size ahead | the queue, order by order | log, facts, worth of a place | select an event | orders and fills of the chosen run |
| EXECUTION: Markouts | By horizon (`markout`) | What is a fill worth after it happened? | value after 1 s, ticks | value by horizon | by side, spread of outcomes, queue | select a fill | orders and fills of the chosen run |
| EXECUTION: Markouts | Distributions (`adverse`) | How are the values of the fills distributed? | share of losing fills | histogram and cumulative | by reason, real orders | none | orders and fills of the chosen run |
| EXECUTION: Markouts | All markets (`xadverse`) | In which markets are fills picked off most? | value after 1 s against half spread | heat table | curves by market | sort | results/cross, 22 studied sessions |
| EXECUTION: Latency Lab | This market (`latency`) | What would another delay change? | P&L by delay | P&L and Sharpe against delay | fill rate, adverse selection | move the delay | stored study of this market |
| EXECUTION: Latency Lab | All markets (`xlatency`) | Which markets punish delay? | loss per millisecond | curves by market | rank, heat table | sort | results/cross, 22 studied sessions |
| STRATEGY: Strategy State |  (`states`) | What is the strategy doing, and why did it change? | state and reason | state machine | transitions, time per state, quotes | click a transition | orders and fills of the chosen run |
| STRATEGY: Why This Quote |  (`quotes`) | Why did the strategy quote exactly here? | sum of the terms | breakdown of the quote | signal parts, adjustments | select an order | orders and fills of the chosen run |
| STRATEGY: Why This Quote |  (`quote`) | Why does the paper strategy quote exactly here? | sum of the terms | breakdown of the live quote | features behind each term | select a term | live feed through the local server |
| STRATEGY: Signals | Signals (`signals`) | Do the signals predict anything? | correlation with the later mid move | by signal and horizon | overlap, weights | none | stored study of this market |
| STRATEGY: Signals | Event excitation (`hawkes`) | Do events cause more events? | branching ratio | observed against expected | who excites whom | none | stored study of this market |
| STRATEGY: Inventory |  (`inventory`) | What does the position cost or earn? | position against limit | position under the price | distribution, risk | none | orders and fills of the chosen run |
| STRATEGY: P&L | Curve (`pnl`) | Did it make money, and how steadily? | net P&L of the session | P&L curve | P&L per minute, facts | zoom | orders and fills of the chosen run |
| STRATEGY: P&L | Attribution (`attribution`) | Which part of trading made or lost it? | spread minus adverse selection minus costs | waterfall | behind each bar, other strategies | select a bar | orders and fills of the chosen run |
| STRATEGY: P&L | Drawdown (`drawdown`) | When did it lose most, and what was the market doing? | largest drawdown | drawdown above P&L and price | table, region | select a drawdown | orders and fills of the chosen run |
| STRATEGY: Risk | Risk (`risk`) | How bad can a minute be? | worst minutes | distribution of P&L per minute | position risk | select a minute | orders and fills of the chosen run |
| STRATEGY: Risk | Sharpe (`sharpe`) | How certain is the result? | interval of the Sharpe | bootstrap distribution | rolling, every market | none | orders and fills of the chosen run |
| STRATEGY: Strategy Lab | This market (`lab`) | What if this strategy ran with other settings? | net P&L on development data | curves of four strategies | new runs on the server | run a trial | stored study of this market |
| STRATEGY: Strategy Lab | All markets (`matrix`) | Which strategy works where? | net bps by strategy and market | matrix | intervals | sort, open | results/cross, 22 studied sessions |
| RESEARCH: Conclusion | All markets (`question`) | Do the results hold on other markets and days? | share of markets that agree | answer with evidence | behaviors, drivers | none | results/cross, 22 studied sessions |
| RESEARCH: Conclusion | This market (`verdict`) | Can this result be believed? | grade with reasons | verdict | evidence, weaknesses | none | stored study of this market |
| RESEARCH: Model Validation | All models (`validation`) | Were the models right? | bias with its interval | predicted against observed | every market | select a model | results/validation.json, live: last ten minutes |
| RESEARCH: Model Validation | Fill probability (`fillcal`) | When the model says 30%, are 30% filled? | calibration error, Brier score | calibration curve | deciles, by side, regime, queue model, market | choose the split | results/validation.json, live: last ten minutes |
| RESEARCH: Model Validation | Markout (`markcal`) | Are fills worth what was expected? | expected minus observed | both curves by horizon | every market | side, regime, kind of order | results/validation.json, live: last ten minutes |
| RESEARCH: Compare Markets | Metrics (`compare`) | How do the markets differ, and what goes together? | any metric | markets by metrics | ranking, correlation, spread | sort, select a metric | results/cross, 22 studied sessions |
| RESEARCH: Compare Markets | Map (`map`) | Which markets are alike? | two metrics of choice | map | fingerprint of the selected | choose axes | results/cross, 22 studied sessions |
| RESEARCH: Fingerprints |  (`prints`) | What is typical for this market? | rank of every property | fingerprint against others | through the day, from day to day | compare two markets | results/cross, 22 studied sessions |
| RESEARCH: Robustness | This market (`robustness`) | Which assumption decides the result? | P&L change per assumption | small multiples | ranking of assumptions | choose the strategy | stored study of this market |
| RESEARCH: Robustness | All markets (`xrobust`) | In which markets does the result survive? | share of cases | heat table | none | sort | results/cross, 22 studied sessions |
| RESEARCH: Monte Carlo | This market (`montecarlo`) | How much of the result is luck? | probability of a loss | fan of paths | distribution | none | stored study of this market |
| RESEARCH: Monte Carlo | All markets (`xmonte`) | How much luck is in every market? | probability of a loss | intervals by market | none | none | results/cross, 22 studied sessions |
| RESEARCH: Capacity | This market (`capacity`) | How large can it get? | Sharpe against size | curve | fill rate, impact | none | stored study of this market |
| RESEARCH: Capacity | All markets (`xcapacity`) | How large can it get in each market? | size at which it breaks | heat table | none | sort | results/cross, 22 studied sessions |
| RESEARCH: Walk Forward | This market (`walkforward`) | Does it hold on unseen windows? | P&L of unseen windows | bars by window | stability | none | stored study of this market |
| RESEARCH: Walk Forward | Day by day (`rolls`) | Does it hold on the next days? | net P&L by day | heat table | path, stability | none | results/cross, 22 studied sessions |
| RESEARCH: Walk Forward | Settings transfer (`transfer`) | Do settings of one market work in another? | net bps, own against foreign settings | matrix | none | none | results/cross, 22 studied sessions |
| RESEARCH: Queue Models | This market (`models`) | How much does the queue model change the result? | P&L by queue model | naive against real queue | every market | none | stored study of this market |
| RESEARCH: Queue Models | All markets (`xqueue`) | How do queues move in each market? | fills, depletion, waiting time | curves by market | none | none | results/cross, 22 studied sessions |
| RESEARCH: Fees |  (`xfees`) | At which fee would it break even? | break-even fee | P&L against fee | none | none | results/cross, 22 studied sessions |
| RESEARCH: Experiments | Registry (`experiments`) | Which runs exist, and how do they compare? | any result | registry | comparison of two to four | select, compare, open | experiments/, one folder per run |
| RESEARCH: Experiments | Parameter sweep (`sweep`) | How were the parameters chosen? | training score | heatmap of the search | Pareto frontier | none | stored study of this market |
| RESEARCH: Report |  (`report`) | What would I hand to somebody else? | none | report | none | PDF, HTML, Markdown | everything above |
| LIVE: Live Desk |  (`live`) | What is the market doing this second? | price, book, flow | price and heatmap | ladder, tape, paper orders | hold, zoom | live feed through the local server |
| LIVE: Feed Health |  (`feed`) | Can this feed be trusted? | gaps, age, audit | health through time | counters, clock, log | click a moment | live feed through the local server |
| LIVE: Measured Latency |  (`delays`) | Where does the time go? | receipt to done | chain of measured steps | history, benchmark | none | live feed through the local server |
| PAPER: Paper Desk |  (`paper`) | What is set, what runs, what does it earn? | net paper P&L | price with paper orders | configured, observed, modeled | start, stop, resume, order by hand | live feed through the local server |
| PAPER: Accounts |  (`accounts`) | What is every paper account worth? | equity | table of accounts | P&L curves, parts | select an account | live feed through the local server |
| PAPER: Risk Monitor |  (`riskmon`) | How close is any account to a limit? | share of each limit | limits with marks | rates, inventory, alerts | none | live feed through the local server |
| PAPER: Deployment |  (`deploy`) | Does the paper account run what was validated, and does it behave alike? | expected against observed | chain of configurations | differences with reasons | none | study and paper account |
| DATA: Data Center | Sessions installed (`datacenter`) | Which data are installed, and are they sound? | checks per session | table of sessions | checks, minutes | select a session | data catalog |
| DATA: Data Center | Quality of this session (`data`) | What is in this session's data? | result of the audit | audit | gaps, types | none | data catalog |
| DATA: Sessions |  (`recordings`) | What was recorded, and does the replay equal it? | first difference | sessions | fidelity metric by metric | replay, compare, export, put aside | data/live |
| DATA: Provenance |  (`provenance`) | Where exactly did this number come from? | hashes | chain from source to result | every result, recomputed | none | records and hashes |
| SYSTEM: Observatory |  (`observatory`) | Is every part of the system working? | state of each part | feeds, engine, strategies, risk, quality | health, alerts | none | measured in the server |
| SYSTEM: Engine |  (`engine`) | How fast is the engine, and is it still the same one? | events per second | benchmark | before and after, self-test | run a test | results/benchmark.json |
| SYSTEM: Checks | Tests (`tests`) | Is everything verified? | failed checks | list of suites | golden record | none | results/tests.json |
| SYSTEM: Checks | No real orders (`safety`) | Can this program send a real order? | findings | search result | addresses, words | none | results/safety.json |
| SYSTEM: Assumptions |  (`assumptions`) | What is assumed rather than known? | none | list | weaknesses, words | none | study |
| SYSTEM: Architecture |  (`architecture`) | How is it built? | none | diagram | none | select a part | source code |
