#include <pybind11/functional.h>
#include <pybind11/numpy.h>
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>
#include "quantlob/itch.hpp"
#include "quantlob/live.hpp"
#include "quantlob/simulator.hpp"
#include "quantlob/tools.hpp"
#include <algorithm>
#include <limits>

namespace py = pybind11;
using namespace ql;

using EvArr = py::array_t<Event, py::array::c_style>;

template <class T>
static py::array_t<T> to_np(std::vector<T>&& v) {  // zero-copy: numpy owns the vector
  auto* p = new std::vector<T>(std::move(v));
  return py::array_t<T>(p->size(), p->data(), py::capsule(p, [](void* q) { delete static_cast<std::vector<T>*>(q); }));
}
template <class T>
static py::array_t<T> copy_np(const std::vector<T>& v) { return py::array_t<T>(v.size(), v.data()); }

// ---- dict -> config; unknown keys are an error so a typo cannot silently run defaults
class Reader {
  py::dict d_;
  std::string where_;
  py::set used_;

 public:
  Reader(const py::dict& d, std::string where) : d_(d), where_(std::move(where)) {}
  template <class T>
  Reader& operator()(const char* k, T& out) {
    if (d_.contains(k)) { out = d_[k].cast<T>(); used_.add(k); }
    return *this;
  }
  template <class F>
  Reader& sub(const char* k, F&& f) {
    if (d_.contains(k)) { f(d_[k].cast<py::dict>()); used_.add(k); }
    return *this;
  }
  void done() {
    for (auto it : d_)
      if (!used_.contains(it.first)) throw py::key_error("unknown " + where_ + " option: " + py::str(it.first).cast<std::string>());
  }
};

static int feat_index(const std::string& n) {
  for (int i = 0; i < F_COUNT; ++i) if (n == kFeatNames[i]) return i;
  throw py::key_error("unknown feature: " + n);
}

static FeatureConfig feature_cfg(const py::dict& d) {
  FeatureConfig c;
  Reader r(d, "features");
  r("windows", c.windows)("tau_fast_s", c.tau_fast_s)("tau_slow_s", c.tau_slow_s)("tau_vol_s", c.tau_vol_s);
  std::vector<std::array<double, 3>> h;
  r("hawkes", h).done();
  for (size_t i = 0; i < std::min<size_t>(4, h.size()); ++i) c.hawkes[i] = {h[i][0], h[i][1], h[i][2]};
  return c;
}

static Control control_of(const py::dict& d) {  // {at, op, side, price, qty, order}
  static const std::unordered_map<std::string, Op> OPS{{"stop", Op::Stop}, {"resume", Op::Resume}, {"flatten", Op::Flatten}, {"limit", Op::Limit}, {"market", Op::Market}, {"cancel", Op::Cancel}, {"watch", Op::Watch}};
  Control c;
  std::string op;
  Reader(d, "command")("at", c.at)("op", op)("side", c.side)("price", c.price)("qty", c.qty)("order", c.order).done();
  const auto it = OPS.find(op);
  if (it == OPS.end()) throw py::key_error("unknown command: " + op);
  c.op = static_cast<int>(it->second);
  return c;
}

static SimConfig sim_cfg(const py::dict& d) {
  SimConfig c;
  Reader r(d, "simulator");
  r("tick", c.tick)("price_scale", c.price_scale)("qty_scale", c.qty_scale)("t_start", c.t_start)("t_end", c.t_end)
   ("seed", c.seed)("equity_interval_ns", c.equity_interval_ns)("consumed_ttl_ns", c.consumed_ttl_ns)("tail_ns", c.tail_ns)
   ("fill_horizon_s", c.fill_horizon_s)("fill_coef", c.fill_coef)("keep_features", c.keep_features)("marks", c.marks);
  if (d.contains("controls")) for (auto x : d["controls"].cast<py::list>()) c.controls.push_back(control_of(x.cast<py::dict>()));
  py::list seen;
  r("controls", seen);
  r.sub("latency", [&](py::dict x) { Reader q(x, "latency"); auto& l = c.latency;
    q("feed_ns", l.feed_ns)("decision_ns", l.decision_ns)("network_ns", l.network_ns)("exchange_ns", l.exchange_ns)("jitter", l.jitter).done(); });
  r.sub("fees", [&](py::dict x) { Reader q(x, "fees"); auto& f = c.fees;
    q("maker_per_unit", f.maker_per_unit)("taker_per_unit", f.taker_per_unit)("maker_bps", f.maker_bps)("taker_bps", f.taker_bps)
     ("sell_bps", f.sell_bps)("sell_per_unit", f.sell_per_unit).done(); });
  r.sub("impact", [&](py::dict x) { Reader q(x, "impact"); auto& f = c.impact;
    q("eta", f.eta)("perm_frac", f.perm_frac)("horizon_s", f.horizon_s)("signal_kappa", f.signal_kappa).done(); });
  r.sub("queue", [&](py::dict x) { Reader q(x, "queue"); q("kind", c.queue.kind)("prob_power", c.queue.prob_power)("phi", c.queue.phi).done(); });
  r.sub("risk", [&](py::dict x) { Reader q(x, "risk"); auto& f = c.risk;
    q("max_pos", f.max_pos)("emergency_pos", f.emergency_pos)("max_loss", f.max_loss)("flatten_grace_ns", f.flatten_grace_ns)
     ("max_order", f.max_order)("max_notional", f.max_notional)("max_open", f.max_open)("max_quotes_s", f.max_quotes_s)("max_msgs_s", f.max_msgs_s).done(); });
  r.sub("features", [&](py::dict x) { c.feat = feature_cfg(x); });
  r.sub("strategy", [&](py::dict x) { Reader q(x, "strategy"); auto& s = c.strat;
    q("kind", s.kind)("quote_qty", s.quote_qty)("base_half_spread", s.base_half_spread)("gamma", s.gamma)("k", s.k)("A", s.A)
     ("horizon_s", s.horizon_s)("spread_mult", s.spread_mult)("inv_penalty", s.inv_penalty)("vol_coef", s.vol_coef)
     ("flow_coef", s.flow_coef)("alpha_cap", s.alpha_cap)("size_coef", s.size_coef)("inv_target_coef", s.inv_target_coef)
     ("inv_target_max", s.inv_target_max)("inv_target", s.inv_target)("hysteresis", s.hysteresis)("improve_ticks", s.improve_ticks)
     ("max_depth_ticks", s.max_depth_ticks)("min_requote_ns", s.min_requote_ns);
    q.sub("weights", [&](py::dict w) { for (auto it : w) s.w[feat_index(it.first.cast<std::string>())] = it.second.cast<double>(); });
    q.done(); });
  r.done();
  return c;
}

