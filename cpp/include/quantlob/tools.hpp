// Offline tools: LOBSTER normalizer, synthetic order flow, replays, Hawkes likelihood.
#pragma once
#include <string>
#include "features.hpp"
#include "matching_engine.hpp"

namespace ql {

struct NormStats {
  uint64_t messages = 0, unknown_id = 0, unresolved = 0, halts = 0, forced = 0;
  uint64_t rows_touch_ok = 0, rows_checked = 0;      // before reconciliation, at every row
  uint64_t synth_adds = 0, synth_cancels = 0;        // corrections emitted
  uint64_t fixes_by_level[10] = {0};                 // book depth at which corrections were needed
  uint64_t exec_total = 0, exec_at_head = 0;         // price-time priority check on known orders
};
// Reads LOBSTER message + orderbook CSVs.
//
// The message file only covers the visible depth, so orders placed or cancelled while
// their level was out of range are missing. `reconcile` repairs this at every row:
//   * level sizes are taken from LOBSTER's own orderbook file;
//   * WHO is in each queue is inferred from the rest of the day: an order that appears
//     in a later message is alive, and order ids grow with arrival time, so its id gives
//     its queue place;
//   * whatever is left over becomes an anonymous order.
// Look-ahead is used only to restore the true state of the exchange queue. Level sizes,
// prices and trades, i.e. everything a strategy can see, never depend on later messages.
std::vector<Event> normalize_lobster(const std::string& msg_path, const std::string& ob_path, bool reconcile, NormStats& st);

// Book state at t0 as snapshot Adds (true queue order kept) + events in [t0, t1].
std::vector<Event> slice_events(const Event* ev, size_t n, ts_t t0, ts_t t1);

// The same slices without starting at the first event every time: the opening book is kept every `every` events. The events
// must outlive the index.
class EventIndex {
  struct Mark { size_t i; std::vector<Event> book; };  // `book`: every resting order after the first `i` events
  const Event* ev_;
  size_t n_;
  std::vector<Mark> marks_;

 public:
  EventIndex(const Event* ev, size_t n, size_t every);
  std::vector<Event> slice(ts_t t0, ts_t t1) const;
  size_t marks() const { return marks_.size(); }
  // Number of events stamped before `t`.
  size_t before(ts_t t) const;
};

// --- exogenous order flow (commands do not depend on who else is in the book)
#pragma pack(push, 1)
struct Command { ts_t ts; oid_t id; px_t price; qty_t qty; uint8_t kind; int8_t side; uint16_t pad0; uint32_t pad1; };
#pragma pack(pop)
enum CmdKind : uint8_t { C_LIMIT = 0, C_MARKET = 1, C_CANCEL = 2, C_MODIFY = 3 };

struct SynthParams {
  uint64_t seed = 1;
  size_t n = 100000;
  px_t tick = 100, start_price = 300000;
  double limit_rate = 12, cancel_rate = 0.6;  // per second; per live order per second
  double mo_mu = 2.0, mo_alpha = 0.0, mo_beta = 5.0;  // market orders per side, optionally self-exciting
  double informed = 0.0;   // probability that a market order trades towards the latent value
  double value_vol = 0.5;  // latent value volatility, ticks per sqrt(second)
  double depth_decay = 0.35;
  qty_t lot = 100; int max_lots = 5;
  double marketable = 0.05;  // share of limit orders priced to cross
  double modify_share = 0.05;
  ts_t start_ts = 1'000'000'000;
};
std::vector<Command> generate_flow(const SynthParams& p);

struct RealProbe { ts_t ts; int8_t side; px_t price; qty_t qty; };
struct ProbeFill { ts_t first = 0, full = 0; qty_t filled = 0; bool placed = false; };
// Runs commands through the matching engine. A probe is submitted as a REAL
// post-only order right after the last command stamped <= probe.ts.
std::vector<Event> run_commands(const std::vector<Command>& cmds, const RealProbe* probe, ProbeFill* out);

// --- per-order outcomes of real orders placed at the touch
struct Outcomes {
  std::vector<int64_t> ts, ts_end, ts_exec, price, qty, executed;
  std::vector<double> ahead;
  std::vector<int8_t> side;
};
Outcomes order_outcomes(const Event* ev, size_t n, ts_t t0, ts_t t1);

struct BookSeries { std::vector<int64_t> ts, px, qty; size_t depth; };  // row = depth bids then depth asks
BookSeries book_series(const Event* ev, size_t n, size_t depth, ts_t every_ns);

struct FeatureSeries { std::vector<int64_t> ts; std::vector<double> mid, x; };
FeatureSeries feature_series(const Event* ev, size_t n, const FeatureConfig& fc, px_t tick, ts_t t0, ts_t t1, ts_t every_ns);

// Exponential-kernel Hawkes log-likelihood on [0,T] and its gradient (mu, alpha, beta). O(n).
double hawkes_loglik(const double* t, size_t n, double T, double mu, double alpha, double beta, double* grad);
std::vector<double> hawkes_compensator(const double* t, size_t n, double mu, double alpha, double beta);
std::vector<double> hawkes_simulate(double mu, double alpha, double beta, double T, uint64_t seed);

// Row `target` of a multivariate Hawkes process with one decay per row:
//   lambda_i(t) = mu + sum_j alpha_j * sum_{t_k^j < t} exp(-beta * (t - t_k^j)).
// Rows are independent given the data, so each is fitted on its own. Events with equal time stamps do not
// excite one another. grad = (mu, beta, alpha_0 .. alpha_{D-1}).
double hawkes_row_loglik(const std::vector<const double*>& t, const std::vector<size_t>& n, size_t target, double T, double mu, double beta,
                         const double* alpha, double* grad);

// --- compact event stream for the terminal. Orders get dense numbers in order of appearance; a later event names its
// order by `age` = how many orders appeared after it (small numbers, compress well).
struct ExportedEvents {
  std::vector<uint8_t> kind;    // bits 0-2 type, 3 bid, 4 snapshot, 5 late (placed by id), 6 applied
  std::vector<uint32_t> age;    // Cancel, Modify, Execute: orders seen so far - 1 - number of this order
  std::vector<int64_t> price;   // Add, Modify, Trade; 0 otherwise
  std::vector<int64_t> qty;     // Add: size. Cancel, Execute: size really removed. Modify: new size. Trade: size.
  std::vector<uint32_t> late_event, late_place;  // late Adds: event number and number of orders in front
  uint32_t orders = 0;
};
ExportedEvents export_events(const Event* ev, size_t n);

// Resting size per time column and price row (time-weighted average) and the size added, cancelled and traded there.
// Layers: 0 bids, 1 asks, 2 added, 3 cancelled, 4 traded; index = layer * cols * rows + col * rows + row.
std::vector<double> depth_grid(const Event* ev, size_t n, ts_t t0, ts_t t1, size_t cols, px_t px0, px_t bin, size_t rows);

// Messages that cannot be right, counted while the book is rebuilt. `never` = the order was not seen before in this stream,
// `gone` = it had already left. An order may trade away from the best price only when the feed hides better ones.
struct AuditCounts {
  uint64_t cancel_never = 0, cancel_gone = 0, modify_never = 0, modify_gone = 0, execute_never = 0, execute_gone = 0;
  uint64_t cancel_oversize = 0, execute_oversize = 0, execute_behind_touch = 0, duplicate_add = 0, zero_id = 0, backwards = 0;
  uint64_t wrong_side = 0, wrong_price = 0;  // the message disagrees with the order it names
};
AuditCounts audit_events(const Event* ev, size_t n);

}  // namespace ql
