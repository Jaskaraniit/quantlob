// Compiled market tape: everything about recorded history that does not depend on us.
//
// History is replayed unchanged, so the order book and all features evolve identically in
// every run over the same window. A parameter sweep used to rebuild them hundreds of times.
// The tape rebuilds them once, stores what each event did to the book and the features after
// each batch, and is then shared read-only by any number of simulations and threads.
//
// TapeBook and TapeFeatures offer the part of the LimitOrderBook / FeatureEngine interface
// that the simulator uses. The simulator is a template over both, so there is one copy of the
// fill logic, and tests require bit-identical results on either path.
#pragma once
#include <memory>
#include "features.hpp"

namespace ql {

// One event and its effect on the book. Has the same field names as Event where the overlay reads them.
struct TapeRec {
  ts_t ts;
  px_t price;
  qty_t qty;       // as in the event
  qty_t rqty;      // size the event really added or removed (Modify: old size)
  uint64_t seq;    // time priority of the affected order
  uint32_t lvl;    // index of the affected price level on its side
  uint32_t aux;    // Modify: index into MarketTape::mods
  uint8_t type;
  int8_t side;
  uint16_t flags;
  int8_t rside;    // side of the affected order
  uint8_t ok;
  uint16_t pad;
};
static_assert(sizeof(TapeRec) == 56);

class MarketTape {
 public:
  struct Mod { px_t old_price; uint64_t new_seq; uint32_t new_lvl; };

  // `extra`: features to keep besides BASE. A strategy may only read features that were kept.
  MarketTape(const Event* ev, size_t n, px_t tick, const FeatureConfig& fc, const std::vector<int>& extra);
  static constexpr int BASE[] = {F_IMB1, F_MICRO, F_RET_SLOW, F_VOL, F_SPREAD, F_VRATE, F_DEPTH1};  // stored with orders and fills
  bool has(int f) const { return feat[f].size() == batches; }

  std::vector<TapeRec> rec;
  std::vector<Mod> mods;
  std::vector<px_t> prices[2];                    // distinct prices per side, worst first
  std::vector<double> feat[F_COUNT];              // one column per feature, one row per batch
  std::vector<double> exec_rate[2], avg_trade;
  size_t batches = 0;
  px_t tick = 0;
  size_t bytes() const;
};

class TapeBook {
  static constexpr uint32_t NONE = ~0U;
  const MarketTape* t_;
  uint64_t seq_ = 0;       // sequence counter of the recorded book
  Order scratch_{};
  struct Side { std::vector<qty_t> qty; std::vector<uint64_t> bits; uint32_t best = NONE; } s_[2];

  uint32_t next_below(const Side& s, uint32_t from) const {  // best non-empty level with index < from
    if (from == 0) return NONE;
    uint32_t w = (from - 1) >> 6;
    uint64_t m = s.bits[w] & (~0ULL >> (63 - ((from - 1) & 63)));
    while (!m) { if (w == 0) return NONE; m = s.bits[--w]; }
    return (w << 6) + 63 - static_cast<uint32_t>(__builtin_clzll(m));
  }
  void change(Side& s, uint32_t l, qty_t d) {
    const qty_t q = s.qty[l] += d;
    if (q > 0) {
      s.bits[l >> 6] |= 1ULL << (l & 63);
      if (s.best == NONE || l > s.best) s.best = l;
    } else {
      s.bits[l >> 6] &= ~(1ULL << (l & 63));
      if (l == s.best) s.best = next_below(s, l);
    }
  }
  uint32_t level_index(int8_t side, px_t p) const {
    const auto& v = t_->prices[si(side)];
    const auto it = side == BID ? std::lower_bound(v.begin(), v.end(), p) : std::lower_bound(v.begin(), v.end(), p, std::greater<px_t>());
    return it != v.end() && *it == p ? static_cast<uint32_t>(it - v.begin()) : NONE;
  }

