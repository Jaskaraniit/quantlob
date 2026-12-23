// Order-level limit order book: price -> FIFO queue of individual orders.
#pragma once
#include <algorithm>
#include <functional>
#include "id_map.hpp"
#include "types.hpp"

namespace ql {

struct Order {
  oid_t id; px_t price; qty_t qty;
  uint64_t seq;  // global arrival sequence: time priority within a price level
  uint32_t prev, next, level;
  int8_t side;
};

struct Level { px_t price; qty_t qty; uint32_t head, tail, count; };

struct ApplyResult {
  bool ok = false;         // event was applied
  bool at_head = false;    // Execute only: the order was first in its queue
  int8_t side = 0;
  px_t price = 0;
  qty_t qty = 0;           // size actually added/removed
  uint64_t seq = 0;        // time priority of the affected order
  qty_t level_before = 0;  // level size before the event
};

struct LevelView { px_t price; qty_t qty; uint32_t count; };

class LimitOrderBook {
 public:
  static constexpr uint32_t NIL = ~0U;
  static constexpr uint64_t SEQ_STEP = 1 << 20;  // gaps leave room for late insertions

  ApplyResult apply(const Event& e);

  // by_id: join in front of the first order with a larger id instead of at the back.
  bool add(oid_t id, int8_t side, px_t price, qty_t qty, bool by_id = false);
  ApplyResult reduce(oid_t id, qty_t qty);  // cancel/execute part; removes the order at zero
  // Price-time rule: a pure size decrease keeps priority, anything else goes to the back.
  bool modify(oid_t id, px_t price, qty_t qty);
  void clear();

  bool has(int8_t side) const { return !side_[si(side)].empty(); }
  bool two_sided() const { return has(BID) && has(ASK); }
  px_t best(int8_t side) const { return side_[si(side)].empty() ? 0 : lv_[side_[si(side)].back().lvl].price; }
  qty_t best_qty(int8_t side) const { return side_[si(side)].empty() ? 0 : lv_[side_[si(side)].back().lvl].qty; }
  double mid() const { return 0.5 * static_cast<double>(best(BID) + best(ASK)); }
  px_t spread() const { return best(ASK) - best(BID); }

  const Order* front(int8_t side) const {  // first order in the best queue
    const auto& s = side_[si(side)];
    return s.empty() ? nullptr : &od_[lv_[s.back().lvl].head];
  }

  qty_t level_qty(int8_t side, px_t price) const {
    uint32_t l = find_level(side, price);
    return l == NIL ? 0 : lv_[l].qty;
  }
  // i-th best level (0 = touch); false when there are fewer levels.
  bool level_at(int8_t side, size_t i, LevelView& out) const {
    const auto& s = side_[si(side)];
    if (i >= s.size()) return false;
    const Level& l = lv_[s[s.size() - 1 - i].lvl];
    out = {l.price, l.qty, l.count};
    return true;
  }
  std::vector<LevelView> depth(int8_t side, size_t n) const;
  std::vector<Order> queue(int8_t side, px_t price) const;  // front to back
  qty_t qty_ahead(oid_t id) const;                          // O(queue length)

  const Order* find(oid_t id) const {
    uint32_t i = ids_.find(id);
    return i == IdMap::NPOS ? nullptr : &od_[i];
  }
  const Order* find(const Event& e) const { return find(e.id); }
  size_t n_levels(int8_t side) const { return side_[si(side)].size(); }
  size_t n_orders() const { return ids_.size(); }
  uint64_t take_seq() { return seq_ += SEQ_STEP; }  // reserve a queue position (virtual orders)
  uint64_t cur_seq() const { return seq_; }
  std::string validate() const;  // "" when every invariant holds

 private:
  struct Ref { int64_t key; uint32_t lvl; };  // key ascending, best level at the back
  std::vector<Ref> side_[2];
  std::vector<Level> lv_;
  std::vector<uint32_t> lv_free_;
  std::vector<Order> od_;
  std::vector<uint32_t> od_free_;
  IdMap ids_;
  uint64_t seq_ = 0;

  static int64_t key(int8_t side, px_t p) { return side == BID ? p : -p; }
  size_t lower(int8_t side, int64_t k) const {
    const auto& s = side_[si(side)];
    size_t n = s.size(), lim = n > 12 ? n - 12 : 0;  // activity clusters at the touch
    size_t i = n;
    while (i > lim && s[i - 1].key >= k) --i;
    if (i > lim || lim == 0) return i;
    return std::lower_bound(s.begin(), s.begin() + lim, k, [](const Ref& r, int64_t v) { return r.key < v; }) - s.begin();
  }
  uint32_t find_level(int8_t side, px_t p) const {
    const auto& s = side_[si(side)];
    size_t i = lower(side, key(side, p));
    return i < s.size() && s[i].key == key(side, p) ? s[i].lvl : NIL;
  }
  uint32_t get_level(int8_t side, px_t p);
  void drop_level(int8_t side, uint32_t l);
  void unlink(uint32_t oi);
};

}  // namespace ql
