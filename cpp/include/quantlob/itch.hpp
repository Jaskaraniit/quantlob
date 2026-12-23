// NASDAQ TotalView-ITCH 5.0: BinaryFILE stream -> normalized events of selected stocks.
// The stream may arrive in pieces of any size. Every stock keeps its own book, which supplies the price and side of messages that
// only name an order, and lets the parser count messages that cannot be right instead of passing them on.
#pragma once
#include <array>
#include <memory>
#include <string>
#include <vector>
#include "quantlob/order_book.hpp"

namespace ql {

struct ItchStats {
  uint64_t adds = 0, executions = 0, cancels = 0, replaces = 0, hidden_trades = 0;
  uint64_t duplicate_adds = 0, orphan_executions = 0, orphan_cancels = 0, orphan_replaces = 0, oversize_executions = 0, oversize_cancels = 0;
  uint64_t cross_executions = 0;       // filled in an auction, not against a visible trade: exported as cancels
  uint64_t other_price_executions = 0; // executed at a price different from the displayed one
  uint64_t inferred_at_mid = 0;        // hidden trades exactly at the mid: side taken from the last price change
  uint64_t backwards = 0, cross_volume = 0;
  std::vector<std::pair<ts_t, char>> halts;  // trading state changes
};

class ItchParser {
 public:
  ItchParser(const std::vector<std::string>& symbols, ts_t midnight, ts_t end);
  void feed(const uint8_t* p, size_t n);
  uint64_t messages() const { return messages_; }
  const std::vector<std::pair<char, ts_t>>& system() const { return system_; }
  struct Stock { std::string symbol; LimitOrderBook book; std::vector<Event> events; ItchStats stats; px_t last_trade = 0; int8_t last_side = BID; uint32_t round_lot = 0; bool seen = false; };
  std::vector<Stock>& stocks() { return stocks_; }
  size_t left_over() const { return tail_.size(); }  // 0 after a complete file

 private:
  void message(const uint8_t* m, size_t n);
  std::vector<Stock> stocks_;
  std::array<int16_t, 65536> of_{};  // stock locate code -> index, -1 for the stocks nobody asked for
  std::vector<uint8_t> tail_;
  std::vector<std::pair<char, ts_t>> system_;
  uint64_t messages_ = 0;
  ts_t midnight_, end_;
};

}  // namespace ql