static std::shared_ptr<Strategy> py_strategy(py::function f, const StrategyConfig& sc) {
  // The callable gets a dict and returns (reservation, half_bid, half_ask[, bid_qty, ask_qty]) in ticks.
  auto fn = [f](const MarketView& m) {
    py::gil_scoped_acquire g;
    py::dict feats;
    for (int i = 0; i < F_COUNT; ++i) feats[kFeatNames[i]] = (*m.f)[i];
    py::dict v;
    v["ts"] = m.ts; v["bid"] = m.bid; v["ask"] = m.ask; v["bid_qty"] = m.bid_qty; v["ask_qty"] = m.ask_qty;
    v["mid"] = m.mid; v["position"] = m.position; v["features"] = feats;
    py::tuple t = f(v);
    Quote q;
    q.reservation = t[0].cast<double>(); q.half_bid = t[1].cast<double>(); q.half_ask = t[2].cast<double>();
    q.bid_qty = t.size() > 3 ? t[3].cast<qty_t>() : 0;
    q.ask_qty = t.size() > 4 ? t[4].cast<qty_t>() : q.bid_qty;
    return q;
  };
  return std::shared_ptr<Strategy>(new FunctionStrategy(fn, sc));
}

// The Hawkes recursion costs four exp() per batch. Update it only when the strategy reads it.
static bool reads_hawkes(const SimConfig& c) {
  for (int i = F_HBUY; i <= F_HIMB; ++i) if (c.strat.w[i] != 0) return true;
  return false;
}

static py::dict stats_dict(const SimStats& s) {
  py::dict d;
  d["events"] = s.events; d["batches"] = s.batches; d["decisions"] = s.decisions; d["orders"] = s.orders;
  d["cancels"] = s.cancels; d["rejects"] = s.rejects; d["late_cancels"] = s.late_cancels; d["reduces"] = s.reduces;
  d["taker_orders"] = s.taker_orders; d["unknown_ids"] = s.unknown_ids; d["final_risk_state"] = s.final_risk_state;
  return d;
}

static py::list levels(const LimitOrderBook& b, int8_t side, size_t n) {
  py::list l;
  for (auto& v : b.depth(side, n)) l.append(py::make_tuple(v.price, v.qty, v.count));
  return l;
}

template <class Sim>
static py::dict result_dict(Sim& sim, const std::vector<int64_t>& horizons) {
  std::vector<double> mk;
  { py::gil_scoped_release g; sim.run(); mk = sim.mids_after_fills(horizons); }
  py::dict d;
  d["stats"] = stats_dict(sim.stats);
  const py::ssize_t nf = static_cast<py::ssize_t>(sim.fills.size());
  d["orders"] = to_np(std::move(sim.orders)); d["fills"] = to_np(std::move(sim.fills)); d["equity"] = to_np(std::move(sim.equity));
  const py::ssize_t ns = static_cast<py::ssize_t>(sim.shrinks.size() / 3);
  d["shrinks"] = to_np(std::move(sim.shrinks)).reshape({ns, py::ssize_t{3}});
  d["mids_after"] = to_np(std::move(mk)).reshape({nf, static_cast<py::ssize_t>(horizons.size())});
  if (!sim.order_features.empty()) {
    const py::ssize_t no = static_cast<py::ssize_t>(sim.order_features.size() / F_COUNT);
    d["order_features"] = to_np(std::move(sim.order_features)).reshape({no, static_cast<py::ssize_t>(F_COUNT)});
  }
  if (!sim.at_marks.empty()) {
    py::array_t<double> a({static_cast<py::ssize_t>(sim.at_marks.size()), py::ssize_t{3}});
    std::memcpy(a.mutable_data(), sim.at_marks.data(), sim.at_marks.size() * sizeof(sim.at_marks[0]));
    d["at_marks"] = a;
  }
  return d;
}

