// Event-driven execution simulator: replay -> book -> features -> strategy ->
// risk -> latency -> queue -> fills. Deterministic for a given (events, config).
#pragma once
#include <deque>
#include <memory>
#include <unordered_map>
#include "costs.hpp"
#include "market_tape.hpp"
#include "overlay.hpp"
#include "strategy.hpp"

namespace ql {

// What the operator does, as part of a run: a replay with the same commands repeats the session exactly. A command takes
// effect after all market events stamped <= `at` and before every later one, and its orders travel like any other order.
enum class Op : uint8_t {
  Stop = 0,     // cancel every order and stop deciding; the position stays
  Resume = 1,
  Flatten = 2,  // stop, then close the position with market orders
  Limit = 3,    // post-only limit order of the operator
  Market = 4,   // market order of the operator
  Cancel = 5,   // cancel the operator's order number `order`
  Watch = 6,    // cancel every order and go on deciding without sending anything
};
struct Control { ts_t at = 0; int op = 0, side = 0; px_t price = 0; qty_t qty = 0; int64_t order = -1; };

struct SimConfig {
  px_t tick = 100;
  double price_scale = 1e4;  // price units per currency unit
  double qty_scale = 1;      // quantity units per share/coin
  ts_t t_start = 0, t_end = 0;  // quoting window; earlier events only warm up book and features
  uint64_t seed = 1;
  LatencyConfig latency; FeeConfig fees; ImpactConfig impact; QueueConfig queue;
  StrategyConfig strat; RiskConfig risk; FeatureConfig feat;
  int64_t equity_interval_ns = 1'000'000'000;
  int64_t consumed_ttl_ns = 1'000'000'000;  // displayed size we took stays gone this long
  int64_t tail_ns = 60'000'000'000;         // keep reading after the session so markouts can be measured
  double fill_horizon_s = 10;               // horizon of the predicted fill probability
  std::array<double, 5> fill_coef{};        // logistic model, see predict_fill(); all zero = Poisson estimate
  std::vector<Control> controls;            // commands of the operator, in time order
  std::vector<ts_t> marks;                  // moments (ascending) at which our resting orders and their queues are noted
  bool keep_features = false;               // store the features behind every order (live sessions explain quotes from them)
};

enum OrdStatus : uint8_t { S_LIVE = 0, S_FILLED = 1, S_CANCELLED = 2, S_REJECTED = 3, S_IOC_DONE = 4, S_INFLIGHT = 5 };

#pragma pack(push, 1)
struct OrderRec {
  int64_t ts_decision, ts_send, ts_arrive, ts_end, ts_first_fill;
  int64_t price, qty, filled;
  double ahead0, ahead_end, behind_end, executed_ahead, cancelled_ahead;
  double mid_decision, mid_arrive;  // ticks
  double reservation, half_spread, alpha, sigma, imb1, micro_dev, spread;
  double p_fill, eta_fill_s;
  int64_t pos_known;
  int8_t side; uint8_t aggressive, status, joined_touch;  // joined_touch: 0 behind, 1 at touch, 2 improved it
  uint32_t manual;  // 1: sent by the operator, not by the strategy
};
struct FillRec {
  int64_t ts, order;
  double price;  // ticks (maker: quote price; taker: level price)
  int64_t qty;
  double mid_pre, mid_post;  // ticks: before / after the triggering batch
  double fee;                // currency
  double impact;             // currency, modelled impact cost
  int64_t pos_after;
  double ahead0, spread, imb1, sigma, vrate, depth1, ret_slow;
  int64_t age_ns;
  int8_t side; uint8_t maker, reason, pad0; uint32_t pad1;
};
struct EquityRec {
  int64_t ts;
  double mid;
  int64_t pos;
  double cash, fees, impact;  // cash excludes fees and impact; net = cash + pos*mid - fees - impact
  double reservation, alpha, sigma;
  int64_t best_bid, best_ask, our_bid, our_ask;
};
#pragma pack(pop)

struct SimStats {
  uint64_t events = 0, batches = 0, decisions = 0, orders = 0, cancels = 0, rejects = 0, late_cancels = 0, reduces = 0,
           taker_orders = 0, unknown_ids = 0;
  uint8_t final_risk_state = 0;
  uint64_t held_back = 0;  // new orders not sent because of a rate or open-order limit
};

// `Rec`, `Book` and `Feat` describe the market source: Event/LimitOrderBook/FeatureEngine rebuilds it,
// TapeRec/TapeBook/TapeFeatures reads it from a compiled tape. Everything else is shared code.
template <class Rec, class Book, class Feat>
class SimulatorT {
 public:
  SimulatorT(const Rec* ev, size_t n, const SimConfig& c, Book book, Feat feat, std::shared_ptr<Strategy> strat = nullptr);

