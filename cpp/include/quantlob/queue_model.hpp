// Queue position models.
//
// A virtual order holds a place (price, seq) in the historical FIFO queue. The
// models differ only in how they learn that the queue AHEAD of us got shorter:
//
//   Fifo          Model A. Uses order-level data: a cancel is ahead of us if and
//                 only if that order arrived before us. Exact, given the data.
//   Probabilistic Model B. Pretends only level sizes are visible. Each cancel is
//                 ahead of us with probability f(ahead)/(f(ahead)+f(behind)).
//   Depletion     Model C. Expected-value version: a cancel removes
//                 phi * q * ahead/(ahead+behind) from the queue ahead, with phi
//                 calibrated on order-level data.
//   Conservative  Model C with phi = 0: cancels never help us; only trades do.
//   Naive         NOT a queue model. Fills completely on the first trade at our
//                 price. It is what simple backtests assume and exists only to
//                 measure how wrong that assumption is.
#pragma once
#include <algorithm>
#include <cmath>
#include "types.hpp"

namespace ql {

enum class QueueKind : uint8_t { Fifo = 0, Probabilistic = 1, Depletion = 2, Conservative = 3, Naive = 4 };

struct QueueConfig {
  int kind = 0;
  double prob_power = 1.0;  // Probabilistic: f(x) = x^power
  double phi = 1.0;         // Depletion: cancel share relative to uniform cancellation
};

struct QueuePos {
  uint64_t seq = 0;          // our time priority
  double ahead = 0, behind = 0;
  double initial_ahead = 0;
  double executed_ahead = 0, cancelled_ahead = 0;
};

class QueueModel {
  QueueConfig c_;
  QueueKind k_;
  static double f(double x, double n) { return n == 1.0 ? x : std::pow(x, n); }

 public:
  explicit QueueModel(const QueueConfig& c = {}) : c_(c), k_(static_cast<QueueKind>(c.kind)) {}
  QueueKind kind() const { return k_; }

  void join(QueuePos& q, uint64_t seq, qty_t level_qty) const {
    q = {};
    q.seq = seq;
    q.ahead = q.initial_ahead = static_cast<double>(level_qty);
  }
  // Normally a new order goes behind us. With order-level data an adapter can reveal
  // an older order late; its time priority then says it was ahead all along.
  void on_add(QueuePos& q, qty_t qty, uint64_t order_seq) const {
    (k_ == QueueKind::Fifo && order_seq < q.seq ? q.ahead : q.behind) += static_cast<double>(qty);
  }

  // A historical order at our price shrank or left without trading.
  // level_after = historical level size after the event.
  void on_cancel(QueuePos& q, qty_t qty, uint64_t order_seq, qty_t level_after, Rng& rng) const {
    const double x = static_cast<double>(qty);
    double take = 0;
    switch (k_) {
      case QueueKind::Fifo:
        take = order_seq < q.seq ? x : 0;
        break;
      case QueueKind::Probabilistic: {
        const double fa = f(q.ahead, c_.prob_power), fb = f(q.behind, c_.prob_power);
        if (fa > 0 && rng.uniform() * (fa + fb) < fa) take = x;
        break;
      }
      case QueueKind::Depletion:
        if (q.ahead > 0) take = c_.phi * x * q.ahead / (q.ahead + q.behind);
        break;
      default: break;
    }
    take = std::min(take, q.ahead);
    q.ahead -= take;
    q.cancelled_ahead += take;
    settle(q, level_after);
  }

  // A historical order at our price was executed for `qty`. Returns the part of
  // that trade that price-time priority gives to us (before capping at our size).
  qty_t on_execute(QueuePos& q, qty_t qty, uint64_t order_seq, qty_t level_after) const {
    if (k_ == QueueKind::Naive) return INT64_MAX;
    const double x = static_cast<double>(qty);
    qty_t ours = 0;
    if (k_ == QueueKind::Fifo) {
      if (order_seq < q.seq) { q.ahead -= std::min(x, q.ahead); q.executed_ahead += x; }
      // Someone behind us traded. If nobody is ahead of us, that trade was ours. If real orders
      // ARE still ahead, the exchange skipped them (NASDAQ does this for about 2% of executions,
      // e.g. price-sliding orders that rank better than they display) and would have skipped us too.
      else if (q.ahead <= 0) ours = qty;
    } else {
      const double used = std::min(x, q.ahead);
      q.ahead -= used;
      q.executed_ahead += used;
      ours = static_cast<qty_t>(std::floor(x - used + 1e-9));
    }
    settle(q, level_after);
    return ours;
  }

 private:
  // The level size is public information, so no estimate may exceed it.
  void settle(QueuePos& q, qty_t level_after) const {
    const double L = static_cast<double>(level_after);
    if (k_ != QueueKind::Fifo && q.ahead > L) { q.cancelled_ahead += q.ahead - L; q.ahead = L; }
    q.behind = std::max(0.0, L - q.ahead);
  }
};

}  // namespace ql
