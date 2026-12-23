#include "quantlob/matching_engine.hpp"

namespace ql {

MatchResult MatchingEngine::submit(ts_t ts, oid_t id, int8_t side, OrdType type, px_t price, qty_t qty) {
  MatchResult r;
  if (qty <= 0 || book.find(id)) return r;
  const int8_t opp = -side;
  auto crosses = [&](px_t p) { return type == OrdType::Market || (side == BID ? p <= price : p >= price); };
  if (type == OrdType::PostOnly && book.has(opp) && crosses(book.best(opp))) return r;
  if (type == OrdType::FOK) {
    qty_t avail = 0;
    LevelView v;
    for (size_t i = 0; avail < qty && book.level_at(opp, i, v) && crosses(v.price); ++i) avail += v.qty;
    if (avail < qty) return r;
  }
  r.accepted = true;
  qty_t rem = qty;
  while (rem > 0 && book.has(opp) && crosses(book.best(opp))) {
    const px_t p = book.best(opp);
    const Order head = *book.front(opp);
    const qty_t q = std::min(rem, head.qty);
    book.reduce(head.id, q);
    if (record) tape.push_back({ts, head.id, p, q, static_cast<uint8_t>(EvType::Execute), opp, 0, 0});
    rem -= q;
    r.filled += q;
    r.notional += static_cast<double>(p) * static_cast<double>(q);
  }
  if (rem > 0 && (type == OrdType::Limit || type == OrdType::PostOnly)) {
    book.add(id, side, price, rem);
    r.resting = rem;
    if (record) tape.push_back({ts, id, price, rem, static_cast<uint8_t>(EvType::Add), side, 0, 0});
  }
  return r;
}

bool MatchingEngine::cancel(ts_t ts, oid_t id) {
  const Order* o = book.find(id);
  if (!o) return false;
  if (record) tape.push_back({ts, id, o->price, o->qty, static_cast<uint8_t>(EvType::Cancel), o->side, 0, 0});
  book.reduce(id, 0);
  return true;
}

bool MatchingEngine::modify(ts_t ts, oid_t id, px_t price, qty_t qty) {
  const Order* o = book.find(id);
  if (!o || qty <= 0) return false;
  const int8_t side = o->side;
  const bool crosses = book.has(-side) && (side == BID ? price >= book.best(ASK) : price <= book.best(BID));
  if (crosses) {  // a modify that crosses is a cancel plus a new aggressive limit order
    cancel(ts, id);
    submit(ts, id, side, OrdType::Limit, price, qty);
    return true;
  }
  if (record) tape.push_back({ts, id, price, qty, static_cast<uint8_t>(EvType::Modify), side, 0, 0});
  return book.modify(id, price, qty);
}

}  // namespace ql
