#include "quantlob/order_book.hpp"
#include <cmath>

namespace ql {

double Rng::exponential(double rate) { return -std::log1p(-uniform()) / rate; }
double Rng::normal() {
  double u = 1.0 - uniform(), v = uniform();
  return std::sqrt(-2.0 * std::log(u)) * std::cos(6.283185307179586 * v);
}

uint32_t LimitOrderBook::get_level(int8_t side, px_t p) {
  auto& s = side_[si(side)];
  int64_t k = key(side, p);
  size_t i = lower(side, k);
  if (i < s.size() && s[i].key == k) return s[i].lvl;
  uint32_t l;
  if (!lv_free_.empty()) { l = lv_free_.back(); lv_free_.pop_back(); }
  else { l = static_cast<uint32_t>(lv_.size()); lv_.push_back({}); }
  lv_[l] = {p, 0, NIL, NIL, 0};
  s.insert(s.begin() + i, Ref{k, l});
  return l;
}

void LimitOrderBook::drop_level(int8_t side, uint32_t l) {
  auto& s = side_[si(side)];
  s.erase(s.begin() + lower(side, key(side, lv_[l].price)));
  lv_free_.push_back(l);
}

bool LimitOrderBook::add(oid_t id, int8_t side, px_t price, qty_t qty, bool by_id) {
  if (qty <= 0 || (side != BID && side != ASK) || ids_.find(id) != IdMap::NPOS) return false;
  uint32_t l = get_level(side, price), oi;
  if (!od_free_.empty()) { oi = od_free_.back(); od_free_.pop_back(); }
  else { oi = static_cast<uint32_t>(od_.size()); od_.push_back({}); }
  Level& L = lv_[l];
  uint32_t before = NIL;  // order we go in front of
  if (by_id) for (before = L.head; before != NIL && od_[before].id < id; before = od_[before].next) {}
  const uint32_t after = before == NIL ? L.tail : od_[before].prev;
  uint64_t seq;
  if (by_id && L.head != NIL) {
    // Squeeze in right behind the predecessor. A virtual order that joined after the
    // predecessor therefore counts this one as ahead of it: the pessimistic reading.
    // Without a predecessor the order arrived shortly before the one it now precedes, so a
    // virtual order that was already waiting at this price stays ahead of both.
    seq = after == NIL ? od_[before].seq - std::min(od_[before].seq, SEQ_STEP / 64) : od_[after].seq + 1;
    if (before != NIL && seq >= od_[before].seq) {  // gap used up: should not happen in practice
      od_free_.push_back(oi);
      return false;
    }
  } else {
    seq = take_seq();
  }
  od_[oi] = {id, price, qty, seq, after, before, l, side};
  if (after != NIL) od_[after].next = oi; else L.head = oi;
  if (before != NIL) od_[before].prev = oi; else L.tail = oi;
  L.qty += qty;
  ++L.count;
  ids_.insert(id, oi);
  return true;
}

void LimitOrderBook::unlink(uint32_t oi) {
  Order& o = od_[oi];
  Level& L = lv_[o.level];
  if (o.prev != NIL) od_[o.prev].next = o.next; else L.head = o.next;
  if (o.next != NIL) od_[o.next].prev = o.prev; else L.tail = o.prev;
  if (--L.count == 0) drop_level(o.side, o.level);
  ids_.erase(o.id);
  od_free_.push_back(oi);
}

ApplyResult LimitOrderBook::reduce(oid_t id, qty_t qty) {
  uint32_t oi = ids_.find(id);
  if (oi == IdMap::NPOS) return {};
  Order& o = od_[oi];
  Level& L = lv_[o.level];
  qty_t q = (qty <= 0 || qty > o.qty) ? o.qty : qty;
  ApplyResult r{true, L.head == oi, o.side, o.price, q, o.seq, L.qty};
  o.qty -= q;
  L.qty -= q;
  if (o.qty == 0) unlink(oi);
  return r;
}

bool LimitOrderBook::modify(oid_t id, px_t price, qty_t qty) {
  uint32_t oi = ids_.find(id);
  if (oi == IdMap::NPOS || qty < 0) return false;
  Order& o = od_[oi];
  if (qty > 0 && price == o.price && qty <= o.qty) {
    lv_[o.level].qty -= o.qty - qty;
    o.qty = qty;
    return true;
  }
  int8_t side = o.side;
  lv_[o.level].qty -= o.qty;
  unlink(oi);
  return qty == 0 || add(id, side, price, qty);
}

ApplyResult LimitOrderBook::apply(const Event& e) {
  switch (static_cast<EvType>(e.type)) {
    case EvType::Add: {
      qty_t before = level_qty(e.side, e.price);
      ApplyResult r{add(e.id, e.side, e.price, e.qty, e.flags & F_BY_ID), false, e.side, e.price, e.qty, seq_, before};
      if (r.ok && (e.flags & F_BY_ID)) r.seq = find(e.id)->seq;
      return r;
    }
    case EvType::Cancel: return reduce(e.id, e.qty);
    case EvType::Execute: return reduce(e.id, e.qty);
    case EvType::Modify: {
      const Order* o = find(e.id);
      if (!o) return {};
      ApplyResult r{true, false, o->side, o->price, o->qty, o->seq, level_qty(o->side, o->price)};
      modify(e.id, e.price, e.qty);
      return r;
    }
    case EvType::Trade: return {true, false, e.side, e.price, e.qty, 0, 0};
    case EvType::Clear: clear(); return {true, false, 0, 0, 0, 0, 0};
  }
  return {};
}

void LimitOrderBook::clear() {
  side_[0].clear(); side_[1].clear();
  lv_.clear(); lv_free_.clear(); od_.clear(); od_free_.clear();
  ids_.clear();
}

std::vector<LevelView> LimitOrderBook::depth(int8_t side, size_t n) const {
  std::vector<LevelView> out;
  LevelView v;
  for (size_t i = 0; i < n && level_at(side, i, v); ++i) out.push_back(v);
  return out;
}

std::vector<Order> LimitOrderBook::queue(int8_t side, px_t price) const {
  std::vector<Order> out;
  uint32_t l = find_level(side, price);
  if (l != NIL) for (uint32_t i = lv_[l].head; i != NIL; i = od_[i].next) out.push_back(od_[i]);
  return out;
}

qty_t LimitOrderBook::qty_ahead(oid_t id) const {
  uint32_t oi = ids_.find(id);
  if (oi == IdMap::NPOS) return -1;
  qty_t q = 0;
  for (uint32_t i = od_[oi].prev; i != NIL; i = od_[i].prev) q += od_[i].qty;
  return q;
}

std::string LimitOrderBook::validate() const {
  size_t n = 0;
  for (int s = 0; s < 2; ++s) {
    int64_t prev = INT64_MIN;
    for (const Ref& r : side_[s]) {
      const Level& L = lv_[r.lvl];
      if (r.key <= prev) return "levels not strictly sorted";
      prev = r.key;
      if (key(s == 0 ? BID : ASK, L.price) != r.key) return "level key mismatch";
      qty_t q = 0; uint32_t c = 0, last = NIL; uint64_t seq = 0;
      for (uint32_t i = L.head; i != NIL; i = od_[i].next) {
        const Order& o = od_[i];
        if (o.seq <= seq) return "FIFO order violated";
        if (o.qty <= 0) return "non-positive order size";
        if (o.price != L.price || si(o.side) != s) return "order on wrong level";
        if (o.prev != last) return "broken back link";
        if (ids_.find(o.id) != i) return "id map mismatch";
        seq = o.seq; last = i; q += o.qty; ++c;
      }
      if (last != L.tail) return "tail mismatch";
      if (q != L.qty) return "level size != sum of orders";
      if (c != L.count || c == 0) return "level count mismatch";
      n += c;
    }
  }
  return n == ids_.size() ? "" : "order count mismatch";
}

}  // namespace ql
