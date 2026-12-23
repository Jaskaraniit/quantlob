// Execution kernel: how one historical event affects our virtual orders.
//
// History is replayed unchanged and our orders are overlaid at exact positions
// (price, sequence number) in the historical queues. We are filled only when
// price-time priority says recorded aggressive volume would have reached us:
//
//   QUEUE    an order behind us at our price traded, so we were ahead of it
//   THROUGH  a worse-priced order traded, so the aggressor went through our price
//   CROSS    an incoming opposite limit order was priced at or through our quote
//   HIDDEN   hidden volume traded at our price while no displayed size was ahead
//
// In every case one rule comes first: we never claim a trade that real orders ahead of us at
// the same price did not get. Recorded markets contain executions that skip the queue; without
// this rule they turn into fake fills with large fake profits.
//
// MODEL ASSUMPTION: other participants do not react to our orders. For one
// order in an exogenous flow this overlay gives exactly the fills of a real
// matching engine up to and including the first fill (tests/test_equivalence.py).
#pragma once
#include "order_book.hpp"
#include "queue_model.hpp"

namespace ql {

enum FillReason : uint8_t { R_QUEUE = 0, R_THROUGH = 1, R_CROSS = 2, R_HIDDEN = 3, R_TAKER = 4 };

struct VOrder {
  int8_t side;
  px_t price;
  qty_t rem;
  QueuePos q;
  uint32_t rec;  // caller's record index
};

inline bool better(int8_t side, px_t a, px_t b) { return side == BID ? a > b : a < b; }

using VBook = std::vector<VOrder>;  // one side, most aggressive first

inline void vbook_insert(VBook& b, const VOrder& o) {
  auto it = b.begin();
  while (it != b.end() && !better(o.side, o.price, it->price)) ++it;
  b.insert(it, o);
}

// `shared`: our orders compete for the same aggressive volume (one strategy).
// Not shared: every order is an independent what-if probe.
// on_fill(VOrder&, qty, FillReason) is called after `rem` was reduced.
// Can this event change the queue position or fill of any of our orders? A cheap, exact test for "no":
// most events happen at prices where we have nothing. `e.price` is only trusted for Add and Trade.
template <class Rec>
inline bool concerns_us(const Rec& e, int8_t rside, px_t rprice, const VBook (&ours)[2]) {
  switch (static_cast<EvType>(e.type)) {
    case EvType::Add: {
      for (const VOrder& o : ours[si(e.side)]) if (o.price == e.price) return true;
      const VBook& t = ours[si(-e.side)];  // best order first
      return !t.empty() && !better(e.side, t.front().price, e.price);
    }
    case EvType::Cancel:
      for (const VOrder& o : ours[si(rside)]) if (o.price == rprice) return true;
      return false;
    default: return true;
  }
}

// `Rec`/`Book` is Event/LimitOrderBook or TapeRec/TapeBook.
template <class Rec, class Book, class OnFill>
ApplyResult overlay_apply(const Rec& e, Book& book, const QueueModel& qm, Rng& rng,
                          VBook (&ours)[2], bool shared, OnFill&& on_fill) {
  const bool naive = qm.kind() == QueueKind::Naive;
  bool filled = false;
  auto give = [&](VOrder& o, qty_t q, FillReason why) {
    q = std::min(q, o.rem);
    if (q <= 0) return qty_t{0};
    o.rem -= q;
    filled = true;
    on_fill(o, q, why);
    return q;
  };
  // Aggressive volume that reached `side` orders priced better than `px`.
  auto through = [&](int8_t side, px_t px, qty_t& avail, bool inclusive, FillReason why) {
    for (VOrder& o : ours[si(side)]) {
      if (!(better(side, o.price, px) || (inclusive && o.price == px))) break;
      if (o.q.ahead > 0 && !naive) continue;  // real orders ahead of us were passed over: so were we
      const qty_t f = give(o, naive ? o.rem : avail, why);
      if (shared && !naive) avail -= f;
    }
  };
  auto incoming = [&](int8_t side, px_t px, qty_t qty, uint16_t flags) {
    if (flags & (F_SYNTH | F_SNAPSHOT)) return;  // adapter bookkeeping is not an order arrival
    qty_t avail = qty;
    through(-side, px, avail, true, R_CROSS);
  };
  auto cancelled = [&](int8_t side, px_t px, qty_t qty, uint64_t seq) {
    VBook& v = ours[si(side)];
    if (v.empty()) return;
    const qty_t after = book.level_qty(side, px);
    for (VOrder& o : v) if (o.price == px) qm.on_cancel(o.q, qty, seq, after, rng);
  };
  auto added = [&](int8_t side, px_t px, qty_t qty, uint64_t seq) {
    for (VOrder& o : ours[si(side)]) if (o.price == px) qm.on_add(o.q, qty, seq);
  };

  ApplyResult r;
  switch (static_cast<EvType>(e.type)) {
    case EvType::Add:
      incoming(e.side, e.price, e.qty, e.flags);
      r = book.apply(e);
      if (r.ok) added(e.side, e.price, e.qty, r.seq);
      break;
    case EvType::Cancel:
      r = book.apply(e);
      if (r.ok) cancelled(r.side, r.price, r.qty, r.seq);
      break;
    case EvType::Modify: {
      const Order* o = book.find(e);
      if (!o) break;
      const Order old = *o;
      const bool keeps = e.price == old.price && e.qty <= old.qty;
      if (!keeps) incoming(old.side, e.price, e.qty, e.flags);
      r = book.apply(e);
      if (keeps) {
        cancelled(old.side, old.price, old.qty - e.qty, old.seq);
      } else {
        // level size already contains the re-queued order when the price is unchanged
        const qty_t now = book.level_qty(old.side, old.price) - (e.price == old.price ? e.qty : 0);
        for (VOrder& v : ours[si(old.side)]) if (v.price == old.price) qm.on_cancel(v.q, old.qty, old.seq, now, rng);
        if (e.qty > 0) added(old.side, e.price, e.qty, book.cur_seq());
      }
      break;
    }
    case EvType::Execute: {
      r = book.apply(e);
      const int8_t side = r.ok ? r.side : e.side;
      const px_t px = r.ok ? r.price : e.price;
      qty_t avail = r.ok ? r.qty : e.qty;
      VBook& v = ours[si(side)];
      if (v.empty()) break;
      const qty_t traded = avail;
      through(side, px, avail, false, R_THROUGH);
      if (r.ok) {
        const qty_t after = book.level_qty(side, px);
        for (VOrder& o : v) {
          if (o.price != px) continue;
          const qty_t due = qm.on_execute(o.q, traded, r.seq, after);
          const qty_t f = give(o, naive ? due : std::min(due, avail), R_QUEUE);
          if (shared && !naive) avail -= f;
        }
      }
      break;
    }
    case EvType::Trade: {
      r = book.apply(e);
      qty_t avail = e.qty;
      through(e.side, e.price, avail, false, R_THROUGH);
      for (VOrder& o : ours[si(e.side)]) {
        if (o.price != e.price || (o.q.ahead > 0 && !naive)) continue;  // displayed beats hidden
        const qty_t f = give(o, naive ? o.rem : avail, R_HIDDEN);
        if (shared && !naive) avail -= f;
      }
      break;
    }
    case EvType::Clear: r = book.apply(e); break;
  }
  if (filled)
    for (VBook& b : ours) b.erase(std::remove_if(b.begin(), b.end(), [](const VOrder& o) { return o.rem <= 0; }), b.end());
  return r;
}

}  // namespace ql
