// Open-addressing order-id -> pool-index map. Linear probing with backward-shift
// deletion, so there are no tombstones and lookups stay short however long the
// session runs (exchange feeds delete almost every order they add).
#pragma once
#include <cstdint>
#include <vector>

namespace ql {

class IdMap {
  static constexpr uint64_t EMPTY = ~0ULL;
  struct Slot { uint64_t key; uint32_t val; };
  std::vector<Slot> t_;
  size_t mask_, n_ = 0;
  static uint64_t hash(uint64_t x) {
    x ^= x >> 33; x *= 0xff51afd7ed558ccdULL; x ^= x >> 33;
    return x;
  }
  void grow() {
    std::vector<Slot> old = std::move(t_);
    t_.assign(old.size() * 2, {EMPTY, 0});
    mask_ = t_.size() - 1;
    n_ = 0;
    for (auto& s : old) if (s.key != EMPTY) insert(s.key, s.val);
  }

 public:
  static constexpr uint32_t NPOS = ~0U;
  explicit IdMap(size_t cap = 1 << 14) : t_(cap, Slot{EMPTY, 0}), mask_(cap - 1) {}
  uint32_t find(uint64_t k) const {
    for (size_t i = hash(k) & mask_;; i = (i + 1) & mask_) {
      if (t_[i].key == k) return t_[i].val;
      if (t_[i].key == EMPTY) return NPOS;
    }
  }
  void insert(uint64_t k, uint32_t v) {
    if ((n_ + 1) * 10 > t_.size() * 6) grow();
    size_t i = hash(k) & mask_;
    while (t_[i].key != EMPTY && t_[i].key != k) i = (i + 1) & mask_;
    if (t_[i].key == EMPTY) ++n_;
    t_[i] = {k, v};
  }
  void erase(uint64_t k) {
    size_t i = hash(k) & mask_;
    while (t_[i].key != k) {
      if (t_[i].key == EMPTY) return;
      i = (i + 1) & mask_;
    }
    --n_;
    for (size_t j = i;;) {
      j = (j + 1) & mask_;
      if (t_[j].key == EMPTY) break;
      size_t h = hash(t_[j].key) & mask_;
      // can t_[j] move back to the hole at i?
      if (((j - h) & mask_) >= ((j - i) & mask_)) { t_[i] = t_[j]; i = j; }
    }
    t_[i].key = EMPTY;
  }
  size_t size() const { return n_; }
  void clear() { for (auto& s : t_) s.key = EMPTY; n_ = 0; }
};

}  // namespace ql
