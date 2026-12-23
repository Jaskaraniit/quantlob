#include "quantlob/market_tape.hpp"
#include <algorithm>

namespace ql {

namespace {
// Collects distinct prices. Activity repeats a few prices, so a small direct-mapped cache drops almost all repeats.
class PriceSet {
  std::vector<px_t> v_, last_ = std::vector<px_t>(4096, 0);

 public:
  void add(px_t p, px_t tick) {
    px_t& c = last_[static_cast<size_t>(p / tick) & 4095];
    if (c != p) { c = p; v_.push_back(p); }
  }
  std::vector<px_t> sorted(bool ascending) {
    if (ascending) std::sort(v_.begin(), v_.end()); else std::sort(v_.begin(), v_.end(), std::greater<px_t>());
    v_.erase(std::unique(v_.begin(), v_.end()), v_.end());
    return std::move(v_);
  }
};

// price -> level number: a direct table when prices span a small range, binary search otherwise
class LevelIndex {
  const std::vector<px_t>& v_;
  bool bid_;
  px_t lo_ = 0, tick_;
  std::vector<uint32_t> table_;

 public:
  LevelIndex(const std::vector<px_t>& v, bool bid, px_t tick) : v_(v), bid_(bid), tick_(tick) {
    if (v.empty()) return;
    lo_ = std::min(v.front(), v.back());
    const px_t span = (std::max(v.front(), v.back()) - lo_) / tick;
    if (span < 1 << 20) {
      table_.assign(static_cast<size_t>(span) + 1, 0);
      for (size_t i = 0; i < v.size(); ++i) {
        if ((v[i] - lo_) % tick != 0) { table_.clear(); return; }  // off-grid prices would collide
        table_[static_cast<size_t>((v[i] - lo_) / tick)] = static_cast<uint32_t>(i);
      }
    }
  }
  uint32_t operator()(px_t p) const {
    if (!table_.empty()) return table_[static_cast<size_t>((p - lo_) / tick_)];
    const auto it = bid_ ? std::lower_bound(v_.begin(), v_.end(), p) : std::lower_bound(v_.begin(), v_.end(), p, std::greater<px_t>());
    return static_cast<uint32_t>(it - v_.begin());
  }
};
}  // namespace

MarketTape::MarketTape(const Event* ev, size_t n, px_t tick_, const FeatureConfig& fc, const std::vector<int>& extra) : tick(tick_) {
  LimitOrderBook book;
  std::vector<int> keep(std::begin(BASE), std::end(BASE));
  for (int f : extra) if (std::find(keep.begin(), keep.end(), f) == keep.end()) keep.push_back(f);
  FeatureConfig used = fc;
  used.use_hawkes = std::any_of(keep.begin(), keep.end(), [](int f) { return f >= F_HBUY && f <= F_HIMB; });
  FeatureEngine fe(used, tick_);
  size_t nb = 0;
  for (size_t i = 0; i < n; ++i) nb += i + 1 == n || ev[i + 1].ts != ev[i].ts;
  rec.reserve(n);
  for (int f : keep) feat[f].reserve(nb);
  for (auto* c : {&exec_rate[0], &exec_rate[1], &avg_trade}) c->reserve(nb);

  // pass 1: the book. Level numbers are only known at the end, so the prices are kept aside.
  std::vector<px_t> at;
  at.reserve(n);
  PriceSet seen[2];
  for (size_t i = 0; i < n; ++i) {
    const Event& e = ev[i];
    const EvType type = static_cast<EvType>(e.type);
    const ApplyResult a = book.apply(e);
    rec.push_back({e.ts, e.price, e.qty, a.qty, a.seq, 0, 0, e.type, e.side, e.flags, a.side, a.ok, 0});
    at.push_back(a.price);
    if (a.ok && type == EvType::Add) seen[si(a.side)].add(a.price, tick_);
    if (a.ok && type == EvType::Modify) {
      rec.back().aux = static_cast<uint32_t>(mods.size());
      mods.push_back({a.price, book.cur_seq(), 0});
      if (e.qty > 0) seen[si(a.side)].add(e.price, tick_);
    }
    fe.on_event(e, a);
    if (i + 1 == n || ev[i + 1].ts != e.ts) {
      fe.on_batch(e.ts, book);
      for (int f : keep) feat[f].push_back(fe[f]);
      exec_rate[0].push_back(fe.exec_rate(BID)); exec_rate[1].push_back(fe.exec_rate(ASK)); avg_trade.push_back(fe.avg_trade());
      ++batches;
    }
  }
  // pass 2: number the price levels of each side, best last
  for (int s = 0; s < 2; ++s) prices[s] = seen[s].sorted(s == 0);
  const LevelIndex index[2] = {{prices[0], true, tick_}, {prices[1], false, tick_}};
  for (size_t i = 0; i < n; ++i) {
    TapeRec& r = rec[i];
    const EvType type = static_cast<EvType>(r.type);
    if (!r.ok || type == EvType::Trade || type == EvType::Clear) continue;
    r.lvl = index[si(r.rside)](at[i]);
    if (type == EvType::Modify && r.qty > 0) mods[r.aux].new_lvl = index[si(r.rside)](r.price);
  }
}

size_t MarketTape::bytes() const {
  size_t b = rec.size() * sizeof(TapeRec) + mods.size() * sizeof(Mod) + 3 * batches * sizeof(double);
  for (const auto& p : prices) b += p.size() * sizeof(px_t);
  for (const auto& c : feat) b += c.size() * sizeof(double);
  return b;
}

ApplyResult TapeBook::apply(const TapeRec& r) {
  const EvType type = static_cast<EvType>(r.type);
  if (type == EvType::Clear) {
    for (Side& s : s_) { std::fill(s.qty.begin(), s.qty.end(), 0); std::fill(s.bits.begin(), s.bits.end(), 0); s.best = NONE; }
    return {true, false, 0, 0, 0, 0, 0};
  }
  if (!r.ok) return {false, false, r.rside, 0, 0, 0, 0};
  Side& s = s_[si(r.rside)];
  switch (type) {
    case EvType::Add:
      change(s, r.lvl, r.rqty);
      if (r.seq > seq_) seq_ = r.seq & ~(LimitOrderBook::SEQ_STEP - 1);
      return {true, false, r.rside, r.price, r.rqty, r.seq, 0};
    case EvType::Cancel:
    case EvType::Execute:
      change(s, r.lvl, -r.rqty);
      return {true, false, r.rside, t_->prices[si(r.rside)][r.lvl], r.rqty, r.seq, 0};
    case EvType::Modify: {
      const MarketTape::Mod& m = t_->mods[r.aux];
      if (r.qty > 0 && m.new_lvl == r.lvl) {
        if (r.qty != r.rqty) change(s, r.lvl, r.qty - r.rqty);
      } else {
        change(s, r.lvl, -r.rqty);
        if (r.qty > 0) change(s, m.new_lvl, r.qty);
      }
      seq_ = m.new_seq;
      return {true, false, r.rside, m.old_price, r.rqty, r.seq, 0};
    }
    default: return {true, false, r.side, r.price, r.qty, 0, 0};  // Trade
  }
}

}  // namespace ql
