#include "quantlob/itch.hpp"
#include <algorithm>
#include <cstring>

namespace ql {
namespace {
inline uint64_t be(const uint8_t* p, int n) { uint64_t v = 0; for (int i = 0; i < n; ++i) v = v << 8 | p[i]; return v; }
// message lengths of version 5.0, 0 for types that carry nothing we use
constexpr size_t need(char t) {
  switch (t) {
    case 'S': return 12; case 'R': return 39; case 'H': return 25; case 'A': return 36; case 'F': return 40; case 'E': return 31; case 'C': return 36;
    case 'X': return 23; case 'D': return 19; case 'U': return 35; case 'P': return 44; case 'Q': return 40; default: return 0;
  }
}
}  // namespace

ItchParser::ItchParser(const std::vector<std::string>& symbols, ts_t midnight, ts_t end) : midnight_(midnight), end_(end) {
  of_.fill(-1);
  stocks_.resize(symbols.size());
  for (size_t i = 0; i < symbols.size(); ++i) stocks_[i].symbol = symbols[i];
}

void ItchParser::feed(const uint8_t* p, size_t n) {
  size_t i = 0;
  if (!tail_.empty()) {  // finish the message that was cut by the last piece
    while (i < n && (tail_.size() < 2 || tail_.size() < 2 + be(tail_.data(), 2))) tail_.push_back(p[i++]);
    if (tail_.size() < 2 || tail_.size() < 2 + be(tail_.data(), 2)) return;
    message(tail_.data() + 2, tail_.size() - 2);
    tail_.clear();
  }
  while (i + 2 <= n) {
    const size_t len = static_cast<size_t>(p[i]) << 8 | p[i + 1];
    if (i + 2 + len > n) break;
    if (len) message(p + i + 2, len);
    i += 2 + len;
  }
  tail_.assign(p + i, p + n);
}

void ItchParser::message(const uint8_t* m, size_t n) {
  ++messages_;
  const char t = static_cast<char>(m[0]);
  const size_t want = need(t);
  if (!want) return;
  if (n < want) throw std::runtime_error(std::string("ITCH message of type ") + t + " is too short: not a version 5.0 file?");
  const ts_t ts = midnight_ + static_cast<ts_t>(be(m + 5, 6));
  if (t == 'S') { system_.emplace_back(static_cast<char>(m[11]), ts); return; }
  const size_t loc = be(m + 1, 2);
  if (t == 'R') {
    std::string s(reinterpret_cast<const char*>(m + 11), 8);
    s.erase(s.find_last_not_of(' ') + 1);
    for (size_t i = 0; i < stocks_.size(); ++i) if (stocks_[i].symbol == s) { of_[loc] = static_cast<int16_t>(i); stocks_[i].seen = true; stocks_[i].round_lot = static_cast<uint32_t>(be(m + 21, 4)); }
    return;
  }
  const int k = of_[loc];
  if (k < 0 || ts > end_) return;
  Stock& s = stocks_[static_cast<size_t>(k)];
  ItchStats& c = s.stats;
  if (!s.events.empty() && ts < s.events.back().ts) ++c.backwards;
  auto put = [&](EvType type, oid_t id, px_t px, qty_t q, int8_t side) {
    const Event e{ts, id, px, q, static_cast<uint8_t>(type), side, 0, 0};
    s.events.push_back(e);
    if (type != EvType::Trade) s.book.apply(e);
  };
  switch (t) {
    case 'A': case 'F': {
      const oid_t id = be(m + 11, 8);
      if (s.book.find(id)) { ++c.duplicate_adds; return; }
      ++c.adds;
      put(EvType::Add, id, static_cast<px_t>(be(m + 32, 4)), static_cast<qty_t>(be(m + 20, 4)), m[19] == 'B' ? BID : ASK);
      return;
    }
    case 'E': case 'C': {
      const oid_t id = be(m + 11, 8);
      const Order* o = s.book.find(id);
      if (!o) { ++c.orphan_executions; return; }
      qty_t q = static_cast<qty_t>(be(m + 19, 4));
      if (q > o->qty) { ++c.oversize_executions; q = o->qty; }
      const px_t px = o->price; const int8_t side = o->side;
      if (t == 'C' && m[31] != 'Y') { ++c.cross_executions; put(EvType::Cancel, id, px, q, side); return; }
      if (t == 'C') ++c.other_price_executions;
      ++c.executions;
      put(EvType::Execute, id, px, q, side);
      s.last_side = side; s.last_trade = px;
      return;
    }
    case 'X': case 'D': {
      const oid_t id = be(m + 11, 8);
      const Order* o = s.book.find(id);
      if (!o) { ++c.orphan_cancels; return; }
      qty_t q = t == 'X' ? static_cast<qty_t>(be(m + 19, 4)) : o->qty;
      if (q > o->qty) { ++c.oversize_cancels; q = o->qty; }
      ++c.cancels;
      put(EvType::Cancel, id, o->price, q, o->side);
      return;
    }
    case 'U': {  // a replacement gives up its place: the old order leaves, a new one joins at the back
      const oid_t id = be(m + 11, 8), fresh = be(m + 19, 8);
      const Order* o = s.book.find(id);
      if (!o) { ++c.orphan_replaces; return; }
      const int8_t side = o->side;
      ++c.replaces;
      put(EvType::Cancel, id, o->price, o->qty, side);
      if (s.book.find(fresh)) { ++c.duplicate_adds; return; }
      put(EvType::Add, fresh, static_cast<px_t>(be(m + 31, 4)), static_cast<qty_t>(be(m + 27, 4)), side);
      return;
    }
    case 'P': {  // hidden order traded. The feed no longer says which side rested, so it is inferred from the quotes at that moment
      const px_t px = static_cast<px_t>(be(m + 32, 4));
      LevelView b{}, a{};
      int8_t side = s.last_side;
      const bool two = s.book.level_at(BID, 0, b) && s.book.level_at(ASK, 0, a);
      if (two && 2 * px != b.price + a.price) side = 2 * px > b.price + a.price ? ASK : BID;
      else { ++c.inferred_at_mid; if (s.last_trade && px != s.last_trade) side = px > s.last_trade ? ASK : BID; }
      ++c.hidden_trades;
      put(EvType::Trade, 0, px, static_cast<qty_t>(be(m + 20, 4)), side);
      s.last_side = side; s.last_trade = px;
      return;
    }
    case 'Q': c.cross_volume += be(m + 11, 8); return;
    case 'H': c.halts.emplace_back(ts, static_cast<char>(m[19])); return;
    default: return;
  }
}

}  // namespace ql
