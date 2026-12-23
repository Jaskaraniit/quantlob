// Online microstructure features. All are causal: they use events up to and
// including the current batch, never later ones.
#pragma once
#include <array>
#include <vector>
#include "order_book.hpp"

namespace ql {

enum Feat : int {
  F_IMB1, F_IMB5, F_MICRO,
  F_OFI0, F_OFI1, F_OFI2, F_OFI3,
  F_TIMB0, F_TIMB1, F_TIMB2, F_TIMB3,
  F_RET_FAST, F_RET_SLOW, F_VOL,
  F_HBUY, F_HSELL, F_HCXL, F_HADD, F_HIMB,
  F_SPREAD, F_VRATE, F_DEPTH1, F_DEPTH5, F_COUNT
};
extern const std::array<const char*, F_COUNT> kFeatNames;

struct HawkesParams { double mu = 0, alpha = 0, beta = 1; };

struct FeatureConfig {
  std::array<int, 4> windows{10, 50, 100, 500};  // in events (OFI) and trades (trade imbalance)
  double tau_fast_s = 1.0, tau_slow_s = 30.0, tau_vol_s = 120.0;
  std::array<HawkesParams, 4> hawkes{};  // buy MO, sell MO, cancels, limit adds
  bool use_hawkes = true;                 // false: nobody reads the intensities, so do not update them
};

// Rolling sum of (signed, absolute) values over the last n observations.
class RollSum {
  std::vector<double> a_, b_;
  size_t i_ = 0, n_ = 0;
  double sa_ = 0, sb_ = 0;

 public:
  explicit RollSum(size_t n = 1) : a_(n, 0.0), b_(n, 0.0) {}
  void push(double a, double b) {
    sa_ += a - a_[i_]; sb_ += b - b_[i_];
    a_[i_] = a; b_[i_] = b;
    if (++i_ == a_.size()) {  // re-sum once per lap so rounding error cannot build up
      i_ = 0; sa_ = sb_ = 0;
      for (size_t j = 0; j < a_.size(); ++j) { sa_ += a_[j]; sb_ += b_[j]; }
    }
    if (n_ < a_.size()) ++n_;
  }
  double sum() const { return sa_; }
  double abs() const { return sb_; }
  size_t count() const { return n_; }
};

class FeatureEngine {
 public:
  FeatureEngine(const FeatureConfig& c, px_t tick);
  // Called for every event BEFORE the batch ends, after the book was updated.
  void on_event(const Event& e, const ApplyResult& r);
  // Called once all events with the same timestamp have been applied.
  void on_batch(ts_t ts, const LimitOrderBook& b);

  const std::array<double, F_COUNT>& values() const { return v_; }
  double operator[](int i) const { return v_[i]; }
  double sigma() const { return v_[F_VOL]; }           // ticks per sqrt(second)
  double volume_rate() const { return v_[F_VRATE]; }   // traded units per second, both sides
  double exec_rate(int8_t side) const { return exec_rate_[si(side)]; }  // resting `side` volume hit per second
  double avg_trade() const { return n_trades_ > 0 ? trade_vol_ / n_trades_ : 1.0; }

 private:
  FeatureConfig c_;
  double tick_;
  std::array<double, F_COUNT> v_{};
  std::vector<RollSum> ofi_, timb_;
  ts_t last_ = 0;
  double mid_ = 0, ema_fast_ = 0, ema_slow_ = 0, var_ = 0, var_w_ = 0;
  px_t pb_ = 0, pa_ = 0; qty_t qb_ = 0, qa_ = 0;
  double batch_buy_ = 0, batch_sell_ = 0;  // aggressive volume in this batch
  int batch_cxl_ = 0, batch_add_ = 0;
  std::array<double, 4> hawkes_r_{};
  double exec_rate_[2] = {0, 0}, rate_w_ = 0;
  double trade_vol_ = 0; double n_trades_ = 0;
};

}  // namespace ql
