// The market side of a live session: one book and one set of features, fed with events as they arrive.
//
// Everything the analytics need comes out of feed(): what each event did to the book (for the browser, which keeps its own
// copy), the best prices after every batch, and one sample per second. The samples use the state strictly before the grid
// point, exactly like feature_series() on recorded data, so a live session and its replay can be compared number by number.
#pragma once
#include <unordered_map>
#include "features.hpp"

namespace ql {

struct LiveRows {
  // one row per event
  std::vector<uint8_t> kind;    // as in ExportedEvents: bits 0-2 type, 3 bid, 4 snapshot, 5 late, 6 applied
  std::vector<uint32_t> order;  // number of the order, counted over the session; ~0 when there is none
  std::vector<int64_t> price, qty;  // price: where it happened. qty: size really added, removed or traded (Modify: new size)
  // one row per batch
  std::vector<int64_t> ts, bid, ask, bid_qty, ask_qty, bid5, ask5;
  std::vector<double> ofi;      // order flow imbalance of this batch (Cont, Kukanov, Stoikov), in quantity units
  std::vector<uint8_t> state;   // 0 two-sided, 1 locked, 2 crossed, 3 one side is empty
  // one row per grid point
  std::vector<int64_t> at, px, sz;  // LEVELS bids, then LEVELS asks
  std::vector<double> x;            // features
};

class LiveMarket {
 public:
  static constexpr size_t LEVELS = 10;
  static constexpr uint32_t NONE = ~0U;

  LiveMarket(const FeatureConfig& fc, px_t tick, ts_t every_ns) : feat_(fc, tick), every_(every_ns) {}

  void feed(const Event* ev, size_t n, LiveRows& o) {
    for (size_t i = 0; i < n;) {
      const ts_t t = ev[i].ts;
      if (next_ == 0) next_ = (t / every_ + 1) * every_;
      while (next_ < t) sample(o);
      const px_t pb = book_.best(BID), pa = book_.best(ASK);
      const qty_t qb = book_.best_qty(BID), qa = book_.best_qty(ASK);
      const bool had = book_.two_sided();
      for (; i < n && ev[i].ts == t; ++i) event(ev[i], o);
      feat_.on_batch(t, book_);
      last_ = t;
      batch(t, had, pb, pa, qb, qa, o);
    }
  }
  // No event before `t` is missing: take the samples that are due.
  void idle(ts_t t, LiveRows& o) { if (next_) while (next_ < t) sample(o); }

  const LimitOrderBook& book() const { return book_; }
  const FeatureEngine& features() const { return feat_; }
  uint32_t orders_seen() const { return orders_; }
  ts_t now() const { return last_; }
  uint32_t number(oid_t id) const { const auto it = number_.find(id); return it == number_.end() ? NONE : it->second; }

 private:
  LimitOrderBook book_;
  FeatureEngine feat_;
  std::unordered_map<oid_t, uint32_t> number_;  // orders that rest now
  uint32_t orders_ = 0;
  ts_t every_, next_ = 0, last_ = 0;

  void event(const Event& e, LiveRows& o) {
    const EvType type = static_cast<EvType>(e.type);
    const bool has_order = type == EvType::Cancel || type == EvType::Modify || type == EvType::Execute;
    const ApplyResult r = book_.apply(e);
    feat_.on_event(e, r);
    uint32_t num = NONE;
    if (r.ok && type == EvType::Add) num = number_[e.id] = orders_++;
    else if (r.ok && has_order) {
      const auto it = number_.find(e.id);
      if (it != number_.end()) { num = it->second; if (!book_.find(e.id)) number_.erase(it); }
    } else if (type == EvType::Clear) number_.clear();
    const int8_t side = has_order && r.ok ? r.side : e.side;
    o.kind.push_back(static_cast<uint8_t>(e.type | (side == BID ? 8 : 0) | (e.flags & F_SNAPSHOT ? 16 : 0) | (e.flags & F_BY_ID ? 32 : 0) | (r.ok ? 64 : 0)));
    o.order.push_back(num);
    o.price.push_back(type == EvType::Add || type == EvType::Modify || type == EvType::Trade ? e.price : r.price);
    o.qty.push_back(type == EvType::Cancel || type == EvType::Execute ? r.qty : e.qty);
  }
  void batch(ts_t t, bool had, px_t pb, px_t pa, qty_t qb, qty_t qa, LiveRows& o) {
    const px_t b = book_.best(BID), a = book_.best(ASK);
    const qty_t vb = book_.best_qty(BID), va = book_.best_qty(ASK);
    const bool two = book_.two_sided();
    double e = 0;
    if (had && two) {
      if (b >= pb) e += static_cast<double>(vb);
      if (b <= pb) e -= static_cast<double>(qb);
      if (a <= pa) e -= static_cast<double>(va);
      if (a >= pa) e += static_cast<double>(qa);
    }
    qty_t five[2] = {0, 0};
    LevelView lv;
    for (int s = 0; s < 2; ++s) for (size_t i = 0; i < 5 && book_.level_at(s == 0 ? BID : ASK, i, lv); ++i) five[s] += lv.qty;
    o.ts.push_back(t); o.bid.push_back(b); o.ask.push_back(a); o.bid_qty.push_back(vb); o.ask_qty.push_back(va); o.bid5.push_back(five[0]); o.ask5.push_back(five[1]);
    o.ofi.push_back(e);
    o.state.push_back(!two ? 3 : b > a ? 2 : b == a ? 1 : 0);
  }
  void sample(LiveRows& o) {
    if (book_.two_sided()) {
      o.at.push_back(next_);
      LevelView v;
      for (int8_t s : {BID, ASK}) for (size_t l = 0; l < LEVELS; ++l) { const bool ok = book_.level_at(s, l, v); o.px.push_back(ok ? v.price : 0); o.sz.push_back(ok ? v.qty : 0); }
      o.x.insert(o.x.end(), feat_.values().begin(), feat_.values().end());
    }
    next_ += every_;
  }
};

}  // namespace ql
