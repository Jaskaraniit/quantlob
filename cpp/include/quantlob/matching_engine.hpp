// Price-time priority matching engine. Used where our orders are REAL
// participants: synthetic markets, and the ground truth that the historical
// overlay simulator is tested against.
#pragma once
#include "order_book.hpp"

namespace ql {

enum class OrdType : uint8_t { Limit = 0, Market = 1, IOC = 2, PostOnly = 3, FOK = 4 };

struct MatchResult {
  bool accepted = false;
  qty_t filled = 0, resting = 0;
  double notional = 0;  // sum(price*qty) over fills, price units
};

class MatchingEngine {
 public:
  LimitOrderBook book;
  std::vector<Event> tape;  // every resulting book event, in normalized form
  bool record = true;

  MatchResult submit(ts_t ts, oid_t id, int8_t side, OrdType type, px_t price, qty_t qty);
  bool cancel(ts_t ts, oid_t id);
  bool modify(ts_t ts, oid_t id, px_t price, qty_t qty);
};

}  // namespace ql
