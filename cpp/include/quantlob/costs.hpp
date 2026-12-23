// Latency, fee and market-impact models. Everything here is a MODEL ASSUMPTION
// with explicit parameters; nothing is hidden in the engine.
#pragma once
#include <algorithm>
#include <cmath>
#include "types.hpp"

namespace ql {

// market event --feed--> we see it --decision--> order leaves --network--> --exchange--> order live
struct LatencyConfig {
  int64_t feed_ns = 200'000, decision_ns = 50'000, network_ns = 200'000, exchange_ns = 50'000;
  double jitter = 0.0;  // sigma of a mean-preserving lognormal multiplier on every leg
};

class LatencyModel {
  LatencyConfig c_;
  ts_t draw(int64_t base, Rng& rng) const {
    if (c_.jitter <= 0 || base <= 0) return base;
    return static_cast<ts_t>(static_cast<double>(base) *
                             std::exp(c_.jitter * rng.normal() - 0.5 * c_.jitter * c_.jitter));
  }

 public:
  explicit LatencyModel(const LatencyConfig& c = {}) : c_(c) {}
  ts_t feed(Rng& r) const { return draw(c_.feed_ns, r); }
  ts_t decision(Rng& r) const { return draw(c_.decision_ns, r); }
  ts_t entry(Rng& r) const { return draw(c_.network_ns, r) + draw(c_.exchange_ns, r); }
};

// Positive numbers are costs, negative numbers are rebates.
struct FeeConfig {
  double maker_per_unit = 0, taker_per_unit = 0;  // currency per share/coin
  double maker_bps = 0, taker_bps = 0;            // on notional
  double sell_bps = 0, sell_per_unit = 0;         // regulatory fees, sells only
};

inline double fee(const FeeConfig& f, bool maker, int8_t side, double units, double price) {
  double x = maker ? f.maker_per_unit * units + f.maker_bps * 1e-4 * units * price
                   : f.taker_per_unit * units + f.taker_bps * 1e-4 * units * price;
  if (side == ASK) x += f.sell_per_unit * units + f.sell_bps * 1e-4 * units * price;
  return x;
}

// Aggressive orders: walking the visible book is mechanical and exact. On top of it
//   temporary = eta * sigma * sqrt(Q / V)      (square-root law)
//   permanent = perm_frac * temporary
// in ticks, where sigma is mid volatility and V traded volume over the same
// `horizon_s`. Permanent impact cannot move recorded history, so it is charged
// to the order that caused it.
//
// Passive orders: showing size changes the book imbalance other traders react
// to. Expected cost in ticks = signal_kappa * (change in L1 imbalance we cause).
struct ImpactConfig {
  double eta = 0.5, perm_frac = 0.3, horizon_s = 60.0;
  double signal_kappa = 0.0;
};
struct ImpactEst { double temporary = 0, permanent = 0; double total() const { return temporary + permanent; } };

inline ImpactEst aggressive_impact(const ImpactConfig& c, double qty, double sigma_ticks_sqrt_s, double vol_per_s) {
  if (qty <= 0 || c.eta <= 0 || vol_per_s <= 0) return {};
  const double t = c.eta * sigma_ticks_sqrt_s * std::sqrt(c.horizon_s) * std::sqrt(qty / (vol_per_s * c.horizon_s));
  return {t, t * c.perm_frac};
}
inline double signalling_impact(const ImpactConfig& c, double shown, double own_side, double other_side) {
  const double tot = own_side + other_side;
  if (c.signal_kappa == 0 || tot <= 0) return 0;
  const double before = (own_side - other_side) / tot;
  const double after = (own_side + shown - other_side) / (tot + shown);
  return c.signal_kappa * (after - before);
}

}  // namespace ql
