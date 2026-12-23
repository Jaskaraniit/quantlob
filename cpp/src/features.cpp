#include "quantlob/features.hpp"
#include <cmath>

namespace ql {

const std::array<const char*, F_COUNT> kFeatNames = {
    "imb1", "imb5", "micro_dev", "ofi_w0", "ofi_w1", "ofi_w2", "ofi_w3",
    "trade_imb_w0", "trade_imb_w1", "trade_imb_w2", "trade_imb_w3",
    "ret_fast", "ret_slow", "vol", "hawkes_buy", "hawkes_sell", "hawkes_cancel", "hawkes_add",
    "hawkes_imb", "spread", "volume_rate", "depth1", "depth5"};

FeatureEngine::FeatureEngine(const FeatureConfig& c, px_t tick) : c_(c), tick_(static_cast<double>(tick)) {
  for (int w : c.windows) { ofi_.emplace_back(std::max(w, 1)); timb_.emplace_back(std::max(w, 1)); }
}

void FeatureEngine::on_event(const Event& e, const ApplyResult& r) {
  switch (static_cast<EvType>(e.type)) {
    case EvType::Execute:
      if (r.ok) (r.side == ASK ? batch_buy_ : batch_sell_) += static_cast<double>(r.qty);
      break;
    case EvType::Trade: (e.side == ASK ? batch_buy_ : batch_sell_) += static_cast<double>(e.qty); break;
    case EvType::Cancel: if (!(e.flags & F_SYNTH)) ++batch_cxl_; break;
    case EvType::Add: if (!(e.flags & (F_SYNTH | F_SNAPSHOT))) ++batch_add_; break;
    default: break;
  }
}

void FeatureEngine::on_batch(ts_t ts, const LimitOrderBook& b) {
  const double dt = last_ ? std::max<double>(0, static_cast<double>(ts - last_) * 1e-9) : 0.0;
  const bool first = last_ == 0;
  last_ = ts;

  // --- order-flow intensities: R <- R*exp(-beta dt) + n, lambda = mu + alpha*R
  const double cnt[4] = {batch_buy_ > 0 ? 1.0 : 0.0, batch_sell_ > 0 ? 1.0 : 0.0,
                         static_cast<double>(batch_cxl_), static_cast<double>(batch_add_)};
  if (c_.use_hawkes) for (int i = 0; i < 4; ++i) {
    if (c_.hawkes[i].alpha == 0) { v_[F_HBUY + i] = c_.hawkes[i].mu; continue; }
    hawkes_r_[i] = hawkes_r_[i] * std::exp(-c_.hawkes[i].beta * dt) + cnt[i];
    v_[F_HBUY + i] = c_.hawkes[i].mu + c_.hawkes[i].alpha * hawkes_r_[i];
  }
  const double hs = v_[F_HBUY] + v_[F_HSELL];
  v_[F_HIMB] = hs > 0 ? (v_[F_HBUY] - v_[F_HSELL]) / hs : 0;

  // --- trades
  const double dr = std::exp(-dt / c_.tau_vol_s);
  rate_w_ = rate_w_ * dr + (1 - dr);
  exec_rate_[0] = exec_rate_[0] * dr + batch_sell_ / c_.tau_vol_s;
  exec_rate_[1] = exec_rate_[1] * dr + batch_buy_ / c_.tau_vol_s;
  v_[F_VRATE] = rate_w_ > 0 ? (exec_rate_[0] + exec_rate_[1]) / std::max(rate_w_, 1e-3) : 0;
  if (batch_buy_ + batch_sell_ > 0) {
    n_trades_ += 1; trade_vol_ += batch_buy_ + batch_sell_;
    for (int i = 0; i < 4; ++i) {
      timb_[i].push(batch_buy_ - batch_sell_, batch_buy_ + batch_sell_);
      v_[F_TIMB0 + i] = timb_[i].abs() > 0 ? timb_[i].sum() / timb_[i].abs() : 0;
    }
  }
  batch_buy_ = batch_sell_ = 0;
  batch_cxl_ = batch_add_ = 0;
  if (!b.two_sided() || b.spread() <= 0) return;

  // --- top of book
  const px_t pb = b.best(BID), pa = b.best(ASK);
  const qty_t qb = b.best_qty(BID), qa = b.best_qty(ASK);
  const double mid = b.mid() / tick_;
  const double dqb = static_cast<double>(qb), dqa = static_cast<double>(qa);
  v_[F_IMB1] = (dqb - dqa) / (dqb + dqa);
  v_[F_SPREAD] = static_cast<double>(pa - pb) / tick_;
  // microprice = (Qa*Pb + Qb*Pa)/(Qa+Qb); its deviation from mid is imbalance * spread/2
  v_[F_MICRO] = (dqa * static_cast<double>(pb) + dqb * static_cast<double>(pa)) / (dqa + dqb) / tick_ - mid;
  v_[F_DEPTH1] = dqb + dqa;

  const bool changed = pb != pb_ || pa != pa_ || qb != qb_ || qa != qa_;
  if (changed || first) {
    double sb = 0, sa = 0;
    LevelView lv;
    for (size_t i = 0; i < 5; ++i) {
      if (b.level_at(BID, i, lv)) sb += static_cast<double>(lv.qty);
      if (b.level_at(ASK, i, lv)) sa += static_cast<double>(lv.qty);
    }
    v_[F_IMB5] = sb + sa > 0 ? (sb - sa) / (sb + sa) : 0;
    v_[F_DEPTH5] = sb + sa;
  }
  if (first || mid_ == 0) {
    ema_fast_ = ema_slow_ = mid;
  } else {
    if (changed) {
      // Cont-Kukanov-Stoikov order flow imbalance, one observation per touch change
      double e = 0;
      if (pb >= pb_) e += dqb;
      if (pb <= pb_) e -= static_cast<double>(qb_);
      if (pa <= pa_) e -= dqa;
      if (pa >= pa_) e += static_cast<double>(qa_);
      for (int i = 0; i < 4; ++i) {
        ofi_[i].push(e, 0.5 * (dqb + dqa));
        v_[F_OFI0 + i] = ofi_[i].abs() > 0 ? ofi_[i].sum() / ofi_[i].abs() : 0;
      }
    }
    const double af = std::exp(-dt / c_.tau_fast_s), as = std::exp(-dt / c_.tau_slow_s);
    // the previous mid held during dt, the new one starts now
    ema_fast_ = ema_fast_ * af + mid_ * (1 - af);
    ema_slow_ = ema_slow_ * as + mid_ * (1 - as);
    const double dm = mid - mid_;
    var_w_ = var_w_ * dr + (1 - dr);
    var_ = var_ * dr + dm * dm / c_.tau_vol_s;
  }
  v_[F_RET_FAST] = mid - ema_fast_;
  v_[F_RET_SLOW] = mid - ema_slow_;
  v_[F_VOL] = var_w_ > 0 ? std::sqrt(var_ / std::max(var_w_, 1e-3)) : 0;
  mid_ = mid; pb_ = pb; pa_ = pa; qb_ = qb; qa_ = qa;
}

}  // namespace ql
