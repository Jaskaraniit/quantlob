// Quoting strategies. All of them reduce to the same three visible numbers:
//   reservation price r, half-spreads (hb, ha), and sizes (qb, qa),
// so every quote can be explained from its record.
#pragma once
#include <array>
#include <functional>
#include "features.hpp"

namespace ql {

enum class StratKind : uint8_t { Fixed = 0, AvellanedaStoikov = 1, InventoryAware = 2, Signal = 3 };

struct StrategyConfig {
  int kind = 0;
  qty_t quote_qty = 100;
  // --- fixed spread
  double base_half_spread = 0.5;  // ticks
  // --- Avellaneda-Stoikov / Gueant-Lehalle; prices in ticks, inventory in units of quote_qty
  double gamma = 0.05;     // risk aversion
  double k = 1.0;          // decay of fill intensity per tick: lambda(d) = A exp(-k d)
  double A = 1.0;          // fill intensity at the mid, per second
  double horizon_s = 60;   // rolling risk horizon (tau) for Avellaneda-Stoikov
  double spread_mult = 1.0;
  double inv_penalty = 1.0;  // multiplies the inventory skew
  double vol_coef = 0.0;     // extra half-spread per unit sigma (ticks/sqrt(s))
  double flow_coef = 0.0;    // extra half-spread per unit |trade imbalance|
  // --- signals: alpha = sum(w_i * feature_i), in ticks
  std::array<double, F_COUNT> w{};
  double alpha_cap = 3.0;
  double size_coef = 0.0;        // quote size tilt per tick of alpha
  double inv_target_coef = 0.0;  // inventory target (in quote units) per tick of alpha
  double inv_target_max = 0.0;
  double inv_target = 0.0;       // static target, quote units
  // --- order management
  double hysteresis = 0.0;       // ticks a resting quote may be too aggressive before it is moved
  int64_t improve_ticks = 1000;  // how far inside the spread we may quote (0 = join the touch only)
  int64_t max_depth_ticks = 1000;
  int64_t min_requote_ns = 0;
};

struct MarketView {
  ts_t ts; ts_t ts_end;
  px_t bid, ask, tick;
  px_t bid_ticks, ask_ticks;  // bid and ask in ticks
  qty_t bid_qty, ask_qty;
  double mid;  // ticks
  const std::array<double, F_COUNT>* f;
  qty_t position;  // what the strategy KNOWS, i.e. after notification latency
};

struct Quote {
  double reservation = 0, half_bid = 0, half_ask = 0, alpha = 0;  // ticks
  double raw_bid = 0, raw_ask = 0;                                // ticks, before rounding
  px_t bid = 0, ask = 0;                                          // price units
  qty_t bid_qty = 0, ask_qty = 0;
};

class Strategy {
 public:
  virtual ~Strategy() = default;
  virtual Quote quote(const MarketView& m) = 0;
};

// Built-in family.
class QuotingStrategy final : public Strategy {
  StrategyConfig c_;
  // parts of the closed-form quotes that depend on parameters only
  double g_, k_, c1_, risk_scale_, risk_growth_;
  std::vector<std::pair<int, double>> w_;  // non-zero signal weights

 public:
  explicit QuotingStrategy(const StrategyConfig& c);
  Quote quote(const MarketView& m) override { Quote q; quote_into(m, q); return q; }
  void quote_into(const MarketView& m, Quote& q) const;  // same, without a virtual call or a copy
  std::vector<int> features_used() const;
};

// Rounds raw prices to ticks and clips them to the book. Shared by all strategies.
void finalize_quote(Quote& q, const MarketView& m, const StrategyConfig& c);

// Any callable can be a strategy (used for Python strategies).
class FunctionStrategy : public Strategy {
  std::function<Quote(const MarketView&)> f_;
  StrategyConfig c_;

 public:
  FunctionStrategy(std::function<Quote(const MarketView&)> f, StrategyConfig c) : f_(std::move(f)), c_(c) {}
  Quote quote(const MarketView& m) override { Quote q = f_(m); finalize_quote(q, m, c_); return q; }
};

// ---------------------------------------------------------------- risk engine
struct RiskConfig {
  qty_t max_pos = 1000;         // hard cap on position including live quotes
  qty_t emergency_pos = 0;      // |position| at which we flatten aggressively (0 = off)
  double max_loss = 0;          // currency; stop trading for the session (0 = off)
  int64_t flatten_grace_ns = 10'000'000'000;
  // --- limits of a paper account; 0 = off, as in all historical studies
  qty_t max_order = 0;      // largest single order
  double max_notional = 0;  // currency: |position|, own quotes included, valued at the mid
  int max_open = 0;         // orders resting or on their way
  int max_quotes_s = 0;     // new orders within any second
  int max_msgs_s = 0;       // messages of all kinds within any second. Cancels count but are never held back
  bool limits() const { return max_order > 0 || max_notional > 0; }
  bool rates() const { return max_open > 0 || max_quotes_s > 0 || max_msgs_s > 0; }
};

enum class RiskState : uint8_t { Normal = 0, Emergency = 1, Halted = 2, Closing = 3 };

class RiskEngine {
  RiskConfig c_;
  RiskState st_ = RiskState::Normal;

 public:
  explicit RiskEngine(const RiskConfig& c = {}) : c_(c) {}
  RiskState state() const { return st_; }
  void update(qty_t pos, double equity, bool closing) {
    if (closing) { st_ = RiskState::Closing; return; }
    if (st_ == RiskState::Halted) return;
    if (c_.max_loss > 0 && equity <= -c_.max_loss) { st_ = RiskState::Halted; return; }
    const qty_t a = pos < 0 ? -pos : pos;
    if (c_.emergency_pos > 0 && a >= c_.emergency_pos) st_ = RiskState::Emergency;
    else if (st_ == RiskState::Emergency && a <= c_.emergency_pos / 2) st_ = RiskState::Normal;
  }
  bool quoting() const { return st_ == RiskState::Normal; }
  // Largest size we may show on `side`, given what is already in flight there.
  qty_t room(int8_t side, qty_t pos, qty_t pending) const {
    return std::max<qty_t>(0, c_.max_pos - side * pos - pending);
  }
};

}  // namespace ql