 public:
  explicit TapeBook(const MarketTape* t = nullptr) : t_(t) {
    if (t) for (int s = 0; s < 2; ++s) { s_[s].qty.assign(t->prices[s].size(), 0); s_[s].bits.assign(t->prices[s].size() / 64 + 1, 0); }
  }
  ApplyResult apply(const TapeRec& r);
  // Where the event happened, known before it is applied.
  int8_t side_of(const TapeRec& r) const { return r.rside; }
  px_t price_of(const TapeRec& r) const { return r.ok ? t_->prices[si(r.rside)][r.lvl] : 0; }
  // Add or Cancel that does not concern us: only the level changes.
  void apply_quiet(const TapeRec& r) {
    if (!r.ok) return;
    if (static_cast<EvType>(r.type) == EvType::Add) {
      change(s_[si(r.rside)], r.lvl, r.rqty);
      if (r.seq > seq_) seq_ = r.seq & ~(LimitOrderBook::SEQ_STEP - 1);
    } else {
      change(s_[si(r.rside)], r.lvl, -r.rqty);
    }
  }
  // Order touched by a Modify, as it was before the event. Only valid for the next event to be applied.
  const Order* find(const TapeRec& r) {
    if (!r.ok) return nullptr;
    scratch_ = {0, t_->mods[r.aux].old_price, r.rqty, r.seq, 0, 0, 0, r.rside};
    return &scratch_;
  }
  uint64_t cur_seq() const { return seq_; }
  // A place behind the last recorded arrival (and anything squeezed in right behind it) and before the next one
  // (and anything squeezed in right before it), see LimitOrderBook::add.
  uint64_t take_seq() const { return seq_ + LimitOrderBook::SEQ_STEP / 8; }

  bool has(int8_t side) const { return s_[si(side)].best != NONE; }
  bool two_sided() const { return has(BID) && has(ASK); }
  px_t best(int8_t side) const { const Side& s = s_[si(side)]; return s.best == NONE ? 0 : t_->prices[si(side)][s.best]; }
  qty_t best_qty(int8_t side) const { const Side& s = s_[si(side)]; return s.best == NONE ? 0 : s.qty[s.best]; }
  double mid() const { return 0.5 * static_cast<double>(best(BID) + best(ASK)); }
  px_t spread() const { return best(ASK) - best(BID); }
  qty_t level_qty(int8_t side, px_t p) const { const uint32_t l = level_index(side, p); return l == NONE ? 0 : s_[si(side)].qty[l]; }
  bool level_at(int8_t side, size_t i, LevelView& out) const {
    const Side& s = s_[si(side)];
    uint32_t l = s.best;
    while (i-- && l != NONE) l = next_below(s, l);
    if (l == NONE) return false;
    out = {t_->prices[si(side)][l], s.qty[l], 0};  // the number of orders is not kept on the tape
    return true;
  }
};

class TapeFeatures {
  const MarketTape* t_;
  size_t b_ = 0;  // batches seen
  std::vector<int> hot_;
  std::array<double, F_COUNT> v_{};

 public:
  // `hot` lists the features the strategy reads on every decision.
  TapeFeatures(const MarketTape* t, std::vector<int> hot) : t_(t), hot_(std::move(hot)) {}
  void on_event(const TapeRec&, const ApplyResult&) {}
  void on_batch(ts_t, const TapeBook&) { for (int i : hot_) v_[i] = t_->feat[i][b_]; ++b_; }
  const std::array<double, F_COUNT>& values() const { return v_; }
  double operator[](int i) const { return b_ ? t_->feat[i][b_ - 1] : 0; }
  double sigma() const { return (*this)[F_VOL]; }
  double volume_rate() const { return (*this)[F_VRATE]; }
  double exec_rate(int8_t side) const { return b_ ? t_->exec_rate[si(side)][b_ - 1] : 0; }
  double avg_trade() const { return b_ ? t_->avg_trade[b_ - 1] : 1.0; }
};

}  // namespace ql
