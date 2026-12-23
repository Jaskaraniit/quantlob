#include "quantlob/tools.hpp"
#include <cmath>
#include <cstdio>
#include <memory>
#include <unordered_map>

namespace ql {

// ---------------------------------------------------------------- LOBSTER
namespace {
std::string slurp(const std::string& p) {
  std::unique_ptr<FILE, int (*)(FILE*)> f(std::fopen(p.c_str(), "rb"), &std::fclose);
  if (!f) throw std::runtime_error("cannot open " + p);
  std::fseek(f.get(), 0, SEEK_END);
  std::string s(static_cast<size_t>(std::ftell(f.get())), '\0');
  std::fseek(f.get(), 0, SEEK_SET);
  if (std::fread(s.data(), 1, s.size(), f.get()) != s.size()) throw std::runtime_error("short read on " + p);
  return s;
}
struct Cursor {
  const char *p, *end;
  bool eof() { while (p < end && (*p == '\n' || *p == '\r')) ++p; return p >= end; }
  int64_t integer() {
    bool neg = p < end && *p == '-';
    if (neg) ++p;
    int64_t v = 0;
    while (p < end && *p >= '0' && *p <= '9') v = v * 10 + (*p++ - '0');
    if (p < end && *p == ',') ++p;
    return neg ? -v : v;
  }
  int64_t nanos() {  // "34200.01399412" -> ns, exactly
    int64_t v = 0;
    while (p < end && *p >= '0' && *p <= '9') v = v * 10 + (*p++ - '0');
    int64_t frac = 0; int d = 0;
    if (p < end && *p == '.') for (++p; p < end && *p >= '0' && *p <= '9'; ++p) if (d < 9) { frac = frac * 10 + (*p - '0'); ++d; }
    for (; d < 9; ++d) frac *= 10;
    if (p < end && *p == ',') ++p;
    return v * 1'000'000'000 + frac;
  }
};
size_t columns(const std::string& s) {
  size_t c = 1;
  for (char ch : s) { if (ch == ',') ++c; if (ch == '\n') break; }
  return c;
}
}  // namespace

std::vector<Event> normalize_lobster(const std::string& mp, const std::string& op, bool reconcile, NormStats& st) {
  const std::string ms = slurp(mp), os = slurp(op);
  const size_t L = columns(os) / 4;
  constexpr oid_t ANON = 1ULL << 63;
  struct Msg { ts_t ts; int64_t type; oid_t id; qty_t size; px_t px; int8_t side; };
  std::vector<Msg> msgs;
  msgs.reserve(ms.size() / 36);
  for (Cursor m{ms.data(), ms.data() + ms.size()}; !m.eof();) {
    Msg x;
    x.ts = m.nanos(); x.type = m.integer(); x.id = static_cast<oid_t>(m.integer());
    x.size = m.integer(); x.px = m.integer(); x.side = static_cast<int8_t>(m.integer());
    msgs.push_back(x);
  }
  // future[id]: size this order still has to lose in messages we have not processed yet
  std::unordered_map<oid_t, qty_t> future;
  std::unordered_map<px_t, std::vector<oid_t>> orphans[2];  // orders that never had an Add message
  {
    std::unordered_map<oid_t, bool> known;
    for (const Msg& x : msgs) {
      if (x.type == 1) known[x.id] = true;
      else if (x.type >= 2 && x.type <= 4) {
        future[x.id] += x.size;
        if (known.emplace(x.id, true).second) orphans[si(x.side)][x.px].push_back(x.id);
      }
    }
    for (auto& o : orphans) for (auto& kv : o) std::sort(kv.second.begin(), kv.second.end());
  }
  auto alive_later = [&](oid_t id) { auto it = future.find(id); return it != future.end() && it->second > 0; };

  std::vector<Event> out;
  out.reserve(msgs.size() + msgs.size() / 8);
  LimitOrderBook book;
  oid_t anon = ANON, newest = 0;  // newest id seen so far: later ids do not exist yet
  auto emit = [&](ts_t ts, oid_t id, px_t px, qty_t q, EvType t, int8_t side, uint16_t fl) {
    Event e{ts, id, px, q, static_cast<uint8_t>(t), side, fl, 0};
    out.push_back(e);
    return book.apply(e);
  };
  std::vector<LevelView> want[2];

  // Make the queue at (side, px) add up to `target`.
  auto fix_level = [&](ts_t ts, int8_t side, px_t px, qty_t target, uint16_t fl) {
    auto have = [&] { return book.level_qty(side, px); };
    if (target > 0) {
      auto it = orphans[si(side)].find(px);
      if (it != orphans[si(side)].end())
        for (oid_t id : it->second) {
          if (id > newest) break;
          if (!book.find(id) && alive_later(id)) {
            emit(ts, id, px, future[id], EvType::Add, side, fl | F_BY_ID);
            ++st.synth_adds;
          }
        }
    }
    for (int pass = 0; pass < 2 && have() > target; ++pass) {  // first orders never heard of again, then the back
      auto q = book.queue(side, px);
      for (auto o = q.rbegin(); o != q.rend() && have() > target; ++o) {
        if (pass == 0 && alive_later(o->id)) continue;
        emit(ts, o->id, px, std::min(o->qty, have() - target), EvType::Cancel, side, fl);
        ++st.synth_cancels;
        st.forced += pass;
      }
    }
    if (have() < target) { emit(ts, anon++, px, target - have(), EvType::Add, side, fl); ++st.synth_adds; }
  };

  Cursor o{os.data(), os.data() + os.size()};
  // The opening book holds only orders older than the first new order id.
  for (const Msg& x : msgs) if (x.type == 1) { newest = x.id; break; }
  for (size_t i = 0; i < msgs.size() && !o.eof(); ++i) {
    const Msg& x = msgs[i];
    want[0].clear(); want[1].clear();
    for (size_t l = 0; l < L; ++l) {
      px_t ap = o.integer(); qty_t aq = o.integer(); px_t bp = o.integer(); qty_t bq = o.integer();
      if (bq > 0 && bp > 0) want[0].push_back({bp, bq, 0});
      if (aq > 0 && ap < 9'999'999'999) want[1].push_back({ap, aq, 0});
    }
    ++st.messages;
    if (x.type >= 2 && x.type <= 4) future[x.id] -= x.size;
    if (i == 0) {  // row 0 is the state AFTER message 0
      for (int s = 0; s < 2; ++s)
        for (const auto& w : want[s]) {
          const int8_t sd = s == 0 ? BID : ASK;
          const bool mine = x.type == 1 && sd == x.side && w.price == x.px;
          fix_level(x.ts, sd, w.price, w.qty - (mine ? x.size : 0), F_SNAPSHOT);
          if (mine) emit(x.ts, x.id, x.px, x.size, EvType::Add, sd, F_SNAPSHOT);
        }
      st.synth_adds = st.synth_cancels = 0;
      continue;
    }
    if (x.type == 7) { ++st.halts; continue; }
    if (x.type == 1) {
      // Orders entered before the open are displayed at the open under their old id and
      // keep their old time priority (visible in who gets executed first).
      emit(x.ts, x.id, x.px, x.size, EvType::Add, x.side, x.id < newest ? F_BY_ID : 0);
      newest = std::max(newest, x.id);
    } else if (x.type == 5) {
      emit(x.ts, 0, x.px, x.size, EvType::Trade, x.side, 0);
    } else if (x.type >= 2 && x.type <= 4) {
      const Order* k = book.find(x.id);
      oid_t target = x.id;
      if (!k) {  // we failed to identify this order earlier: charge it to an unidentified one
        ++st.unknown_id;
        for (const Order& q : book.queue(x.side, x.px)) if (!alive_later(q.id) && q.qty >= x.size) { target = q.id; k = book.find(target); break; }
      }
      const EvType et = x.type == 4 ? EvType::Execute : EvType::Cancel;
      if (k) {
        const ApplyResult r = emit(x.ts, target, x.px, x.size, et, x.side, 0);
        if (x.type == 4) { ++st.exec_total; st.exec_at_head += r.at_head && target == x.id; }
      } else {
        ++st.unresolved;
        if (x.type == 4) { ++st.exec_total; emit(x.ts, x.id, x.px, x.size, et, x.side, 0); }  // the trade still happened
      }
    }
    // ---- compare with LOBSTER's own book
    ++st.rows_checked;
    LevelView v;
    bool touch = true;
    for (int s = 0; s < 2; ++s) {
      const bool have = book.level_at(s == 0 ? BID : ASK, 0, v);
      if (want[s].empty() ? have : (!have || v.price != want[s][0].price || v.qty != want[s][0].qty)) touch = false;
    }
    st.rows_touch_ok += touch;
    if (!reconcile) continue;
    for (int s = 0; s < 2; ++s) {
      const int8_t sd = s == 0 ? BID : ASK;
      for (size_t l = 0; l < want[s].size(); ++l) {
        const LevelView w = want[s][l];
        while (book.level_at(sd, l, v) && (sd == BID ? v.price > w.price : v.price < w.price)) {
          ++st.fixes_by_level[std::min<size_t>(l, 9)];
          fix_level(x.ts, sd, v.price, 0, F_SYNTH);
        }
        if (book.level_qty(sd, w.price) != w.qty) {
          ++st.fixes_by_level[std::min<size_t>(l, 9)];
          fix_level(x.ts, sd, w.price, w.qty, F_SYNTH);
        }
      }
    }
  }
  return out;
}

// Every resting order as an event, level by level, first in line first.
static std::vector<Event> open_book(const LimitOrderBook& b, ts_t stamp) {
  std::vector<Event> out;
  LevelView v;
  for (int8_t s : {BID, ASK})
    for (size_t l = 0; b.level_at(s, l, v); ++l)
      for (const Order& o : b.queue(s, v.price))
        out.push_back({stamp, o.id, o.price, o.qty, static_cast<uint8_t>(EvType::Add), s, F_SNAPSHOT, 0});
  return out;
}

std::vector<Event> slice_events(const Event* ev, size_t n, ts_t t0, ts_t t1) {
  LimitOrderBook b;
  size_t i = 0;
  for (; i < n && ev[i].ts < t0; ++i) b.apply(ev[i]);
  std::vector<Event> out = open_book(b, t0 - 1);
  for (; i < n && ev[i].ts <= t1; ++i) out.push_back(ev[i]);
  return out;
}

EventIndex::EventIndex(const Event* ev, size_t n, size_t every) : ev_(ev), n_(n) {
  LimitOrderBook b;
  for (size_t i = 0; i < n; ++i) {
    if (i && i % every == 0) marks_.push_back({i, open_book(b, ev[i - 1].ts)});
    b.apply(ev[i]);
  }
}

size_t EventIndex::before(ts_t t) const {
  return static_cast<size_t>(std::lower_bound(ev_, ev_ + n_, t, [](const Event& e, ts_t x) { return e.ts < x; }) - ev_);
}

std::vector<Event> EventIndex::slice(ts_t t0, ts_t t1) const {
  const size_t a = before(t0), z = std::max(a, before(t1 + 1));
  LimitOrderBook b;
  size_t i = 0;
  const auto m = std::upper_bound(marks_.begin(), marks_.end(), a, [](size_t x, const Mark& k) { return x < k.i; });
  if (m != marks_.begin()) {
    for (const Event& e : std::prev(m)->book) b.apply(e);
    i = std::prev(m)->i;
  }
  for (; i < a; ++i) b.apply(ev_[i]);
  std::vector<Event> out = open_book(b, t0 - 1);
  out.insert(out.end(), ev_ + a, ev_ + z);
  return out;
}

// -------------------------------------------------------- synthetic flow
std::vector<Command> generate_flow(const SynthParams& p) {
  Rng rng(p.seed);
  MatchingEngine me;
  me.record = false;
  std::vector<Command> out;
  out.reserve(p.n);
  std::vector<oid_t> live;
  oid_t next_id = 1;
  double t = 0, value = static_cast<double>(p.start_price) / static_cast<double>(p.tick), R[2] = {0, 0};
  auto push = [&](oid_t id, px_t px, qty_t q, CmdKind k, int8_t s) {
    const ts_t ts = p.start_ts + static_cast<ts_t>(t * 1e9);
    out.push_back({ts, id, px, q, k, s, 0, 0});
    switch (k) {
      case C_LIMIT: if (me.submit(ts, id, s, OrdType::Limit, px, q).resting > 0) live.push_back(id); break;
      case C_MARKET: me.submit(ts, id, s, OrdType::Market, 0, q); break;
      case C_CANCEL: me.cancel(ts, id); break;
      case C_MODIFY: me.modify(ts, id, px, q); break;
    }
  };
  auto lots = [&] { return p.lot * static_cast<qty_t>(1 + rng.below(static_cast<uint64_t>(p.max_lots))); };
  for (int l = 1; l <= 10; ++l)
    for (int j = 0; j < 4; ++j)
      for (int8_t s : {BID, ASK}) push(next_id++, p.start_price - s * l * p.tick, lots(), C_LIMIT, s);
  while (out.size() < p.n) {
    // drop ids that already traded or were cancelled (lazily, at the sampled slot)
    const double rl = 2 * p.limit_rate, rc = p.cancel_rate * static_cast<double>(live.size());
    const double rm = 2 * p.mo_mu + p.mo_alpha * (R[0] + R[1]);  // an upper bound until the next event
    const double tot = rl + rc + rm, dt = rng.exponential(tot);
    t += dt;
    value += p.value_vol * std::sqrt(dt) * rng.normal();
    const double dec = std::exp(-p.mo_beta * dt);
    R[0] *= dec; R[1] *= dec;
    double u = rng.uniform() * tot;
    if (u < rl) {
      const int8_t s = rng.uniform() < 0.5 ? BID : ASK;
      const px_t ref = me.book.has(-s) ? me.book.best(-s) : (me.book.has(s) ? me.book.best(s) + s * p.tick : p.start_price);
      px_t d = 1;
      while (d < 30 && rng.uniform() > p.depth_decay) ++d;
      if (rng.uniform() < p.marketable) d = 0;
      push(next_id++, ref - s * d * p.tick, lots(), C_LIMIT, s);
    } else if (u < rl + rc) {
      const size_t j = rng.below(live.size());
      const oid_t id = live[j];
      const Order* o = me.book.find(id);
      if (!o) { live[j] = live.back(); live.pop_back(); continue; }
      if (rng.uniform() < p.modify_share) {
        const bool shrink = rng.uniform() < 0.5 && o->qty > p.lot;
        push(id, o->price, shrink ? o->qty - p.lot : o->qty + p.lot, C_MODIFY, o->side);
      } else {
        push(id, 0, 0, C_CANCEL, o->side);
        live[j] = live.back(); live.pop_back();
      }
    } else {
      u -= rl + rc;
      const double l0 = p.mo_mu + p.mo_alpha * R[0], l1 = p.mo_mu + p.mo_alpha * R[1];
      if (u >= l0 + l1) continue;  // thinning
      int s = u < l0 ? 0 : 1;      // 0 = buyer
      if (me.book.two_sided() && rng.uniform() < p.informed) s = value > me.book.mid() / static_cast<double>(p.tick) ? 0 : 1;
      const int8_t side = s == 0 ? BID : ASK;
      if (me.book.n_levels(-side) < 4) continue;  // keep the synthetic book alive
      R[s] += 1;
      push(next_id++, 0, lots(), C_MARKET, side);
    }
  }
  return out;
}

std::vector<Event> run_commands(const std::vector<Command>& cmds, const RealProbe* probe, ProbeFill* pf) {
  constexpr oid_t PID = ~0ULL - 1;
  MatchingEngine me;
  bool pending = probe != nullptr;
  size_t seen = 0;
  auto scan = [&](ts_t ts) {
    if (!probe) return;
    for (; seen < me.tape.size(); ++seen) {
      const Event& e = me.tape[seen];
      if (e.id != PID || e.type != static_cast<uint8_t>(EvType::Execute)) continue;
      if (!pf->first) pf->first = ts;
      pf->filled += e.qty;
      if (pf->filled == probe->qty) pf->full = ts;
    }
  };
  for (const Command& c : cmds) {
    if (pending && c.ts > probe->ts) {
      pending = false;
      pf->placed = me.submit(probe->ts, PID, probe->side, OrdType::PostOnly, probe->price, probe->qty).accepted;
    }
    switch (c.kind) {
      case C_LIMIT: me.submit(c.ts, c.id, c.side, OrdType::Limit, c.price, c.qty); break;
      case C_MARKET: me.submit(c.ts, c.id, c.side, OrdType::Market, 0, c.qty); break;
      case C_CANCEL: me.cancel(c.ts, c.id); break;
      case C_MODIFY: me.modify(c.ts, c.id, c.price, c.qty); break;
    }
    scan(c.ts);
  }
  return std::move(me.tape);
}

// --------------------------------------------------------- series and outcomes
Outcomes order_outcomes(const Event* ev, size_t n, ts_t t0, ts_t t1) {
  Outcomes o;
  LimitOrderBook b;
  std::unordered_map<oid_t, size_t> idx;
  for (size_t i = 0; i < n; ++i) {
    const Event& e = ev[i];
    if (e.type == static_cast<uint8_t>(EvType::Add) && !(e.flags & (F_SYNTH | F_SNAPSHOT)) && e.ts >= t0 && e.ts < t1 &&
        b.has(e.side) && b.best(e.side) == e.price) {
      idx[e.id] = o.ts.size();
      o.ts.push_back(e.ts); o.ts_end.push_back(0); o.ts_exec.push_back(0); o.price.push_back(e.price);
      o.qty.push_back(e.qty); o.executed.push_back(0); o.side.push_back(e.side);
      o.ahead.push_back(static_cast<double>(b.best_qty(e.side)));
    }
    if (e.type == static_cast<uint8_t>(EvType::Modify)) {  // an order that gives up its place is no longer "in front of us"
      const auto it = idx.find(e.id);
      const Order* q = it == idx.end() ? nullptr : b.find(e.id);
      if (q && (e.price != q->price || e.qty > q->qty)) { o.ts_end[it->second] = e.ts; idx.erase(it); }
    }
    b.apply(e);
    if (e.type == static_cast<uint8_t>(EvType::Execute) || e.type == static_cast<uint8_t>(EvType::Cancel)) {
      auto it = idx.find(e.id);
      if (it == idx.end()) continue;
      const size_t j = it->second;
      if (e.type == static_cast<uint8_t>(EvType::Execute)) { o.executed[j] += e.qty; if (!o.ts_exec[j]) o.ts_exec[j] = e.ts; }
      if (!b.find(e.id)) { o.ts_end[j] = e.ts; idx.erase(it); }
    }
  }
  return o;
}

BookSeries book_series(const Event* ev, size_t n, size_t depth, ts_t every) {
  BookSeries s;
  s.depth = depth;
  LimitOrderBook b;
  ts_t next = n ? ev[0].ts : 0;
  LevelView v;
  auto row = [&](ts_t ts) {
    s.ts.push_back(ts);
    for (int8_t sd : {BID, ASK})
      for (size_t l = 0; l < depth; ++l) {
        const bool ok = b.level_at(sd, l, v);
        s.px.push_back(ok ? v.price : 0);
        s.qty.push_back(ok ? v.qty : 0);
      }
  };
  for (size_t i = 0; i < n; ++i) {
    if (every > 0) while (ev[i].ts > next) { row(next); next += every; }
    b.apply(ev[i]);
    if (every <= 0 && (i + 1 == n || ev[i + 1].ts != ev[i].ts)) row(ev[i].ts);
  }
  return s;
}

FeatureSeries feature_series(const Event* ev, size_t n, const FeatureConfig& fc, px_t tick, ts_t t0, ts_t t1, ts_t every) {
  FeatureSeries s;
  LimitOrderBook b;
  FeatureEngine f(fc, tick);
  ts_t next = t0;
  for (size_t i = 0; i < n;) {
    const ts_t t = ev[i].ts;
    if (t > t1) break;
    // grid samples use the state strictly before t: no peeking at the event that triggers them
    if (every > 0) while (next < t) {
      if (b.two_sided()) {
        s.ts.push_back(next); s.mid.push_back(b.mid() / static_cast<double>(tick));
        s.x.insert(s.x.end(), f.values().begin(), f.values().end());
      }
      next += every;
    }
    for (; i < n && ev[i].ts == t; ++i) f.on_event(ev[i], b.apply(ev[i]));
    f.on_batch(t, b);
    if (every <= 0 && t >= t0 && b.two_sided()) {
      s.ts.push_back(t); s.mid.push_back(b.mid() / static_cast<double>(tick));
      s.x.insert(s.x.end(), f.values().begin(), f.values().end());
    }
  }
  return s;
}

// ------------------------------------------------------------------ Hawkes
double hawkes_loglik(const double* t, size_t n, double T, double mu, double a, double b, double* g) {
  // lambda_i = mu + a*A_i,  A_i = exp(-b dt)(1 + A_{i-1}),  dA/db via B_i
  double ll = -mu * T, A = 0, B = 0, gm = -T, ga = 0, gb = 0;
  for (size_t i = 0; i < n; ++i) {
    if (i) {
      const double dt = t[i] - t[i - 1], e = std::exp(-b * dt);
      B = e * (B - dt * (1 + A));  // B = dA/db
      A = e * (1 + A);
    }
    const double lam = mu + a * A;
    if (lam <= 0) return -INFINITY;
    ll += std::log(lam);
    const double c = std::exp(-b * (T - t[i]));
    ll -= a / b * (1 - c);
    gm += 1 / lam;
    ga += A / lam - (1 - c) / b;
    gb += a * B / lam + a / (b * b) * (1 - c) - a / b * (T - t[i]) * c;
  }
  if (g) { g[0] = gm; g[1] = ga; g[2] = gb; }
  return ll;
}

std::vector<double> hawkes_compensator(const double* t, size_t n, double mu, double a, double b) {
  std::vector<double> out;  // integrated intensity between events: Exp(1) under a correct model
  double A = 0;
  for (size_t i = 1; i < n; ++i) {
    const double dt = t[i] - t[i - 1], e = std::exp(-b * dt);
    out.push_back(mu * dt + a / b * (1 + A) * (1 - e));
    A = e * (1 + A);
  }
  return out;
}

std::vector<double> hawkes_simulate(double mu, double a, double b, double T, uint64_t seed) {
  Rng r(seed);
  std::vector<double> out;
  double t = 0, R = 0;
  while (true) {
    const double bound = mu + a * R, dt = r.exponential(bound);
    t += dt;
    if (t > T) return out;
    R *= std::exp(-b * dt);
    if (r.uniform() * bound <= mu + a * R) { out.push_back(t); R += 1; }
  }
}

double hawkes_row_loglik(const std::vector<const double*>& t, const std::vector<size_t>& n, size_t target, double T, double mu, double beta,
                         const double* alpha, double* grad) {
  const size_t D = t.size();
  std::vector<double> R(D, 0.0), Q(D, 0.0), g(D, 0.0);  // R = sum exp(-b dt), Q = -dR/db = sum dt exp(-b dt)
  std::vector<size_t> i(D, 0);
  double ll = -mu * T, gmu = -T, gb = 0, last = 0;
  for (size_t j = 0; j < D; ++j)
    for (size_t k = 0; k < n[j]; ++k) {
      const double d = T - t[j][k], e = std::exp(-beta * d);
      ll -= alpha[j] / beta * (1 - e);
      g[j] -= (1 - e) / beta;
      gb -= alpha[j] * (d * e / beta - (1 - e) / (beta * beta));
    }
  while (true) {
    double now = INFINITY;
    for (size_t j = 0; j < D; ++j) if (i[j] < n[j]) now = std::min(now, t[j][i[j]]);
    if (!std::isfinite(now)) break;
    const double dt = now - last, e = std::exp(-beta * dt);
    last = now;
    for (size_t j = 0; j < D; ++j) { Q[j] = e * (Q[j] + dt * R[j]); R[j] *= e; }
    if (i[target] < n[target] && t[target][i[target]] == now) {
      double lam = mu, dl = 0;
      for (size_t j = 0; j < D; ++j) { lam += alpha[j] * R[j]; dl -= alpha[j] * Q[j]; }
      lam = std::max(lam, 1e-300);
      ll += std::log(lam);
      gmu += 1 / lam;
      gb += dl / lam;
      for (size_t j = 0; j < D; ++j) g[j] += R[j] / lam;
    }
    for (size_t j = 0; j < D; ++j) while (i[j] < n[j] && t[j][i[j]] == now) { R[j] += 1; ++i[j]; }
  }
  grad[0] = gmu; grad[1] = gb;
  for (size_t j = 0; j < D; ++j) grad[2 + j] = g[j];
  return ll;
}

ExportedEvents export_events(const Event* ev, size_t n) {
  ExportedEvents o;
  o.kind.reserve(n); o.age.reserve(n); o.price.reserve(n); o.qty.reserve(n);
  LimitOrderBook book;
  std::unordered_map<oid_t, uint32_t> number;
  number.reserve(n / 2);
  for (size_t i = 0; i < n; ++i) {
    const Event& e = ev[i];
    const EvType type = static_cast<EvType>(e.type);
    const bool has_order = type == EvType::Cancel || type == EvType::Modify || type == EvType::Execute;
    const ApplyResult r = book.apply(e);
    const int8_t side = has_order && r.ok ? r.side : e.side;
    uint32_t age = 0;
    if (has_order && r.ok) age = o.orders - 1 - number.at(e.id);
    if (type == EvType::Add && r.ok) {
      number[e.id] = o.orders++;
      if (e.flags & F_BY_ID) {
        uint32_t place = 0;
        for (const Order& q : book.queue(e.side, e.price)) { if (q.id == e.id) break; ++place; }
        o.late_event.push_back(static_cast<uint32_t>(i));
        o.late_place.push_back(place);
      }
    }
    o.kind.push_back(static_cast<uint8_t>(e.type | (side == BID ? 8 : 0) | (e.flags & F_SNAPSHOT ? 16 : 0) | (e.flags & F_BY_ID ? 32 : 0) | (r.ok ? 64 : 0)));
    o.age.push_back(age);
    o.price.push_back(type == EvType::Add || type == EvType::Modify || type == EvType::Trade ? e.price : 0);
    o.qty.push_back(type == EvType::Cancel || type == EvType::Execute ? r.qty : e.qty);
  }
  return o;
}

std::vector<double> depth_grid(const Event* ev, size_t n, ts_t t0, ts_t t1, size_t cols, px_t px0, px_t bin, size_t rows) {
  if (t1 <= t0 || !cols || !rows || bin <= 0) throw std::invalid_argument("depth_grid: empty grid");
  std::vector<double> out(5 * cols * rows, 0.0);
  std::vector<double> size[2] = {std::vector<double>(rows, 0.0), std::vector<double>(rows, 0.0)};
  std::vector<double> since[2] = {std::vector<double>(rows, 0.0), std::vector<double>(rows, 0.0)};
  const double width = static_cast<double>(t1 - t0) / static_cast<double>(cols);
  auto row = [&](px_t p) { return p < px0 ? -1 : static_cast<int64_t>((p - px0) / bin) < static_cast<int64_t>(rows) ? static_cast<int64_t>((p - px0) / bin) : -1; };
  auto cell = [&](size_t layer, size_t c, size_t r) -> double& { return out[(layer * cols + c) * rows + r]; };
  size_t col = 0;
  auto settle = [&](int s, size_t r, double now) {  // book the time since the last change
    cell(static_cast<size_t>(s), col, r) += size[s][r] * (now - since[s][r]);
    since[s][r] = now;
  };
  auto advance = [&](double now) {
    while (col + 1 < cols && now >= width * static_cast<double>(col + 1)) {
      const double edge = width * static_cast<double>(col + 1);
      for (int s = 0; s < 2; ++s) for (size_t r = 0; r < rows; ++r) settle(s, r, edge);
      ++col;
    }
  };
  LimitOrderBook book;
  auto change = [&](int8_t side, px_t p, double q, double now, int layer) {
    const int64_t r = row(p);
    if (r < 0) return;
    if (now >= 0) settle(si(side), static_cast<size_t>(r), now);
    size[si(side)][static_cast<size_t>(r)] += q;
    if (layer >= 0 && now >= 0) cell(static_cast<size_t>(layer), col, static_cast<size_t>(r)) += std::fabs(q);
  };
  for (size_t i = 0; i < n && ev[i].ts < t1; ++i) {
    const Event& e = ev[i];
    const double now = e.ts < t0 ? -1.0 : static_cast<double>(e.ts - t0);
    if (now >= 0) advance(now);
    const bool counted = !(e.flags & (F_SYNTH | F_SNAPSHOT));
    const ApplyResult r = book.apply(e);
    if (!r.ok) continue;
    switch (static_cast<EvType>(e.type)) {
      case EvType::Add: change(e.side, e.price, static_cast<double>(e.qty), now, counted ? 2 : -1); break;
      case EvType::Cancel: change(r.side, r.price, -static_cast<double>(r.qty), now, counted ? 3 : -1); break;
      case EvType::Execute: change(r.side, r.price, -static_cast<double>(r.qty), now, 4); break;
      case EvType::Modify: {
        const bool same = e.price == r.price;
        const double d = static_cast<double>(e.qty - r.qty);
        if (same) change(r.side, r.price, d, now, counted ? (d < 0 ? 3 : 2) : -1);
        else { change(r.side, r.price, -static_cast<double>(r.qty), now, counted ? 3 : -1); if (e.qty > 0) change(r.side, e.price, static_cast<double>(e.qty), now, counted ? 2 : -1); }
        break;
      }
      case EvType::Trade: { const int64_t k = row(e.price); if (k >= 0 && now >= 0) cell(4, col, static_cast<size_t>(k)) += static_cast<double>(e.qty); break; }
      case EvType::Clear: for (int s = 0; s < 2; ++s) for (size_t k = 0; k < rows; ++k) { if (now >= 0) settle(s, k, now); size[s][k] = 0; } break;
    }
  }
  advance(static_cast<double>(t1 - t0));
  for (int s = 0; s < 2; ++s) for (size_t r = 0; r < rows; ++r) settle(s, r, static_cast<double>(t1 - t0));
  for (size_t k = 0; k < 2 * cols * rows; ++k) out[k] /= width;
  return out;
}

AuditCounts audit_events(const Event* ev, size_t n) {
  AuditCounts c;
  LimitOrderBook b;
  std::vector<oid_t> ids;  // sorted once, searched only for the few messages whose order is missing
  for (size_t i = 0; i < n; ++i) if (ev[i].type == static_cast<uint8_t>(EvType::Add) || ev[i].type == static_cast<uint8_t>(EvType::Modify)) ids.push_back(ev[i].id);
  std::sort(ids.begin(), ids.end());
  auto seen = [&](oid_t id) { return std::binary_search(ids.begin(), ids.end(), id); };
  for (size_t i = 0; i < n; ++i) {
    const Event& e = ev[i];
    const EvType t = static_cast<EvType>(e.type);
    if (i && e.ts < ev[i - 1].ts) ++c.backwards;
    if (t != EvType::Trade && t != EvType::Clear) {
      if (!e.id) ++c.zero_id;
      const Order* o = b.find(e.id);
      if (t == EvType::Add) { if (o) ++c.duplicate_add; }
      else if (!o) {
        const bool known = seen(e.id);
        ++(t == EvType::Cancel ? (known ? c.cancel_gone : c.cancel_never) : t == EvType::Modify ? (known ? c.modify_gone : c.modify_never) : (known ? c.execute_gone : c.execute_never));
      } else if (t != EvType::Modify) {
        if (e.side != o->side) ++c.wrong_side;
        if (e.price && e.price != o->price) ++c.wrong_price;
        if (e.qty > o->qty) ++(t == EvType::Cancel ? c.cancel_oversize : c.execute_oversize);
        LevelView best{};
        if (t == EvType::Execute && b.level_at(o->side, 0, best) && best.price != o->price) ++c.execute_behind_touch;
      }
    }
    b.apply(e);
  }
  return c;
}

}  // namespace ql
