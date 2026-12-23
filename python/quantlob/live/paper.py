"""PAPER accounts: a strategy, simulated orders and a cash account on live events. NO REAL ORDERS exist anywhere in this file.

An account is one run of the same simulator that the historical studies use (`_core.LiveSession` is `simulate` in pieces), so queue
position, latency, partial fills, fees, impact and P&L follow the same rules. What the operator or the feed does to it (stop,
resume, flatten, manual orders) is kept as a list of commands with time stamps. Market tape + configuration + commands give the
whole account again, order by order.
"""
from __future__ import annotations

import copy
from types import SimpleNamespace

import numpy as np

from .. import _core
from ..config import FEES, QUEUE_MODELS, STRATEGIES, base_config, merge
from ..data.dataset import SEC, Dataset, Instrument
from ..metrics import attribution
from ..sim import HORIZONS_NS, RunResult
from .quality import MS

FAMILIES = ("fixed", "avellaneda_stoikov", "inventory_aware", "signal")
FEE_CHOICES = ("crypto_best", "crypto_mid", "crypto_retail", "zero")
FOREVER = 10 * 365 * 86400 * SEC  # a live session does not know its end: far enough that no strategy trades towards it
WARMUP_S = 300                    # events a strategy sees before its first decision; the same as Dataset.window
RISK_STATES = ("normal", "emergency", "halted", "closing")
ORDER_STATES = ("LIVE", "FILLED", "CANCELLED", "REJECTED", "MARKET", "IN FLIGHT")

# Limits of a new paper account, in multiples of the quote size where that makes sense. Every one of them can be changed.
LIMITS = dict(max_inventory=10.0, max_order=2.0, max_notional=25_000.0, max_open=6, max_loss=100.0, max_quotes_s=20, max_msgs_s=60)


class NotReady(RuntimeError):
    """The market is not in a state in which a strategy may start."""


def split_latency(feed_ms: float, decision_ms: float, network_ms: float, exchange_ms: float, jitter: float = 0.0) -> dict:
    return dict(feed_ns=int(feed_ms * MS), decision_ns=int(decision_ms * MS), network_ns=int(network_ms * MS), exchange_ns=int(exchange_ms * MS), jitter=jitter)


def make_config(ins: Instrument, family: str, settings: dict, *, mid: float, quote_notional: float = 1000.0, latency: dict, fees: str = "crypto_mid", queue: str = "fifo", limits: dict | None = None, seed: int = 1) -> dict:
    """Configuration of an account. `settings`: strategy parameters, features, impact, fill model (from a study or a live calibration).
    `mid`: price in the quote currency, to turn a quote size in money into units."""
    if family not in FAMILIES:
        raise KeyError(f"unknown strategy {family}")
    if fees not in FEES or queue not in QUEUE_MODELS or queue == "naive":
        raise KeyError(f"unknown fee schedule or queue model: {fees}, {queue}")
    lim = LIMITS | (limits or {})
    bad = [k for k, v in lim.items() if k not in LIMITS or not np.isfinite(float(v)) or float(v) < 0]
    if bad:
        raise ValueError(f"limits: {', '.join(bad)} must be known and not negative")
    qty = max(1, round(quote_notional / mid * ins.qty_scale))
    cfg = base_config(SimpleNamespace(instrument=ins), latency=latency, fees=dict(FEES[fees]), seed=seed)
    cfg = merge(cfg, settings)
    cfg = merge(cfg, {"strategy": dict(kind=STRATEGIES[family], quote_qty=qty), "queue.kind": QUEUE_MODELS[queue],
                      "risk": dict(max_pos=max(1, round(lim["max_inventory"] * qty)), emergency_pos=0, max_loss=float(lim["max_loss"]), max_order=max(1, round(lim["max_order"] * qty)) if lim["max_order"] else 0,
                                   max_notional=float(lim["max_notional"]), max_open=int(lim["max_open"]), max_quotes_s=int(lim["max_quotes_s"]), max_msgs_s=int(lim["max_msgs_s"]))})
    return cfg


class Position:
    """Average-price bookkeeping: what was earned by closing, and what the open position is worth now. Fees are kept apart."""

    def __init__(self) -> None:
        self.pos, self.avg, self.realized, self.fees, self.impact, self.bought, self.sold, self.n = 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0

    def fill(self, side: int, units: float, price: float, fee: float, impact: float) -> None:
        d = side * units
        if self.pos * d >= 0:
            self.avg = (self.avg * abs(self.pos) + price * units) / (abs(self.pos) + units)
        else:
            closed = min(units, abs(self.pos))
            self.realized += closed * (price - self.avg) * (1 if self.pos > 0 else -1)
            if units > abs(self.pos):
                self.avg = price
        self.pos += d
        if abs(self.pos) < 1e-12:
            self.pos = self.avg = 0.0
        self.fees += fee
        self.impact += impact
        self.bought += units if side > 0 else 0
        self.sold += units if side < 0 else 0
        self.n += 1

    def unrealized(self, mid: float) -> float:
        return self.pos * (mid - self.avg)