  bool step_event();  // process one event; false at the end
  void run() { while (step_event()) {} finish(); }
  void finish();
  // --- streaming: the same engine on events that are still arriving
  // Go on with the next chunk. It has to start with a later time stamp than everything before; the caller sees to it that a
  // batch (events with one time stamp) is never split. The chunk must stay valid until it is used up.
  void feed(const Rec* ev, size_t n) { ev_ = ev; n_ = n; i_ = 0; }
  // All market events stamped before `ts` have been delivered: messages and commands that are due by then take effect now
  // instead of just before the next event. Changes when something is computed, never what.
  void idle(ts_t ts) { if (ts > now_) { do_actions_before(ts); sample_equity(ts - 1); } }
  void control(const Control& c) {
    if (!controls_.empty() && c.at < controls_.back().at) throw std::invalid_argument("commands must be in time order");
    controls_.push_back(c);
    due_ = std::min(due_, c.at);
  }
  bool stopped() const { return stopped_; }
  bool watching() const { return watching_; }
  // Chance of a fill within the horizon and expected waiting time in seconds, from where the order stands now. Estimates.
  std::pair<double, double> outlook(const VOrder& v) const;
  int open_orders() const { return open_; }
  qty_t known_position() const { return kpos_; }
  double mid_ticks() const { return mid_; }
  struct MarkRow { double mark, rec, ahead; };
  std::vector<MarkRow> at_marks;       // our resting orders at the moments asked for in `SimConfig::marks`
  std::vector<double> order_features;  // F_COUNT numbers per order when `keep_features` is set

  // Mid (ticks) at fill time + h, NaN when the data ends before that.
  std::vector<double> mids_after_fills(const std::vector<int64_t>& horizons_ns) const;

  size_t position_in_stream() const { return i_; }
  ts_t now() const { return now_; }
  const Book& book() const { return book_; }
  const VBook& ours(int8_t side) const { return ours_[si(side)]; }
  const Feat& features() const { return feat_; }
  qty_t position() const { return pos_; }
  double cash() const { return cash_; }
  double fees() const { return fees_; }
  double impact() const { return impact_; }
  const Quote& last_quote() const { return last_quote_; }
  RiskState risk_state() const { return risk_.state(); }

  std::vector<OrderRec> orders;
  std::vector<FillRec> fills;
  std::vector<EquityRec> equity;
  std::vector<int64_t> shrinks;  // orders reduced in place, three numbers each: time, order, size taken off
  SimStats stats;

 private:
  enum class Msg : uint8_t { New, Cancel, Reduce, Ioc };
  struct Action { ts_t at; Msg kind; uint32_t rec; qty_t qty; };
  enum class NoteKind : uint8_t { Fill, Dead };  // Dead: rejected, cancelled or IOC finished
  struct Note { ts_t at; NoteKind kind; uint32_t rec; qty_t qty; };
  struct Known { qty_t rem = 0; bool cancelling = false, dead = false, manual = false; };

  const Rec* ev_; size_t n_, i_ = 0;
  SimConfig c_;
  Book book_;
  Feat feat_;
  QueueModel qm_;
  LatencyModel lat_;
  RiskEngine risk_;
  std::shared_ptr<Strategy> strat_;
  const QuotingStrategy* builtin_;  // set when `strat_` is one of the built-in strategies
  bool watch_loss_;
  px_t touch_[2] = {0, 0}, touch_ticks_[2] = {0, 0};  // best prices and the same in ticks
  Rng rng_lat_, rng_q_;
  VBook ours_[2];

  // truth at the exchange
  qty_t pos_ = 0;
  double cash_ = 0, fees_ = 0, impact_ = 0;
  // what the strategy knows
  qty_t kpos_ = 0;
  int64_t live_[2] = {-1, -1};
  px_t live_px_[2] = {0, 0};
  std::vector<Known> known_;
  qty_t pend_cxl_[2] = {0, 0};
  bool ioc_inflight_ = false;

  // operator and account limits: what every decision asks for stands next to what it needs anyway
  bool stopped_ = false, watching_ = false, flattening_ = false, limits_ = false, rates_ = false;
  qty_t manual_[2] = {0, 0};  // size of the operator's own resting or travelling orders
  static constexpr ts_t NEVER = INT64_MAX;
  ts_t due_ = NEVER, next_note_ = NEVER;  // earliest message or command that is under way, earliest notice: most batches have neither
  int open_ = 0;