// Event-level replay. Keeps the numpy buffer alive while the simulator points into it, and a copy of the
// whole simulator every `every` events: seeking restores the nearest earlier copy and replays from there.
struct Session {
  EvArr ev;
  std::unique_ptr<Simulator> sim;
  size_t every;
  std::vector<std::unique_ptr<Simulator>> saved;  // saved[k] stands at event k * every

  Session(EvArr e, const py::dict& cfg, size_t every_) : ev(std::move(e)), every(every_) {
    const SimConfig c = sim_cfg(cfg);
    sim = std::make_unique<Simulator>(ev.data(), size(), c, LimitOrderBook(), FeatureEngine(c.feat, c.tick));
    if (every) saved.push_back(std::make_unique<Simulator>(*sim));
  }
  size_t size() const { return static_cast<size_t>(ev.size()); }
  size_t at() const { return sim->position_in_stream(); }
  bool one() {
    const bool more = sim->step_event();
    if (every && at() == saved.size() * every) saved.push_back(std::make_unique<Simulator>(*sim));
    return more;
  }
  size_t step(size_t n) { const size_t from = at(); while (at() - from < n && one()) {} return at() - from; }
  void go(size_t i) {  // state after the first i events
    i = std::min(i, size());
    if (every) {
      const size_t k = std::min(i / every, saved.size() - 1);
      if (i < at() || k * every > at()) sim = std::make_unique<Simulator>(*saved[k]);
    } else if (i < at()) {
      throw std::invalid_argument("this session was opened without checkpoints and cannot go back");
    }
    if (i > at()) step(i - at());
  }
  size_t index_after(ts_t t) const {  // number of events stamped <= t
    return static_cast<size_t>(std::upper_bound(ev.data(), ev.data() + ev.size(), t, [](ts_t x, const Event& e) { return x < e.ts; }) - ev.data());
  }
};

template <class T>
static py::array_t<T> tail_np(const std::vector<T>& v, size_t from) {
  from = std::min(from, v.size());
  return py::array_t<T>(static_cast<py::ssize_t>(v.size() - from), v.data() + from);
}

static py::dict state_dict(const Simulator& x, size_t depth) {
  py::dict d;
  d["i"] = x.position_in_stream(); d["ts"] = x.now();
  d["bids"] = levels(x.book(), BID, depth); d["asks"] = levels(x.book(), ASK, depth);
  py::list mine;
  for (int8_t sd : {BID, ASK}) for (const VOrder& v : x.ours(sd))
    mine.append(py::make_tuple(static_cast<int>(sd), v.price, v.rem, v.q.ahead, v.q.behind, v.rec));
  d["ours"] = mine; d["pos"] = x.position(); d["cash"] = x.cash(); d["fees"] = x.fees(); d["impact"] = x.impact();
  d["reservation"] = x.last_quote().reservation; d["alpha"] = x.last_quote().alpha;
  d["n_fills"] = x.fills.size();
  py::dict f; for (int i = 0; i < F_COUNT; ++i) f[kFeatNames[i]] = x.features()[i];
  d["features"] = f;
  return d;
}

// A run on events that are still arriving. Same simulator, same configuration, same results as `simulate` on the recorded
// stream; only the events come in pieces.
struct Live {
  std::unique_ptr<Simulator> sim;
  EvArr chunk;  // kept alive while the simulator reads from it
  bool over = false;

  Live(const py::dict& cfg, py::object strategy) {
    SimConfig c = sim_cfg(cfg);
    std::shared_ptr<Strategy> st = strategy.is_none() ? nullptr : py_strategy(strategy.cast<py::function>(), c.strat);
    sim = std::make_unique<Simulator>(nullptr, 0, c, LimitOrderBook(), FeatureEngine(c.feat, c.tick), st);
  }
  Live(EvArr c, const Simulator& x, bool o) : sim(std::make_unique<Simulator>(x)), chunk(std::move(c)), over(o) {}
  void feed(EvArr e) {
    if (over) throw std::invalid_argument("this session has ended");
    const size_t n = static_cast<size_t>(e.size());
    if (n == 0) return;
    if (e.data()[0].ts <= sim->now() && sim->now() > 0) throw std::invalid_argument("a chunk has to start later than the last event");
    chunk = std::move(e);
    py::gil_scoped_release g;
    sim->feed(chunk.data(), n);
    while (sim->step_event()) {}
  }
};

