#include "quantlob/strategy.hpp"
#include <algorithm>
#include <cmath>

namespace ql {

QuotingStrategy::QuotingStrategy(const StrategyConfig& c) : c_(c), g_(std::max(c.gamma, 1e-9)), k_(std::max(c.k, 1e-9)) {
  const double l = std::log1p(g_ / k_);
  c1_ = l / g_;
  risk_scale_ = 2 * k_ * std::max(c.A, 1e-9);
  risk_growth_ = std::exp((1 + k_ / g_) * l);
  if (c.kind == static_cast<int>(StratKind::Signal))
    for (int i = 0; i < F_COUNT; ++i) if (c.w[i] != 0) w_.push_back({i, c.w[i]});
}

std::vector<int> QuotingStrategy::features_used() const {
  std::vector<int> out{F_VOL};
  if (c_.flow_coef != 0) out.push_back(F_TIMB1);
  for (const auto& w : w_) out.push_back(w.first);
  return out;
}

void QuotingStrategy::quote_into(const MarketView& m, Quote& q) const {
  const auto& f = *m.f;
  q.alpha = 0;
  q.bid_qty = q.ask_qty = c_.quote_qty;
  const double sigma = std::max(f[F_VOL], 1e-4), s2 = sigma * sigma;
  double inv = static_cast<double>(m.position) / static_cast<double>(c_.quote_qty) - c_.inv_target;
  const double g = g_;
  double center = m.mid, skew = 0, half = c_.base_half_spread;

  switch (static_cast<StratKind>(c_.kind)) {
    case StratKind::Fixed: break;
    case StratKind::AvellanedaStoikov: {
      // r = s - q*gamma*sigma^2*(T-t);  bid-ask = gamma*sigma^2*(T-t) + (2/gamma)*ln(1+gamma/k)
      const double tau = std::clamp(static_cast<double>(m.ts_end - m.ts) * 1e-9, 0.0, c_.horizon_s);
      skew = g * s2 * tau;
      half = 0.5 * g * s2 * tau + c1_;
      half *= c_.spread_mult;
      skew *= c_.inv_penalty;
      break;
    }
    case StratKind::Signal: {
      double a = 0;
      for (const auto& [i, w] : w_) a += w * f[i];
      q.alpha = std::clamp(a, -c_.alpha_cap, c_.alpha_cap);
      center += q.alpha;
      inv -= std::clamp(q.alpha * c_.inv_target_coef, -c_.inv_target_max, c_.inv_target_max);
      if (c_.size_coef != 0) {
        const double tilt = std::clamp(q.alpha * c_.size_coef, -0.75, 0.75);
        q.bid_qty = std::max<qty_t>(1, std::llround(static_cast<double>(c_.quote_qty) * (1 + tilt)));
        q.ask_qty = std::max<qty_t>(1, std::llround(static_cast<double>(c_.quote_qty) * (1 - tilt)));
      }
      [[fallthrough]];
    }
    case StratKind::InventoryAware: {
      // Gueant-Lehalle-Fernandez-Tapia asymptotic quotes:
      //   half = ln(1+g/k)/g + c2/2,  skew = c2,
      //   c2 = sqrt(sigma^2*g/(2kA) * (1+g/k)^(1+k/g))
      const double c2 = std::sqrt(s2 * g / risk_scale_ * risk_growth_);
      half = (c1_ + 0.5 * c2) * c_.spread_mult + c_.vol_coef * sigma + c_.flow_coef * std::fabs(f[F_TIMB1]);
      skew = c2 * c_.inv_penalty;
      break;
    }
  }
  q.reservation = center - skew * inv;
  q.half_bid = q.half_ask = half;
  finalize_quote(q, m, c_);
}

void finalize_quote(Quote& q, const MarketView& m, const StrategyConfig& c) {
  constexpr double EPS = 1e-9;
  q.raw_bid = q.reservation - q.half_bid;
  q.raw_ask = q.reservation + q.half_ask;
  const px_t bb = m.bid_ticks, ba = m.ask_ticks;
  px_t b = static_cast<px_t>(std::floor(q.raw_bid + EPS)), a = static_cast<px_t>(std::ceil(q.raw_ask - EPS));
  b = std::min({b, ba - 1, bb + c.improve_ticks});
  a = std::max({a, bb + 1, ba - c.improve_ticks});
  if (a <= b) {  // only possible when both quotes sit inside a wide spread
    if (q.reservation >= m.mid) a = b + 1; else b = a - 1;
  }
  if (bb - b > c.max_depth_ticks || b <= 0) q.bid_qty = 0;
  if (a - ba > c.max_depth_ticks) q.ask_qty = 0;
  q.bid = b * m.tick;
  q.ask = a * m.tick;
}

}  // namespace ql