  std::deque<Action> actions_;
  std::deque<Note> notes_;
  ts_t last_arrive_ = 0, last_note_ = 0, now_ = 0, last_requote_[2] = {INT64_MIN / 2, INT64_MIN / 2}, next_eq_ = 0;
  double mid_ = 0, mid_pre_ = 0;  // ticks
  px_t mid_sum_ = 0;               // best bid + best ask behind mid_
  bool in_batch_ = false, done_ = false, finished_ = false;
  size_t first_batch_fill_ = 0;
  Quote last_quote_;
  std::vector<std::pair<ts_t, double>> mid_path_;
  std::unordered_map<px_t, std::pair<qty_t, ts_t>> consumed_[2];
  size_t next_mark_ = 0;
  std::deque<Control> controls_;        // rarely touched, so last
  std::deque<ts_t> sent_new_, sent_all_;

  double tick_cur() const { return static_cast<double>(c_.tick) / c_.price_scale; }
  bool advance(ts_t ts);
  void begin_batch(ts_t ts);
  void end_batch(ts_t ts);
  void do_actions_before(ts_t ts);
  void exchange(const Action& a);
  void take(uint32_t rec, qty_t qty, ts_t ts);
  void record_fill(uint32_t rec, qty_t qty, double px, bool maker, FillReason why, double impact, ts_t ts, double ahead0);
  void close_order(uint32_t rec, OrdStatus st, const VOrder* v, ts_t ts);
  void note(ts_t ts, NoteKind k, uint32_t rec, qty_t qty);
  void read_notes(ts_t local);
  void decide(ts_t ts);
  void operate(const Control& c);
  void flatten(ts_t ts, ts_t local);
  void leave(uint32_t rec, Known& k);
  bool may_send(ts_t ts);
  // Largest order that position and size limits still allow on side `s`. The operator's own orders use up the same room.
  qty_t allowed(int s, qty_t qty) const {
    qty = std::min(qty, risk_.room(s == 0 ? BID : ASK, kpos_, pend_cxl_[s] + manual_[s]));
    return limits_ ? limited(s, qty) : qty;
  }
  qty_t limited(int s, qty_t qty) const;
  void send(ts_t ts, ts_t local, Msg k, uint32_t rec, qty_t qty);
  uint32_t new_order(ts_t ts, int8_t side, px_t px, qty_t qty, bool aggr, bool manual = false);
  void cancel_side(int s, ts_t ts, ts_t local);
  void manage_side(int s, px_t px, double raw, qty_t qty, ts_t ts, ts_t local);
  double to_beat(int8_t side, px_t price, double ahead) const;  // everything that trades before us, better levels included
  double predict_fill(int8_t side, double ahead, double qty) const;
  void sample_equity(ts_t upto) { if (upto >= next_eq_) sample_equity_now(upto); }
  void sample_equity_now(ts_t upto);
};

using Simulator = SimulatorT<Event, LimitOrderBook, FeatureEngine>;
using TapeSimulator = SimulatorT<TapeRec, TapeBook, TapeFeatures>;
Simulator make_simulator(const Event* ev, size_t n, const SimConfig& c, std::shared_ptr<Strategy> strat = nullptr);
TapeSimulator make_simulator(const MarketTape& tape, const SimConfig& c);

// Independent what-if orders. They never interact with one another, so thousands can
// share one replay. `place` is the share of the existing queue that is ahead of the
// order: 1 = joins the back like any new order, 0 = first in line. Values below 1 are
// hypothetical and measure what queue position is worth (FIFO model only).
struct ProbeOut {
  std::vector<int64_t> ts_first, ts_full, price;
  std::vector<double> filled, ahead0, exec_ahead, cancel_ahead, mid0, mid_fill;
  std::vector<uint8_t> reason;
  std::vector<double> imb1, spread, sigma, vrate, exec_rate, avg_trade;
};
ProbeOut run_probes(const Event* ev, size_t n, const std::vector<int64_t>& ts, const std::vector<int8_t>& side,
                    const std::vector<int64_t>& price /* <=0: join touch */, const std::vector<int64_t>& qty,
                    int64_t horizon_ns, px_t tick, const QueueConfig& qc, uint64_t seed, const std::vector<double>& place = {},
                    bool shared = false /* orders compete for the same volume, as one strategy's do */);

}  // namespace ql