static py::dict rows_dict(LiveRows&& o) {
  py::dict d;
  const py::ssize_t n = static_cast<py::ssize_t>(o.at.size()), k = static_cast<py::ssize_t>(2 * LiveMarket::LEVELS);
#define PUT(f) d[#f] = to_np(std::move(o.f))
  PUT(kind); PUT(order); PUT(price); PUT(qty); PUT(ts); PUT(bid); PUT(ask); PUT(bid_qty); PUT(ask_qty); PUT(bid5); PUT(ask5); PUT(ofi); PUT(state); PUT(at);
#undef PUT
  d["px"] = to_np(std::move(o.px)).reshape({n, k}); d["sz"] = to_np(std::move(o.sz)).reshape({n, k});
  d["x"] = to_np(std::move(o.x)).reshape({n, static_cast<py::ssize_t>(F_COUNT)});
  return d;
}

PYBIND11_MODULE(_core, m) {
  m.doc() = "QUANTLOB C++ engine";
  PYBIND11_NUMPY_DTYPE(Event, ts, id, price, qty, type, side, flags, pad);
  PYBIND11_NUMPY_DTYPE(Command, ts, id, price, qty, kind, side, pad0, pad1);
  PYBIND11_NUMPY_DTYPE(OrderRec, ts_decision, ts_send, ts_arrive, ts_end, ts_first_fill, price, qty, filled, ahead0, ahead_end,
                       behind_end, executed_ahead, cancelled_ahead, mid_decision, mid_arrive, reservation, half_spread, alpha, sigma,
                       imb1, micro_dev, spread, p_fill, eta_fill_s, pos_known, side, aggressive, status, joined_touch, manual);
  PYBIND11_NUMPY_DTYPE(FillRec, ts, order, price, qty, mid_pre, mid_post, fee, impact, pos_after, ahead0, spread, imb1, sigma, vrate,
                       depth1, ret_slow, age_ns, side, maker, reason, pad0, pad1);
  PYBIND11_NUMPY_DTYPE(EquityRec, ts, mid, pos, cash, fees, impact, reservation, alpha, sigma, best_bid, best_ask, our_bid, our_ask);
  m.attr("event_dtype") = py::dtype::of<Event>();
  m.attr("command_dtype") = py::dtype::of<Command>();
  py::list fn;
  for (auto* s : kFeatNames) fn.append(s);
  m.attr("feature_names") = fn;

  py::class_<LimitOrderBook>(m, "OrderBook")
      .def(py::init<>())
      .def("add", &LimitOrderBook::add, py::arg("id"), py::arg("side"), py::arg("price"), py::arg("qty"), py::arg("by_id") = false)
      .def("reduce", [](LimitOrderBook& b, oid_t id, qty_t q) { auto r = b.reduce(id, q); return py::make_tuple(r.ok, r.at_head, r.price, r.qty); },
           py::arg("id"), py::arg("qty") = 0)
      .def("modify", &LimitOrderBook::modify)
      .def("apply", [](LimitOrderBook& b, const EvArr& e) { size_t bad = 0; for (py::ssize_t i = 0; i < e.size(); ++i) bad += !b.apply(e.data()[i]).ok; return bad; })
      .def("best", [](const LimitOrderBook& b, int s) { return py::make_tuple(b.best(s), b.best_qty(s)); })
      .def("level_qty", &LimitOrderBook::level_qty)
      .def("depth", [](const LimitOrderBook& b, int s, size_t n) { return levels(b, s, n); })
      .def("queue", [](const LimitOrderBook& b, int s, px_t p) { py::list l; for (auto& o : b.queue(s, p)) l.append(py::make_tuple(o.id, o.qty)); return l; })
      .def("qty_ahead", &LimitOrderBook::qty_ahead)
      .def("mid", &LimitOrderBook::mid).def("spread", &LimitOrderBook::spread)
      .def("n_orders", &LimitOrderBook::n_orders).def("n_levels", &LimitOrderBook::n_levels)
      .def("validate", &LimitOrderBook::validate).def("clear", &LimitOrderBook::clear);

  py::class_<MatchingEngine>(m, "MatchingEngine")
      .def(py::init<>())
      .def("submit", [](MatchingEngine& e, ts_t ts, oid_t id, int side, const std::string& type, px_t px, qty_t q) {
             static const std::unordered_map<std::string, OrdType> T{{"limit", OrdType::Limit}, {"market", OrdType::Market}, {"ioc", OrdType::IOC}, {"post_only", OrdType::PostOnly}, {"fok", OrdType::FOK}};
             auto r = e.submit(ts, id, static_cast<int8_t>(side), T.at(type), px, q);
             return py::make_tuple(r.accepted, r.filled, r.resting, r.notional); })
      .def("cancel", &MatchingEngine::cancel).def("modify", &MatchingEngine::modify)
      .def_property_readonly("book", [](MatchingEngine& e) -> LimitOrderBook& { return e.book; }, py::return_value_policy::reference_internal)
      .def("tape", [](const MatchingEngine& e) { return copy_np(e.tape); });

  m.def("simulate", [](EvArr ev, const py::dict& cfg, const std::vector<int64_t>& horizons, py::object strategy) {
    SimConfig c = sim_cfg(cfg);
    std::shared_ptr<Strategy> st = strategy.is_none() ? nullptr : py_strategy(strategy.cast<py::function>(), c.strat);
    c.feat.use_hawkes = st != nullptr || reads_hawkes(c) || c.keep_features;
    Simulator sim = make_simulator(ev.data(), static_cast<size_t>(ev.size()), c, st);
    return result_dict(sim, horizons);
  }, py::arg("events"), py::arg("config"), py::arg("horizons_ns"), py::arg("strategy") = py::none());

  py::class_<MarketTape, std::shared_ptr<MarketTape>>(m, "MarketTape", "Recorded market compiled once and shared by many simulations")
      .def(py::init([](const EvArr& ev, const py::dict& features, px_t tick, const std::vector<std::string>& keep) {
             const FeatureConfig fc = feature_cfg(features);
             std::vector<int> cols;
             for (const auto& k : keep) cols.push_back(feat_index(k));
             py::gil_scoped_release g;
             return std::make_shared<MarketTape>(ev.data(), static_cast<size_t>(ev.size()), tick, fc, cols); }),
           py::arg("events"), py::arg("features"), py::arg("tick"), py::arg("keep") = std::vector<std::string>(kFeatNames.begin(), kFeatNames.end()))
      .def("simulate", [](std::shared_ptr<MarketTape> t, const py::dict& cfg, const std::vector<int64_t>& horizons) {
             TapeSimulator sim = make_simulator(*t, sim_cfg(cfg));
             return result_dict(sim, horizons); }, py::arg("config"), py::arg("horizons_ns"))
      .def("features", [](const MarketTape& t) {  // (batch end time, one row of features per batch)
             std::vector<int64_t> ts; ts.reserve(t.batches);
             for (size_t i = 0; i < t.rec.size(); ++i) if (i + 1 == t.rec.size() || t.rec[i + 1].ts != t.rec[i].ts) ts.push_back(t.rec[i].ts);
             py::array_t<double> x({static_cast<py::ssize_t>(t.batches), static_cast<py::ssize_t>(F_COUNT)});
             double* p = x.mutable_data();
             for (size_t b = 0; b < t.batches; ++b) for (int f = 0; f < F_COUNT; ++f) *p++ = t.has(f) ? t.feat[f][b] : std::numeric_limits<double>::quiet_NaN();
             return py::make_tuple(to_np(std::move(ts)), x); })
      .def_property_readonly("batches", [](const MarketTape& t) { return t.batches; })
      .def_property_readonly("events", [](const MarketTape& t) { return t.rec.size(); })
      .def_property_readonly("bytes", &MarketTape::bytes);

  py::class_<Session>(m, "ReplaySession")
      .def(py::init<EvArr, const py::dict&, size_t>(), py::arg("events"), py::arg("config"), py::arg("checkpoint_every") = 0)
      // `step` and `seek` return the number of events actually processed: 0 means the replay is over.
      .def("step", &Session::step)
      .def("seek", [](Session& s, ts_t t) { const size_t to = s.index_after(t), from = s.at(); if (to <= from && !s.every) return size_t{0}; s.go(to); return s.at() > from ? s.at() - from : size_t{0}; })
      .def("go", &Session::go, py::arg("event"))
      .def_property_readonly("checkpoints", [](const Session& s) { return s.saved.size(); })
      .def("state", [](const Session& s, size_t depth) { return state_dict(*s.sim, depth); }, py::arg("depth") = 10)
      .def("fills", [](const Session& s) { return copy_np(s.sim->fills); })
      .def("orders", [](const Session& s) { return copy_np(s.sim->orders); });

  py::class_<Live>(m, "LiveSession", "One strategy on events that are still arriving")
      .def(py::init<const py::dict&, py::object>(), py::arg("config"), py::arg("strategy") = py::none())
      .def("feed", &Live::feed, "Process a chunk of whole batches")
      .def("idle", [](Live& s, ts_t t) { if (!s.over) s.sim->idle(t); }, "Every market event stamped before t has been fed")
      .def("control", [](Live& s, const py::dict& c) { s.sim->control(control_of(c)); })
      .def("finish", [](Live& s) { s.sim->finish(); s.over = true; })
      .def("copy", [](const Live& s) { auto c = std::make_unique<Live>(s.chunk, *s.sim, s.over); return c; })
      .def("state", [](const Live& s, size_t depth) {
             const Simulator& x = *s.sim;
             py::dict d = state_dict(x, depth);
             d["known_pos"] = x.known_position(); d["mid"] = x.mid_ticks(); d["risk_state"] = static_cast<int>(x.risk_state()); d["stopped"] = x.stopped(); d["watching"] = x.watching();
             py::list look; for (int8_t sd : {BID, ASK}) for (const VOrder& v : x.ours(sd)) { const auto [p, eta] = x.outlook(v); look.append(py::make_tuple(p, eta, v.q.initial_ahead, v.q.executed_ahead, v.q.cancelled_ahead)); }
             d["outlook"] = look; d["open"] = x.open_orders();
             d["n_orders"] = x.orders.size(); d["n_equity"] = x.equity.size(); d["stats"] = stats_dict(x.stats); d["held_back"] = x.stats.held_back;
             const Quote& q = x.last_quote();
             d["quote"] = py::make_tuple(q.bid, q.ask, q.bid_qty, q.ask_qty, q.half_bid, q.half_ask, q.raw_bid, q.raw_ask);
             d["exec_rate"] = py::make_tuple(x.features().exec_rate(BID), x.features().exec_rate(ASK)); d["avg_trade"] = x.features().avg_trade(); d["book_orders"] = x.book().n_orders();
             return d; }, py::arg("depth") = 10)
      .def("orders", [](const Live& s, size_t from) { return tail_np(s.sim->orders, from); }, py::arg("start") = 0)
      .def("orders_at", [](const Live& s, const std::vector<size_t>& idx) { std::vector<OrderRec> v; v.reserve(idx.size()); for (size_t i : idx) v.push_back(s.sim->orders.at(i)); return to_np(std::move(v)); })
      .def("fills", [](const Live& s, size_t from) { return tail_np(s.sim->fills, from); }, py::arg("start") = 0)
      .def("equity", [](const Live& s, size_t from) { return tail_np(s.sim->equity, from); }, py::arg("start") = 0)
      .def("shrinks", [](const Live& s, size_t from) { auto a = tail_np(s.sim->shrinks, 3 * from); return a.reshape({static_cast<py::ssize_t>(a.size() / 3), py::ssize_t{3}}); }, py::arg("start") = 0)
      .def("order_features", [](const Live& s, size_t from) { auto a = tail_np(s.sim->order_features, F_COUNT * from); return a.reshape({static_cast<py::ssize_t>(a.size() / F_COUNT), static_cast<py::ssize_t>(F_COUNT)}); }, py::arg("start") = 0)
      .def("mids_after", [](const Live& s, const std::vector<int64_t>& h) { auto v = s.sim->mids_after_fills(h); const py::ssize_t n = static_cast<py::ssize_t>(s.sim->fills.size()); return to_np(std::move(v)).reshape({n, static_cast<py::ssize_t>(h.size())}); });

  py::class_<LiveMarket>(m, "LiveMarket", "Book, features and one-second samples of a market that is still running")
      .def(py::init([](const py::dict& features, px_t tick, ts_t every) { return std::make_unique<LiveMarket>(feature_cfg(features), tick, every); }), py::arg("features"), py::arg("tick"), py::arg("every_ns") = 1'000'000'000)
      .def("feed", [](LiveMarket& s, const EvArr& e) { LiveRows o; { py::gil_scoped_release g; s.feed(e.data(), static_cast<size_t>(e.size()), o); } return rows_dict(std::move(o)); })
      .def("idle", [](LiveMarket& s, ts_t t) { LiveRows o; s.idle(t, o); return rows_dict(std::move(o)); })
      .def("depth", [](const LiveMarket& s, int side, size_t n) { return levels(s.book(), static_cast<int8_t>(side), n); })
      .def("queue", [](const LiveMarket& s, int side, px_t p) { py::list l; for (auto& o : s.book().queue(static_cast<int8_t>(side), p)) l.append(py::make_tuple(o.id, o.qty)); return l; })
      .def("numbers", [](const LiveMarket& s, py::array_t<oid_t, py::array::c_style | py::array::forcecast> ids) { std::vector<uint32_t> v; v.reserve(static_cast<size_t>(ids.size())); for (py::ssize_t i = 0; i < ids.size(); ++i) v.push_back(s.number(ids.data()[i])); return to_np(std::move(v)); })
      .def("features", [](const LiveMarket& s) { py::dict f; for (int i = 0; i < F_COUNT; ++i) f[kFeatNames[i]] = s.features()[i]; return f; })
      .def("validate", [](const LiveMarket& s) { return s.book().validate(); })
      .def_property_readonly("orders_seen", &LiveMarket::orders_seen).def_property_readonly("ts", &LiveMarket::now)
      .def_property_readonly("n_orders", [](const LiveMarket& s) { return s.book().n_orders(); });

  m.def("run_probes", [](EvArr ev, std::vector<int64_t> ts, std::vector<int8_t> side, std::vector<int64_t> price, std::vector<int64_t> qty,
                         int64_t horizon_ns, px_t tick, int kind, double prob_power, double phi, uint64_t seed, std::vector<double> place, bool shared) {
    ProbeOut o;
    { py::gil_scoped_release g; o = run_probes(ev.data(), static_cast<size_t>(ev.size()), ts, side, price, qty, horizon_ns, tick, {kind, prob_power, phi}, seed, place, shared); }
    py::dict d;
#define PUT(x) d[#x] = to_np(std::move(o.x))
    PUT(ts_first); PUT(ts_full); PUT(price); PUT(filled); PUT(ahead0); PUT(exec_ahead); PUT(cancel_ahead); PUT(mid0); PUT(mid_fill);
    PUT(reason); PUT(imb1); PUT(spread); PUT(sigma); PUT(vrate); PUT(exec_rate); PUT(avg_trade);
#undef PUT
    return d;
  }, py::arg("events"), py::arg("ts"), py::arg("side"), py::arg("price"), py::arg("qty"), py::arg("horizon_ns"), py::arg("tick"),
     py::arg("kind") = 0, py::arg("prob_power") = 1.0, py::arg("phi") = 1.0, py::arg("seed") = 1, py::arg("place") = std::vector<double>{}, py::arg("shared") = false);

  m.def("normalize_lobster", [](const std::string& a, const std::string& b, bool rec) {
    NormStats s; std::vector<Event> e;
    { py::gil_scoped_release g; e = normalize_lobster(a, b, rec, s); }
    py::dict d;
    d["messages"] = s.messages; d["unknown_id"] = s.unknown_id; d["unresolved"] = s.unresolved; d["halts"] = s.halts; d["forced"] = s.forced;
    d["rows_checked"] = s.rows_checked; d["rows_touch_ok"] = s.rows_touch_ok; d["synth_adds"] = s.synth_adds; d["synth_cancels"] = s.synth_cancels;
    d["fixes_by_level"] = std::vector<uint64_t>(s.fixes_by_level, s.fixes_by_level + 10);
    d["exec_total"] = s.exec_total; d["exec_at_head"] = s.exec_at_head;
    return py::make_tuple(to_np(std::move(e)), d);
  }, py::arg("message_path"), py::arg("orderbook_path"), py::arg("reconcile") = true);

  py::class_<ItchParser>(m, "ItchParser")
      .def(py::init<const std::vector<std::string>&, ts_t, ts_t>(), py::arg("symbols"), py::arg("midnight"), py::arg("end"))
      .def("feed", [](ItchParser& p, py::buffer b) { const auto i = b.request(); py::gil_scoped_release g; p.feed(static_cast<const uint8_t*>(i.ptr), static_cast<size_t>(i.size * i.itemsize)); })
      .def_property_readonly("messages", &ItchParser::messages)
      .def_property_readonly("left_over", &ItchParser::left_over)
      .def_property_readonly("system", &ItchParser::system)
      // events and counters of one stock; its memory is handed over
      .def("take", [](ItchParser& p, const std::string& symbol) {
        for (auto& s : p.stocks()) if (s.symbol == symbol) {
          const ItchStats& c = s.stats; py::dict d;
#define PUT(x) d[#x] = c.x
          PUT(adds); PUT(executions); PUT(cancels); PUT(replaces); PUT(hidden_trades); PUT(duplicate_adds); PUT(orphan_executions); PUT(orphan_cancels); PUT(orphan_replaces);
          PUT(oversize_executions); PUT(oversize_cancels); PUT(cross_executions); PUT(other_price_executions); PUT(inferred_at_mid); PUT(backwards); PUT(cross_volume); PUT(halts);
#undef PUT
          d["listed"] = s.seen; d["round_lot"] = s.round_lot; d["book_state"] = s.book.validate();
          return py::make_tuple(to_np(std::move(s.events)), d);
        }
        throw py::key_error("stock not requested: " + symbol);
      });
  struct Index { EvArr ev; std::unique_ptr<EventIndex> x; };  // keeps the array alive
  py::class_<Index>(m, "EventIndex", "Cuts any time window out of a long recording without replaying it from the start")
      .def(py::init([](EvArr e, size_t every) {
             auto s = std::make_unique<Index>();
             s->ev = std::move(e);
             const Event* p = s->ev.data();
             const size_t n = static_cast<size_t>(s->ev.size());
             { py::gil_scoped_release g; s->x = std::make_unique<EventIndex>(p, n, std::max<size_t>(1, every)); }
             return s; }), py::arg("events"), py::arg("every") = size_t{250'000})
      .def("slice", [](const Index& s, ts_t a, ts_t b) { std::vector<Event> v; { py::gil_scoped_release g; v = s.x->slice(a, b); } return to_np(std::move(v)); })
      .def("before", [](const Index& s, ts_t t) { return s.x->before(t); }, "Number of events stamped before t")
      .def_property_readonly("marks", [](const Index& s) { return s.x->marks(); });

  m.def("slice_events", [](EvArr e, ts_t a, ts_t b) { return to_np(slice_events(e.data(), static_cast<size_t>(e.size()), a, b)); });

  m.def("generate_flow", [](const py::dict& d) {
    SynthParams p;
    Reader(d, "synthetic")("seed", p.seed)("n", p.n)("tick", p.tick)("start_price", p.start_price)("limit_rate", p.limit_rate)
      ("cancel_rate", p.cancel_rate)("mo_mu", p.mo_mu)("mo_alpha", p.mo_alpha)("mo_beta", p.mo_beta)("informed", p.informed)
      ("value_vol", p.value_vol)("depth_decay", p.depth_decay)("lot", p.lot)("max_lots", p.max_lots)("marketable", p.marketable)
      ("modify_share", p.modify_share)("start_ts", p.start_ts).done();
    return to_np(generate_flow(p));
  });
  m.def("run_commands", [](py::array_t<Command, py::array::c_style> c, py::object probe) {
    std::vector<Command> v(c.data(), c.data() + c.size());
    RealProbe p{}; ProbeFill f;
    const bool have = !probe.is_none();
    if (have) { auto t = probe.cast<std::tuple<ts_t, int, px_t, qty_t>>(); p = {std::get<0>(t), static_cast<int8_t>(std::get<1>(t)), std::get<2>(t), std::get<3>(t)}; }
    auto tape = run_commands(v, have ? &p : nullptr, have ? &f : nullptr);
    return py::make_tuple(to_np(std::move(tape)), py::make_tuple(f.placed, f.first, f.full, f.filled));
  }, py::arg("commands"), py::arg("probe") = py::none());

  m.def("order_outcomes", [](EvArr e, ts_t a, ts_t b) {
    auto o = order_outcomes(e.data(), static_cast<size_t>(e.size()), a, b);
    py::dict d;
#define PUT(x) d[#x] = to_np(std::move(o.x))
    PUT(ts); PUT(ts_end); PUT(ts_exec); PUT(price); PUT(qty); PUT(executed); PUT(ahead); PUT(side);
#undef PUT
    return d;
  });
  m.def("book_series", [](EvArr e, size_t depth, ts_t every) {
    auto s = book_series(e.data(), static_cast<size_t>(e.size()), depth, every);
    const py::ssize_t n = static_cast<py::ssize_t>(s.ts.size()), k = static_cast<py::ssize_t>(2 * depth);
    return py::make_tuple(to_np(std::move(s.ts)), to_np(std::move(s.px)).reshape({n, k}), to_np(std::move(s.qty)).reshape({n, k}));
  }, py::arg("events"), py::arg("depth") = 10, py::arg("every_ns") = 0);
  m.def("feature_series", [](EvArr e, const py::dict& fc, px_t tick, ts_t a, ts_t b, ts_t every) {
    auto s = feature_series(e.data(), static_cast<size_t>(e.size()), feature_cfg(fc), tick, a, b, every);
    const py::ssize_t n = static_cast<py::ssize_t>(s.ts.size());
    return py::make_tuple(to_np(std::move(s.ts)), to_np(std::move(s.mid)), to_np(std::move(s.x)).reshape({n, static_cast<py::ssize_t>(F_COUNT)}));
  }, py::arg("events"), py::arg("features"), py::arg("tick"), py::arg("t0"), py::arg("t1"), py::arg("every_ns") = 0);
  m.def("export_events", [](EvArr e) {
    ExportedEvents x;
    { py::gil_scoped_release g; x = export_events(e.data(), static_cast<size_t>(e.size())); }
    py::dict d;
    d["orders"] = x.orders;
#define PUT(f) d[#f] = to_np(std::move(x.f))
    PUT(kind); PUT(age); PUT(price); PUT(qty); PUT(late_event); PUT(late_place);
#undef PUT
    return d;
  });
  m.def("audit_events", [](EvArr e) {
    AuditCounts c;
    { py::gil_scoped_release g; c = audit_events(e.data(), static_cast<size_t>(e.size())); }
    py::dict d;
#define PUT(x) d[#x] = c.x
    PUT(cancel_never); PUT(cancel_gone); PUT(modify_never); PUT(modify_gone); PUT(execute_never); PUT(execute_gone); PUT(cancel_oversize); PUT(execute_oversize);
    PUT(execute_behind_touch); PUT(duplicate_add); PUT(zero_id); PUT(backwards); PUT(wrong_side); PUT(wrong_price);
#undef PUT
    return d;
  });
  m.def("depth_grid", [](EvArr e, ts_t t0, ts_t t1, size_t cols, px_t px0, px_t bin, size_t rows) {
    std::vector<double> x;
    { py::gil_scoped_release g; x = depth_grid(e.data(), static_cast<size_t>(e.size()), t0, t1, cols, px0, bin, rows); }
    return to_np(std::move(x)).reshape({py::ssize_t{5}, static_cast<py::ssize_t>(cols), static_cast<py::ssize_t>(rows)});
  }, py::arg("events"), py::arg("t0"), py::arg("t1"), py::arg("cols"), py::arg("px0"), py::arg("bin"), py::arg("rows"));
  using DArr = py::array_t<double, py::array::c_style | py::array::forcecast>;
  m.def("hawkes_row_loglik", [](const std::vector<DArr>& t, size_t target, double T, double mu, double beta, const std::vector<double>& alpha) {
    if (alpha.size() != t.size() || target >= t.size()) throw std::invalid_argument("one alpha per stream");
    std::vector<const double*> p; std::vector<size_t> n;
    for (const auto& a : t) { p.push_back(a.data()); n.push_back(static_cast<size_t>(a.size())); }
    std::vector<double> g(2 + t.size());
    double l;
    { py::gil_scoped_release nogil; l = hawkes_row_loglik(p, n, target, T, mu, beta, alpha.data(), g.data()); }
    return py::make_tuple(l, g); });
  m.def("hawkes_loglik", [](DArr t, double T, double mu, double a, double b) {
    double g[3]; const double l = hawkes_loglik(t.data(), static_cast<size_t>(t.size()), T, mu, a, b, g);
    return py::make_tuple(l, py::make_tuple(g[0], g[1], g[2])); });
  m.def("hawkes_compensator", [](DArr t, double mu, double a, double b) { return to_np(hawkes_compensator(t.data(), static_cast<size_t>(t.size()), mu, a, b)); });
  m.def("hawkes_simulate", [](double mu, double a, double b, double T, uint64_t seed) { return to_np(hawkes_simulate(mu, a, b, T, seed)); });
}
