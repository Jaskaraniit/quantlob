#include "quantlob/simulator.hpp"
#include <algorithm>
#include <cmath>
#include <limits>
#include <tuple>
#include <type_traits>

namespace ql {

static constexpr double NaN = std::numeric_limits<double>::quiet_NaN();

#define TPL template <class Rec, class Book, class Feat>
#define SIM SimulatorT<Rec, Book, Feat>
TPL SIM::SimulatorT(const Rec* ev, size_t n, const SimConfig& c, Book book, Feat feat, std::shared_ptr<Strategy> strat)
    : ev_(ev), n_(n), c_(c), book_(std::move(book)), feat_(std::move(feat)), qm_(c.queue), lat_(c.latency), risk_(c.risk),
      strat_(strat ? std::move(strat) : std::make_shared<QuotingStrategy>(c.strat)),
      rng_lat_(c.seed * 2 + 1), rng_q_(c.seed * 2 + 2) {
  watch_loss_ = c.risk.max_loss > 0;
  builtin_ = dynamic_cast<const QuotingStrategy*>(strat_.get());
  if (c.tick <= 0) throw std::invalid_argument("tick must be positive");
  if (c.t_end < c.t_start) throw std::invalid_argument("t_end before t_start");
  if (c.strat.quote_qty <= 0) throw std::invalid_argument("quote_qty must be positive");
  next_eq_ = c.t_start;
  limits_ = c.risk.limits();
  rates_ = c.risk.rates();
  for (const Control& x : c.controls) control(x);
  if (!c.marks.empty()) due_ = std::min(due_, c.marks[0] - 1);
}

// ------------------------------------------------------------------ main loop
TPL bool SIM::step_event() {
  if (i_ >= n_ || done_) return false;
  const Rec& e = ev_[i_];
  if (!in_batch_) { begin_batch(e.ts); in_batch_ = true; }
  now_ = e.ts;
  if constexpr (std::is_same_v<Book, TapeBook>) {
    const EvType type = static_cast<EvType>(e.type);
    if ((type == EvType::Add || type == EvType::Cancel) && !concerns_us(e, e.rside, book_.price_of(e), ours_)) {
      if (!e.ok) ++stats.unknown_ids;
      book_.apply_quiet(e);
      return advance(e.ts);
    }
  }
  const ApplyResult r = overlay_apply(e, book_, qm_, rng_q_, ours_, true, [&](VOrder& o, qty_t q, FillReason why) {
    record_fill(o.rec, q, static_cast<double>(o.price) / static_cast<double>(c_.tick), true, why, 0, e.ts, o.q.initial_ahead);
    if (o.rem == 0) close_order(o.rec, S_FILLED, &o, e.ts);
  });
  if (!r.ok) ++stats.unknown_ids;
  feat_.on_event(e, r);
  return advance(e.ts);
}

TPL inline bool SIM::advance(ts_t ts) {
  ++stats.events;
  ++i_;
  if (i_ >= n_ || ev_[i_].ts != ts) { end_batch(ts); in_batch_ = false; }
  return i_ < n_ && !done_;
}

TPL void SIM::begin_batch(ts_t ts) {
  if (due_ < ts) do_actions_before(ts);
  sample_equity(ts);
  mid_pre_ = mid_;
  first_batch_fill_ = fills.size();
}

TPL void SIM::end_batch(ts_t ts) {
  feat_.on_batch(ts, book_);
  ++stats.batches;
  if (book_.two_sided() && book_.spread() > 0) {
    const px_t sum = book_.best(BID) + book_.best(ASK);
    if (sum != mid_sum_) { mid_sum_ = sum; mid_ = book_.mid() / static_cast<double>(c_.tick); if (ts >= c_.t_start - 1'000'000'000) mid_path_.push_back({ts, mid_}); }
  }
  for (size_t i = first_batch_fill_; i < fills.size(); ++i) fills[i].mid_post = mid_;
  if (ts >= c_.t_start && mid_ > 0) decide(ts);
  if (ts > c_.t_end + c_.risk.flatten_grace_ns + c_.tail_ns) done_ = true;
}

// Our messages that reach the exchange strictly before the next market event.
// A tie goes to the market event: the pessimistic choice for us.
TPL void SIM::do_actions_before(ts_t ts) {
  for (; next_mark_ < c_.marks.size() && c_.marks[next_mark_] <= ts; ++next_mark_)
    for (const VBook& side : ours_)
      for (const VOrder& v : side) at_marks.push_back({static_cast<double>(next_mark_), static_cast<double>(v.rec), v.q.ahead});
  while (true) {
    if (!controls_.empty() && controls_.front().at < ts && (actions_.empty() || controls_.front().at <= actions_.front().at)) {
      const Control c = controls_.front();
      controls_.pop_front();
      sample_equity(c.at);
      operate(c);
      continue;
    }
    if (actions_.empty() || actions_.front().at >= ts) {
      due_ = std::min(actions_.empty() ? NEVER : actions_.front().at, controls_.empty() ? NEVER : controls_.front().at);
      if (next_mark_ < c_.marks.size()) due_ = std::min(due_, c_.marks[next_mark_] - 1);
      return;
    }
    const Action a = actions_.front();
    actions_.pop_front();
    sample_equity(a.at);  // grid points before this message must not include its fills
    exchange(a);
  }
}

// ------------------------------------------------------------- exchange side
TPL void SIM::exchange(const Action& a) {
  OrderRec& o = orders[a.rec];
  VBook& mine = ours_[si(o.side)];
  auto it = std::find_if(mine.begin(), mine.end(), [&](const VOrder& v) { return v.rec == a.rec; });
  switch (a.kind) {
    case Msg::New: {
      o.ts_arrive = a.at;
      o.mid_arrive = mid_;
      const px_t opp = book_.best(-o.side);
      const VBook& theirs = ours_[si(-o.side)];
      const bool crosses = book_.has(-o.side) && !better(-o.side, o.price, opp) ;
      const bool self = !theirs.empty() && !better(-o.side, o.price, theirs.front().price);
      if (crosses || self) {  // post-only
        ++stats.rejects;
        close_order(a.rec, S_REJECTED, nullptr, a.at);
        note(a.at, NoteKind::Dead, a.rec, o.qty);
        return;
      }
      VOrder v{o.side, o.price, o.qty, {}, a.rec};
      const qty_t lvl = book_.level_qty(o.side, o.price);
      qm_.join(v.q, book_.take_seq(), lvl);
      const px_t best = book_.best(o.side);
      o.joined_touch = !book_.has(o.side) || better(o.side, o.price, best) ? 2 : (o.price == best ? 1 : 0);
      o.ahead0 = v.q.initial_ahead;
      o.status = S_LIVE;
      std::tie(o.p_fill, o.eta_fill_s) = outlook(v);
      vbook_insert(mine, v);
      return;
    }
    case Msg::Cancel:
      if (it == mine.end()) { ++stats.late_cancels; return; }  // already filled or rejected
      close_order(a.rec, S_CANCELLED, &*it, a.at);
      note(a.at, NoteKind::Dead, a.rec, it->rem);
      mine.erase(it);
      return;
    case Msg::Reduce:
      if (it == mine.end()) return;
      shrinks.insert(shrinks.end(), {a.at, static_cast<int64_t>(a.rec), std::min(a.qty, it->rem)});
      it->rem -= std::min(a.qty, it->rem);
      if (it->rem == 0) { close_order(a.rec, S_CANCELLED, &*it, a.at); note(a.at, NoteKind::Dead, a.rec, 0); mine.erase(it); }
      return;
    case Msg::Ioc:
      o.ts_arrive = a.at;
      o.mid_arrive = mid_;
      take(a.rec, o.qty, a.at);
      close_order(a.rec, S_IOC_DONE, nullptr, a.at);
      note(a.at, NoteKind::Dead, a.rec, 0);
      return;
  }
}

TPL double SIM::to_beat(int8_t side, px_t price, double ahead) const {
  LevelView lv;
  for (size_t i = 0; book_.level_at(side, i, lv) && better(side, lv.price, price); ++i) ahead += static_cast<double>(lv.qty);
  return ahead;
}

TPL std::pair<double, double> SIM::outlook(const VOrder& v) const {
  const double before = to_beat(v.side, v.price, v.q.ahead), size = static_cast<double>(v.rem), er = feat_.exec_rate(v.side);
  return {predict_fill(v.side, before, size), er > 0 ? (before + size) / er : NaN};
}

// Aggressive order: walk the visible book, skipping size we already consumed.
TPL void SIM::take(uint32_t rec, qty_t qty, ts_t ts) {
  const int8_t side = orders[rec].side, opp = -side;
  const ImpactEst imp = aggressive_impact(c_.impact, static_cast<double>(qty), feat_.sigma(), feat_.volume_rate());
  auto& used = consumed_[si(opp)];
  LevelView lv;
  for (size_t i = 0; qty > 0 && book_.level_at(opp, i, lv); ++i) {
    qty_t avail = lv.qty;
    auto it = used.find(lv.price);
    if (it != used.end()) {
      if (ts - it->second.second > c_.consumed_ttl_ns) used.erase(it);
      else avail -= std::min(avail, it->second.first);
    }
    const qty_t q = std::min(avail, qty);
    if (q <= 0) continue;
    auto& u = used[lv.price];
    u.first += q;
    u.second = ts;
    qty -= q;
    const double cost = imp.total() * tick_cur() * static_cast<double>(q) / c_.qty_scale;
    record_fill(rec, q, static_cast<double>(lv.price) / static_cast<double>(c_.tick), false, R_TAKER, cost, ts, 0);
  }
}

TPL void SIM::record_fill(uint32_t rec, qty_t qty, double px, bool maker, FillReason why, double impact, ts_t ts, double ahead0) {
  OrderRec& o = orders[rec];
  const double units = static_cast<double>(qty) / c_.qty_scale, px_cur = px * tick_cur();
  const double fe = fee(c_.fees, maker, o.side, units, px_cur);
  if (maker) {
    const double own = static_cast<double>(book_.best_qty(o.side)), opp = static_cast<double>(book_.best_qty(-o.side));
    impact += signalling_impact(c_.impact, static_cast<double>(o.qty), own, opp) * tick_cur() * units;
  }
  pos_ += o.side * qty;
  cash_ -= o.side * units * px_cur;
  fees_ += fe;
  impact_ += impact;
  o.filled += qty;
  if (o.ts_first_fill == 0) o.ts_first_fill = ts;
  // features are still those of the previous batch, i.e. what was known before this trade
  fills.push_back({ts, static_cast<int64_t>(rec), px, qty, maker ? mid_pre_ : mid_, mid_, fe, impact, pos_, ahead0,
                   feat_[F_SPREAD], feat_[F_IMB1], feat_[F_VOL], feat_[F_VRATE], feat_[F_DEPTH1], feat_[F_RET_SLOW],
                   ts - o.ts_arrive, o.side, static_cast<uint8_t>(maker), static_cast<uint8_t>(why), 0, 0});
  note(ts, NoteKind::Fill, rec, qty);
}

TPL void SIM::close_order(uint32_t rec, OrdStatus st, const VOrder* v, ts_t ts) {
  OrderRec& o = orders[rec];
  o.status = st;
  o.ts_end = ts;
  if (v) {
    o.ahead_end = v->q.ahead; o.behind_end = v->q.behind;
    o.executed_ahead = v->q.executed_ahead; o.cancelled_ahead = v->q.cancelled_ahead;
  }
}

// ------------------------------------------------------------- strategy side
TPL void SIM::note(ts_t ts, NoteKind k, uint32_t rec, qty_t qty) {
  last_note_ = std::max(last_note_, ts + lat_.feed(rng_lat_));
  next_note_ = std::min(next_note_, last_note_);
  notes_.push_back({last_note_, k, rec, qty});
}

// An order is over for us: it no longer counts against any limit.
TPL void SIM::leave(uint32_t rec, Known& k) {
  if (!k.dead) { k.dead = true; --open_; }
  const int s = si(orders[rec].side);
  if (live_[s] == rec) live_[s] = -1;
}

TPL void SIM::read_notes(ts_t local) {
  while (!notes_.empty() && notes_.front().at <= local) {
    const Note n = notes_.front();
    notes_.pop_front();
    Known& k = known_[n.rec];
    const OrderRec& o = orders[n.rec];
    const int s = si(o.side);
    if (n.kind == NoteKind::Fill) {
      kpos_ += o.side * n.qty;
      if (o.aggressive) continue;
      const qty_t q = std::min(n.qty, k.rem);
      k.rem -= q;
      if (k.cancelling) pend_cxl_[s] -= q; else if (k.manual) manual_[s] -= q;
      if (k.rem == 0) leave(n.rec, k);
    } else {
      if (o.aggressive) { ioc_inflight_ = false; leave(n.rec, k); continue; }
      if (k.cancelling) pend_cxl_[s] -= k.rem; else if (k.manual) manual_[s] -= k.rem;
      k.rem = 0;
      leave(n.rec, k);
    }
  }
  next_note_ = notes_.empty() ? NEVER : notes_.front().at;
}

TPL void SIM::send(ts_t, ts_t local, Msg k, uint32_t rec, qty_t qty) {
  const ts_t sent = local + lat_.decision(rng_lat_);
  last_arrive_ = std::max(last_arrive_, sent + lat_.entry(rng_lat_));  // one FIFO order session
  if (k == Msg::New || k == Msg::Ioc) orders[rec].ts_send = sent;
  if (rates_) { sent_all_.push_back(local); if (k == Msg::New || k == Msg::Ioc) sent_new_.push_back(local); }
  due_ = std::min(due_, last_arrive_);
  actions_.push_back({last_arrive_, k, rec, qty});
}

TPL uint32_t SIM::new_order(ts_t ts, int8_t side, px_t px, qty_t qty, bool aggr, bool manual) {
  OrderRec o{};
  o.ts_decision = ts; o.price = px; o.qty = qty; o.side = side; o.aggressive = aggr;
  o.mid_decision = mid_;
  o.reservation = last_quote_.reservation;
  o.half_spread = side == BID ? last_quote_.half_bid : last_quote_.half_ask;
  o.alpha = last_quote_.alpha;
  o.sigma = feat_[F_VOL]; o.imb1 = feat_[F_IMB1]; o.micro_dev = feat_[F_MICRO]; o.spread = feat_[F_SPREAD];
  o.pos_known = kpos_;
  o.p_fill = NaN; o.eta_fill_s = NaN;
  o.status = S_INFLIGHT;
  o.manual = manual;
  orders.push_back(o);
  known_.push_back({qty, false, false, manual});
  ++open_;
  if (c_.keep_features) { const auto& f = feat_.values(); order_features.insert(order_features.end(), f.begin(), f.end()); }
  ++stats.orders;
  if (aggr) ++stats.taker_orders;
  return static_cast<uint32_t>(orders.size() - 1);
}

TPL void SIM::cancel_side(int s, ts_t ts, ts_t local) {
  if (live_[s] < 0) return;
  const uint32_t rec = static_cast<uint32_t>(live_[s]);
  known_[rec].cancelling = true;
  pend_cxl_[s] += known_[rec].rem;
  live_[s] = -1;
  ++stats.cancels;
  send(ts, local, Msg::Cancel, rec, 0);
}

TPL qty_t SIM::limited(int s, qty_t qty) const {
  if (c_.risk.max_order > 0) qty = std::min(qty, c_.risk.max_order);
  if (c_.risk.max_notional > 0 && mid_ > 0) {
    const double most = c_.risk.max_notional / (mid_ * tick_cur()) * c_.qty_scale;
    qty = std::min(qty, std::max<qty_t>(0, static_cast<qty_t>(std::min(most, 9e17)) - (s == 0 ? BID : ASK) * kpos_ - pend_cxl_[s] - manual_[s]));
  }
  return qty;
}

// Rate and open-order limits, asked before every new order. Cancels are never held back: they only lower the risk.
TPL bool SIM::may_send(ts_t ts) {
  const ts_t since = ts - 1'000'000'000;
  while (!sent_new_.empty() && sent_new_.front() <= since) sent_new_.pop_front();
  while (!sent_all_.empty() && sent_all_.front() <= since) sent_all_.pop_front();
  const RiskConfig& r = c_.risk;
  const bool ok = (r.max_open <= 0 || open_ < r.max_open) && (r.max_quotes_s <= 0 || static_cast<int>(sent_new_.size()) < r.max_quotes_s) &&
                  (r.max_msgs_s <= 0 || static_cast<int>(sent_all_.size()) < r.max_msgs_s);
  if (!ok) ++stats.held_back;
  return ok;
}

TPL void SIM::manage_side(int s, px_t px, double raw, qty_t qty, ts_t ts, ts_t local) {
  const int8_t side = s == 0 ? BID : ASK;
  if (live_[s] >= 0) {
    const uint32_t rec = static_cast<uint32_t>(live_[s]);
    const px_t cur = orders[rec].price;
    if (qty <= 0) { cancel_side(s, ts, local); return; }
    bool keep = cur == px;
    if (!keep && c_.strat.hysteresis > 0 && better(side, cur, px)) {
      // The rounded target stepped away from us. Queue position is worth something,
      // so stay unless the raw price has moved clearly past our level.
      const double c = static_cast<double>(cur) / static_cast<double>(c_.tick);
      keep = side == BID ? c <= raw + c_.strat.hysteresis : c >= raw - c_.strat.hysteresis;
    }
    if (keep) {
      const qty_t rem = known_[rec].rem;
      if (rem > qty) {  // shrink in place: keeps time priority
        known_[rec].rem = qty;
        ++stats.reduces;
        send(ts, local, Msg::Reduce, rec, rem - qty);
      }
      return;
    }
    if (ts - last_requote_[s] < c_.strat.min_requote_ns) return;
    cancel_side(s, ts, local);
    // size now counted as pending cancel still uses up risk room until acknowledged
    qty = allowed(s, qty);
  }
  if (qty <= 0 || ts - last_requote_[s] < c_.strat.min_requote_ns || (rates_ && !may_send(local))) return;
  last_requote_[s] = ts;
  const uint32_t rec = new_order(ts, side, px, qty, false);
  live_[s] = rec;
  live_px_[s] = px;
  send(ts, local, Msg::New, rec, qty);
}

TPL void SIM::decide(ts_t ts) {
  const ts_t local = ts + lat_.feed(rng_lat_);  // when the strategy sees this batch
  if (next_note_ <= local) read_notes(local);
  ++stats.decisions;
  const bool closing = ts >= c_.t_end;
  const double tick = tick_cur();
  const double net = watch_loss_ ? cash_ + static_cast<double>(pos_) / c_.qty_scale * mid_ * tick - fees_ - impact_ : 0;
  risk_.update(kpos_, net, closing);

  if (stopped_ || !risk_.quoting()) [[unlikely]] {
    cancel_side(0, ts, local);
    cancel_side(1, ts, local);
    if (!stopped_ || flattening_) flatten(ts, local);
    return;
  }
  if (!book_.two_sided()) return;
  const px_t bid = book_.best(BID), ask = book_.best(ASK);
  if (ask <= bid) return;  // locked/crossed book: do nothing
  if (bid != touch_[0]) { touch_[0] = bid; touch_ticks_[0] = bid / c_.tick; }
  if (ask != touch_[1]) { touch_[1] = ask; touch_ticks_[1] = ask / c_.tick; }
  const MarketView m{ts, c_.t_end, bid, ask, c_.tick, touch_ticks_[0], touch_ticks_[1], book_.best_qty(BID), book_.best_qty(ASK),
                     mid_, &feat_.values(), kpos_};
  if (builtin_) builtin_->quote_into(m, last_quote_); else last_quote_ = strat_->quote(m);
  if (watching_) [[unlikely]] return;
  const Quote& q = last_quote_;
  for (int s = 0; s < 2; ++s) {
    const px_t px = s == 0 ? q.bid : q.ask;
    const qty_t qty = allowed(s, s == 0 ? q.bid_qty : q.ask_qty);
    if (live_[s] >= 0 && px == live_px_[s] && qty > 0 && known_[static_cast<size_t>(live_[s])].rem <= qty) continue;  // already there
    manage_side(s, px, s == 0 ? q.raw_bid : q.raw_ask, qty, ts, local);
  }
}

TPL void SIM::flatten(ts_t ts, ts_t local) {
  if (kpos_ == 0 || ioc_inflight_ || ts > c_.t_end + c_.risk.flatten_grace_ns) return;
  const int8_t side = kpos_ > 0 ? ASK : BID;
  const uint32_t rec = new_order(ts, side, book_.best(-side), kpos_ > 0 ? kpos_ : -kpos_, true);
  ioc_inflight_ = true;
  send(ts, local, Msg::Ioc, rec, orders[rec].qty);
}

// ------------------------------------------------------------- operator
// Commands are given on our side, so there is no feed delay: what they send leaves after the decision leg.
TPL void SIM::operate(const Control& c) {
  const ts_t ts = c.at;
  read_notes(ts);
  auto cancel_manual = [&](uint32_t rec) {
    Known& k = known_[rec];
    if (!k.manual || k.dead || k.cancelling || orders[rec].aggressive) return;
    const int s = si(orders[rec].side);
    k.cancelling = true;
    manual_[s] -= k.rem;
    pend_cxl_[s] += k.rem;
    ++stats.cancels;
    send(ts, ts, Msg::Cancel, rec, 0);
  };
  switch (static_cast<Op>(c.op)) {
    case Op::Stop:
    case Op::Flatten:
    case Op::Watch:
      watching_ = static_cast<Op>(c.op) == Op::Watch;
      stopped_ = !watching_;
      flattening_ = static_cast<Op>(c.op) == Op::Flatten;
      cancel_side(0, ts, ts);
      cancel_side(1, ts, ts);
      if (manual_[0] > 0 || manual_[1] > 0) for (uint32_t i = 0; i < known_.size(); ++i) cancel_manual(i);
      if (flattening_ && book_.two_sided()) flatten(ts, ts);
      return;
    case Op::Resume: stopped_ = watching_ = flattening_ = false; return;
    case Op::Limit: {
      const int s = c.side > 0 ? 0 : 1;
      const qty_t qty = allowed(s, c.qty);
      if (qty <= 0 || c.price <= 0 || (rates_ && !may_send(ts))) return;
      const uint32_t rec = new_order(ts, s == 0 ? BID : ASK, c.price, qty, false, true);
      manual_[s] += qty;
      send(ts, ts, Msg::New, rec, qty);
      return;
    }
    case Op::Market: {
      const int s = c.side > 0 ? 0 : 1;
      const int8_t side = s == 0 ? BID : ASK;
      const qty_t qty = allowed(s, c.qty);
      if (qty <= 0 || !book_.has(-side) || ioc_inflight_ || (rates_ && !may_send(ts))) return;
      const uint32_t rec = new_order(ts, side, book_.best(-side), qty, true, true);
      ioc_inflight_ = true;
      send(ts, ts, Msg::Ioc, rec, qty);
      return;
    }
    case Op::Cancel:
      if (c.order >= 0 && static_cast<size_t>(c.order) < known_.size()) cancel_manual(static_cast<uint32_t>(c.order));
      return;
  }
  throw std::invalid_argument("unknown command");
}

// P(filled within fill_horizon_s). Logistic in interpretable terms when
// calibrated; otherwise a Poisson estimate from recent traded volume.
TPL double SIM::predict_fill(int8_t side, double ahead, double qty) const {
  const double avg = std::max(1.0, feat_.avg_trade());
  const double need = (ahead + qty) / avg, hits = feat_.exec_rate(side) * c_.fill_horizon_s / avg;
  bool cal = false;
  for (double x : c_.fill_coef) cal |= x != 0;
  if (cal) {
    const auto& b = c_.fill_coef;
    const double z = b[0] + b[1] * std::log1p(ahead / avg) + b[2] * side * feat_[F_IMB1] + b[3] * std::log1p(hits) + b[4] * std::log1p(feat_[F_SPREAD]);
    return 1 / (1 + std::exp(-z));
  }
  if (hits <= 0) return 0;
  double term = std::exp(-hits), cdf = 0;
  const int kmax = static_cast<int>(std::min(need, 1e4));
  for (int j = 0; j <= kmax; ++j) { cdf += term; term *= hits / (j + 1); }
  return std::clamp(1 - cdf, 0.0, 1.0);
}

TPL void SIM::sample_equity_now(ts_t upto) {
  if (mid_ <= 0) {  // no two-sided book yet: start the grid later instead of back-filling it
    while (next_eq_ <= upto && next_eq_ <= c_.t_end) next_eq_ += c_.equity_interval_ns;
    return;
  }
  const ts_t stop = std::min<ts_t>(upto, c_.t_end + c_.risk.flatten_grace_ns);
  while (next_eq_ <= stop) {
    equity.push_back({next_eq_, mid_, pos_, cash_, fees_, impact_, last_quote_.reservation, last_quote_.alpha, feat_[F_VOL],
                      book_.best(BID), book_.best(ASK), ours_[0].empty() ? 0 : ours_[0].front().price,
                      ours_[1].empty() ? 0 : ours_[1].front().price});
    next_eq_ += c_.equity_interval_ns;
  }
}

TPL void SIM::finish() {
  if (finished_) return;
  finished_ = true;
  do_actions_before(INT64_MAX);
  for (VBook& b : ours_) for (VOrder& v : b) close_order(v.rec, S_CANCELLED, &v, now_);
  equity.push_back({now_, mid_, pos_, cash_, fees_, impact_, last_quote_.reservation, last_quote_.alpha, feat_[F_VOL],
                    book_.best(BID), book_.best(ASK), 0, 0});
  stats.final_risk_state = static_cast<uint8_t>(risk_.state());
}

TPL std::vector<double> SIM::mids_after_fills(const std::vector<int64_t>& h) const {
  std::vector<double> out(fills.size() * h.size(), NaN);
  const ts_t end = now_;  // time of the last event
  for (size_t f = 0; f < fills.size(); ++f)
    for (size_t j = 0; j < h.size(); ++j) {
      const ts_t t = fills[f].ts + h[j];
      if (t > end) continue;
      auto it = std::upper_bound(mid_path_.begin(), mid_path_.end(), t, [](ts_t a, const auto& p) { return a < p.first; });
      if (it != mid_path_.begin()) out[f * h.size() + j] = std::prev(it)->second;
    }
  return out;
}

#undef TPL
#undef SIM
template class SimulatorT<Event, LimitOrderBook, FeatureEngine>;
template class SimulatorT<TapeRec, TapeBook, TapeFeatures>;

Simulator make_simulator(const Event* ev, size_t n, const SimConfig& c, std::shared_ptr<Strategy> strat) {
  return Simulator(ev, n, c, LimitOrderBook(), FeatureEngine(c.feat, c.tick), std::move(strat));
}
TapeSimulator make_simulator(const MarketTape& t, const SimConfig& c) {
  if (t.tick != c.tick) throw std::invalid_argument("tape was compiled for a different tick size");
  for (int f : QuotingStrategy(c.strat).features_used())
    if (!t.has(f)) throw std::invalid_argument(std::string("the tape was compiled without the feature ") + kFeatNames[f]);
  return TapeSimulator(t.rec.data(), t.rec.size(), c, TapeBook(&t), TapeFeatures(&t, QuotingStrategy(c.strat).features_used()));
}

// -------------------------------------------------------------------- probes
ProbeOut run_probes(const Event* ev, size_t n, const std::vector<int64_t>& ts, const std::vector<int8_t>& side,
                    const std::vector<int64_t>& price, const std::vector<int64_t>& qty, int64_t horizon_ns, px_t tick,
                    const QueueConfig& qc, uint64_t seed, const std::vector<double>& place, bool shared) {
  const size_t m = ts.size();
  if (side.size() != m || price.size() != m || qty.size() != m) throw std::invalid_argument("probe arrays differ in length");
  if (!place.empty() && (place.size() != m || qc.kind != static_cast<int>(QueueKind::Fifo)))
    throw std::invalid_argument("place needs one value per probe and the FIFO model");
  ProbeOut o;
  o.ts_first.assign(m, 0); o.ts_full.assign(m, 0); o.price.assign(m, 0);
  for (auto* v : {&o.filled, &o.ahead0, &o.exec_ahead, &o.cancel_ahead}) v->assign(m, 0);
  for (auto* v : {&o.mid0, &o.mid_fill, &o.imb1, &o.spread, &o.sigma, &o.vrate, &o.exec_rate, &o.avg_trade}) v->assign(m, NaN);
  o.reason.assign(m, 255);
  LimitOrderBook book;
  FeatureEngine feat({}, tick);
  QueueModel qm(qc);
  Rng rng(seed);
  VBook ours[2];
  size_t next = 0;
  double mid = 0;
  auto save = [&](const VOrder& v) { o.exec_ahead[v.rec] = v.q.executed_ahead; o.cancel_ahead[v.rec] = v.q.cancelled_ahead; };
  for (size_t i = 0; i < n;) {
    const ts_t t = ev[i].ts;
    for (; next < m && ts[next] < t; ++next) {  // join after everything stamped <= ts
      const int8_t s = side[next];
      if (!book.two_sided()) continue;
      const px_t p = price[next] > 0 ? price[next] : book.best(s);
      if (!better(-s, p, book.best(-s))) { o.reason[next] = 254; continue; }  // would cross
      VOrder v{s, p, qty[next], {}, static_cast<uint32_t>(next)};
      const qty_t lvl = book.level_qty(s, p);
      qm.join(v.q, book.take_seq(), lvl);
      if (!place.empty() && place[next] < 1.0) {  // stand in front of the first order past the requested depth
        qty_t cum = 0;
        for (const Order& h : book.queue(s, p)) {
          if (static_cast<double>(cum) >= place[next] * static_cast<double>(lvl)) {
            v.q.seq = h.seq - 1;
            v.q.ahead = v.q.initial_ahead = static_cast<double>(cum);
            v.q.behind = static_cast<double>(lvl - cum);
            break;
          }
          cum += h.qty;
        }
      }
      o.price[next] = p; o.ahead0[next] = v.q.initial_ahead; o.mid0[next] = mid;
      o.imb1[next] = feat[F_IMB1]; o.spread[next] = feat[F_SPREAD]; o.sigma[next] = feat[F_VOL];
      o.vrate[next] = feat[F_VRATE]; o.exec_rate[next] = feat.exec_rate(s); o.avg_trade[next] = feat.avg_trade();
      vbook_insert(ours[si(s)], v);
    }
    for (auto& b : ours)
      b.erase(std::remove_if(b.begin(), b.end(), [&](const VOrder& v) {
        if (t - ts[v.rec] <= horizon_ns) return false;
        save(v); return true; }), b.end());
    for (; i < n && ev[i].ts == t; ++i) {
      const ApplyResult r = overlay_apply(ev[i], book, qm, rng, ours, shared, [&](VOrder& v, qty_t q, FillReason why) {
        if (o.ts_first[v.rec] == 0) { o.ts_first[v.rec] = t; o.mid_fill[v.rec] = mid; o.reason[v.rec] = why; }
        o.filled[v.rec] += static_cast<double>(q);
        if (v.rem == 0) { o.ts_full[v.rec] = t; save(v); }
      });
      feat.on_event(ev[i], r);
    }
    feat.on_batch(t, book);
    if (book.two_sided() && book.spread() > 0) mid = book.mid() / static_cast<double>(tick);
  }
  for (auto& b : ours) for (auto& v : b) save(v);
  return o;
}

}  // namespace ql