class PaperAccount:
    """One strategy with its own virtual money. Several accounts on one market do not see each other."""

    def __init__(self, ins: Instrument, family: str, cfg: dict, start: int, *, watch: bool = False, label: str = "", about: dict | None = None):
        self.ins, self.family, self.start, self.label, self.about = ins, family, start, label or family, about or {}
        self.config = copy.deepcopy(cfg) | dict(t_start=int(start), t_end=int(start + FOREVER), keep_features=True)
        self.controls: list[dict] = []
        self.live = _core.LiveSession(self.config)
        self.status, self.reason, self.by = "RUNNING", "", ""
        self.book = Position()
        self.last = 0       # exchange time up to which the account has been moved on
        self.peak = 0.0     # highest net P&L so far
        self.over = False
        self.end = 0        # last market event of this account, once it is over
        self.warm_from = 0  # first market event it has seen
        self._o = self._f = self._x = self._e = None  # copies of what the engine has written so far, see `_sync`
        if watch:
            self.watch(start - 1)

    # --------------------------------------------------------------- market
    def feed(self, ev: np.ndarray) -> None:
        if len(ev) and not self.over:
            self.live.feed(ev)
            self.last = max(self.last, int(ev["ts"][-1]))
            self._after()

    def idle(self, ts: int) -> None:
        if ts > self.last and not self.over:
            self.live.idle(ts)
            self.last = ts
            self._after()

    def _after(self) -> None:
        for f in self.live.fills(self.book.n):
            self.book.fill(int(f["side"]), int(f["qty"]) / self.ins.qty_scale, float(f["price"]) * self.ins.tick_value, float(f["fee"]), float(f["impact"]))

    # ------------------------------------------------------------- commands
    def _do(self, at: int, op: str, **more) -> None:
        at = max(int(at), self.last, self.controls[-1]["at"] if self.controls else 0)
        c = dict(at=at, op=op, **more)
        self.live.control(c)
        self.controls.append(c)
        if at >= self.start:
            self.idle(at + 1)  # a command counts from now on, not from the next market event

    def _state(self, status: str, reason: str, by: str) -> None:
        self.status, self.reason, self.by = status, reason, by

    def stop(self, at: int, reason: str = "stopped", by: str = "operator") -> None:
        """Cancel every simulated order and stop deciding. The position stays."""
        if self.status in ("RUNNING", "WATCHING", "FLATTENING"):
            self._do(at, "stop")
        self._state("STOPPED", reason, by)

    def flatten(self, at: int, reason: str = "flattened", by: str = "operator") -> None:
        """Stop, and close the position with simulated market orders."""
        self._do(at, "flatten")
        self._state("FLATTENING", reason, by)

    def resume(self, at: int) -> None:
        if self.live.state(0)["risk_state"] == 2:
            raise NotReady("the loss limit of this account was reached; start a new one")
        self._do(at, "resume")
        self._state("RUNNING", "", "")

    def watch(self, at: int) -> None:
        self._do(at, "watch")
        self._state("WATCHING", "decisions only, no orders", "operator")

    def order(self, at: int, kind: str, side: int, qty: int, price: int = 0) -> int | None:
        """An order of the operator, simulated like those of the strategy. Returns its number, or None if a limit forbids it."""
        if kind not in ("limit", "market") or side not in (1, -1) or qty <= 0:
            raise ValueError("an order needs a kind (limit, market), a side and a size")
        most = self.config["risk"]["max_order"]
        if most and qty > most:
            raise NotReady(f"above the limit for one order: {most / self.ins.qty_scale:g}")
        n = len(self.live.orders(0))
        self._do(at, kind, side=side, qty=int(qty), price=int(price))
        return n if len(self.live.orders(n)) else None

    def cancel(self, at: int, number: int) -> None:
        self._do(at, "cancel", order=int(number))

    def finish(self) -> None:
        if not self.over:
            self.end = int(self.live.state(0)["ts"])
            self.live.finish()
            self._after()
            self.over = True

    # ---------------------------------------------------------------- state
    def view(self, tick: float) -> dict:
        """What changes with every update: position, money, resting orders with their queue, the last quote. Prices in ticks."""
        s = self.live.state(0)
        q, tk = self.ins.qty_scale, self.ins.tick
        mid = s["mid"] * self.ins.tick_value
        if s["risk_state"] == 2 and self.status in ("RUNNING", "FLATTENING"):
            self._state("HALTED", f"loss limit of {self.config['risk']['max_loss']:g} {self.ins.currency} reached", "risk limit")
        if self.status == "FLATTENING" and s["pos"] == 0 and s["open"] == 0:
            self._state("STOPPED", "position closed", self.by)
        b, r = self.book, self.config["risk"]
        o = self.live.orders_at([x[5] for x in s["ours"]]) if s["ours"] else []
        rest = [dict(id=int(n), side=side, price=px / tk, left=left / q, size=int(rec["qty"]) / q, ahead=ahead / q, behind=behind / q, ahead0=first / q, traded=traded / q, gone=gone / q, age_ms=(self.last - int(rec["ts_arrive"])) / MS,
                     p_fill=p, eta_s=None if not np.isfinite(eta) else eta, manual=int(rec["manual"]))
                for (side, px, left, ahead, behind, n), (p, eta, first, traded, gone), rec in zip(s["ours"], s["outlook"], o)]
        # Open is what the simulated exchange holds or is about to get. Our own side only hears of a cancel with the next market event,
        # and after a lost connection there is none.
        flying = int((self.live.orders(max(0, s["n_orders"] - 64))["status"] == 5).sum())
        gross = b.realized + b.unrealized(mid) if s["mid"] > 0 else b.realized
        qb, qa, zb, za, hb, ha, rb, ra = s["quote"]
        value = abs(s["pos"]) / q * mid
        net = gross - b.fees - b.impact
        self.peak = max(self.peak, net)
        return dict(status=self.status, reason=self.reason, by=self.by, risk_state=RISK_STATES[s["risk_state"]], position=s["pos"] / q, known_position=s["known_pos"] / q, avg_entry=b.avg if b.pos else None, mark=mid,
                    realized=b.realized, unrealized=b.unrealized(mid) if s["mid"] > 0 else 0.0, fees=-b.fees, impact=-b.impact, net=gross - b.fees - b.impact, fills=b.n, bought=b.bought, sold=b.sold,
                    orders=s["n_orders"], open=len(rest) + flying, cancels=s["stats"]["cancels"], rejects=s["stats"]["rejects"], decisions=s["stats"]["decisions"], held_back=s["held_back"], resting=rest, in_flight=flying,
                    quote=dict(bid=qb / tk, ask=qa / tk, bid_qty=zb / q, ask_qty=za / q, reservation=s["reservation"], half_bid=hb, half_ask=ha, alpha=s["alpha"], raw_bid=rb, raw_ask=ra) if qb else None,
                    use=dict(inventory=abs(s["pos"]) / r["max_pos"] if r["max_pos"] else 0, notional=value / r["max_notional"] if r["max_notional"] else 0, open=s["open"] / r["max_open"] if r["max_open"] else 0,
                             loss=max(0.0, -net) / r["max_loss"] if r["max_loss"] else 0), exposure=value, peak=self.peak, drawdown=self.peak - net,
                    limits=dict(inventory=r["max_pos"] / q, notional=r["max_notional"], open=r["max_open"], loss=r["max_loss"], order=r["max_order"] / q, quotes_s=r["max_quotes_s"], msgs_s=r["max_msgs_s"]))

    def why(self) -> dict | None:
        """Every term of the quote that stands now, from the live features. Same formula as `terminal.explain`, in ticks."""
        s = self.live.state(0)
        if not s["quote"][0] or s["mid"] <= 0:
            return None
        f, c = s["features"], self.config["strategy"]
        kind, g, k = c["kind"], max(c.get("gamma", 0.05), 1e-9), max(c.get("k", 1.0), 1e-9)
        sigma, mid, inv = max(f["vol"], 1e-4), s["mid"], s["known_pos"] / c["quote_qty"]
        signal, contrib, target = 0.0, {}, c.get("inv_target", 0.0)
        base, vol, flow, shift = float(c.get("base_half_spread", 0.5)), 0.0, 0.0, 0.0
        if kind == 3:
            contrib = {m: w * f[m] for m, w in c.get("weights", {}).items() if w}
            cap = c.get("alpha_cap", 3.0)
            signal = float(np.clip(sum(contrib.values()), -cap, cap))
            most = c.get("inv_target_max", 0.0)
            target += float(np.clip(signal * c.get("inv_target_coef", 0.0), -most, most))
        l1, mult = np.log1p(g / k), c.get("spread_mult", 1.0)
        if kind == 1:
            tau = min(c.get("horizon_s", 60), FOREVER / SEC)
            shift, base, vol = g * sigma**2 * tau * c.get("inv_penalty", 1.0), l1 / g * mult, 0.5 * g * sigma**2 * tau * mult
        elif kind >= 2:
            c2 = np.sqrt(sigma**2 * g / (2 * k * max(c.get("A", 1.0), 1e-9)) * np.exp((1 + k / g) * l1))
            shift, base, vol, flow = c2 * c.get("inv_penalty", 1.0), l1 / g * mult, 0.5 * c2 * mult + c.get("vol_coef", 0.0) * sigma, c.get("flow_coef", 0.0) * abs(f["trade_imb_w1"])
        qb, qa, zb, za, hb, ha, _, _ = s["quote"]
        tk = self.ins.tick
        out = dict(mid=mid, fair=mid + signal, micro=mid + f["micro_dev"], signal=signal, contrib={m: float(v) for m, v in contrib.items()}, inventory=inv, target=target, skew=float(-shift * (inv - target)), base=float(base), vol=float(vol),
                   flow=float(flow), sigma=sigma, reservation=s["reservation"], half_bid=hb, half_ask=ha, bid=qb / tk, ask=qa / tk, bid_qty=zb / self.ins.qty_scale, ask_qty=za / self.ins.qty_scale,
                   hawkes={m: f[m] for m in ("hawkes_buy", "hawkes_sell", "hawkes_cancel", "hawkes_add", "hawkes_imb")}, features={m: float(v) for m, v in f.items()})
        # The quote belongs to the last decision; notes that arrived since can have changed the known position. Then the parts do not add up, and we say so.
        out["exact"] = bool(abs(out["fair"] + out["skew"] - out["reservation"]) < 1e-6 * max(1, abs(mid)) and abs(base + vol + flow - hb) < 1e-6 * max(1, hb))
        return out

    # --------------------------------------------------------------- result
    def _sync(self) -> None:
        """Copy only what is new or can still have changed: an account may hold a hundred thousand orders."""
        if self._o is None:
            self._o, self._f, self._x, self._e = self.live.orders(0), self.live.fills(0), self.live.order_features(0), self.live.equity(0)
            return
        k = np.flatnonzero(np.isin(self._o["status"], (0, 5)))
        if len(k):
            self._o[k] = self.live.orders_at(k)
        self._o, self._f, self._x, self._e = (np.concatenate([a, b]) if len(b) else a for a, b in ((self._o, self.live.orders(len(self._o))), (self._f, self.live.fills(len(self._f))), (self._x, self.live.order_features(len(self._x))), (self._e, self.live.equity(len(self._e)))))

    def result(self) -> RunResult:
        """The account as a run, for the same metrics, attribution and reports as any experiment."""
        self._sync()
        e = self._e
        if not self.over:  # the last row is the state now
            s = self.live.state(1)
            now = np.zeros(1, e.dtype)
            now["ts"], now["mid"], now["pos"], now["cash"], now["fees"], now["impact"], now["reservation"], now["alpha"] = self.last, s["mid"], s["pos"], s["cash"], s["fees"], s["impact"], s["reservation"], s["alpha"]
            e = np.concatenate([e[e["ts"] <= self.last], now])
        c = self.config | dict(controls=list(self.controls))
        return RunResult(c, self.ins, self._o.copy(), self._f.copy(), e, self.live.mids_after(HORIZONS_NS), self.live.state(0)["stats"], 0.0, self.start, max(self.last, self.start + SEC), {"shrinks": self.live.shrinks(0), "features": self._x})

    def parts(self) -> dict:
        """Net P&L split as in every study: spread, adverse selection, inventory, slippage, impact, fees. The parts add up or this raises."""
        return attribution(self.result())


def warm_window(events: np.ndarray, first: int, start: int) -> np.ndarray:
    """Events a strategy that starts at `start` has to see: exactly what Dataset.window gives a replay that starts there."""
    return _core.slice_events(events, max(first, start - WARMUP_S * SEC), np.iinfo(np.int64).max)


def replay(ds: Dataset, config: dict, controls: list[dict], start: int, end: int | None = None) -> RunResult:
    """The same account again from a recorded tape, through the engine of the historical studies."""
    from ..sim import traded_volume
    c = {k: v for k, v in config.items() if k != "controls"} | dict(controls=controls)
    ev = _core.slice_events(ds.events, max(ds.t0, start - WARMUP_S * SEC), end or ds.t1)
    r = _core.simulate(ev, c, HORIZONS_NS, None)
    return RunResult(c, ds.instrument, r["orders"], r["fills"], r["equity"], r["mids_after"], r["stats"], traded_volume(ev, start, ds.t1) / ds.instrument.qty_scale, start, ds.t1, {"shrinks": r["shrinks"]})
