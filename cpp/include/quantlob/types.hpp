// QUANTLOB core types. Prices are integers in "price units" (e.g. 1/10000 USD),
// quantities are integers in "quantity units" (shares, satoshi). No floating
// point ever touches the book.
#pragma once
#include <cstdint>
#include <stdexcept>
#include <string>
#include <vector>

namespace ql {

using ts_t = int64_t;    // nanoseconds
using px_t = int64_t;    // price units
using qty_t = int64_t;   // quantity units
using oid_t = uint64_t;  // exchange order id

enum class EvType : uint8_t { Add = 1, Cancel = 2, Modify = 3, Execute = 4, Trade = 5, Clear = 6 };

// Side of the RESTING order. For Execute/Trade the aggressor is the opposite side.
constexpr int8_t BID = 1;
constexpr int8_t ASK = -1;
inline int si(int8_t side) { return side == BID ? 0 : 1; }

enum EvFlags : uint16_t {
  F_SYNTH = 1,     // inserted by an adapter to reconcile with a vendor snapshot
  F_SNAPSHOT = 2,  // part of an initial/recovery snapshot (true queue order may be unknown)
  F_BY_ID = 4,     // Add only: take the queue place implied by the order id (ids grow with time)
};

#pragma pack(push, 1)
struct Event {
  ts_t ts;
  oid_t id;
  px_t price;
  qty_t qty;  // Add/Modify: new size. Cancel: size removed (0 = all). Execute/Trade: size traded.
  uint8_t type;
  int8_t side;
  uint16_t flags;
  uint32_t pad;
};
#pragma pack(pop)
static_assert(sizeof(Event) == 40);

// SplitMix64-seeded xoshiro256**. Own implementation so that a seed gives the
// same stream on every platform and standard library.
class Rng {
  uint64_t s_[4];
  static uint64_t rotl(uint64_t x, int k) { return (x << k) | (x >> (64 - k)); }

 public:
  explicit Rng(uint64_t seed = 1) {
    for (auto& v : s_) {
      seed += 0x9e3779b97f4a7c15ULL;
      uint64_t z = seed;
      z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
      z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
      v = z ^ (z >> 31);
    }
  }
  uint64_t next() {
    const uint64_t r = rotl(s_[1] * 5, 7) * 9, t = s_[1] << 17;
    s_[2] ^= s_[0]; s_[3] ^= s_[1]; s_[1] ^= s_[2]; s_[0] ^= s_[3];
    s_[2] ^= t; s_[3] = rotl(s_[3], 45);
    return r;
  }
  double uniform() { return static_cast<double>(next() >> 11) * 0x1.0p-53; }  // [0,1)
  uint64_t below(uint64_t n) { return n ? next() % n : 0; }
  double exponential(double rate);
  double normal();
};

}  // namespace ql
