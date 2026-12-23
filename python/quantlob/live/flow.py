"""Rolling order-flow windows. Sums over buckets of 100 ms, so every window costs the same however busy the market is."""
from __future__ import annotations

import numpy as np

from ..data.dataset import ADD, ASK, BID, CANCEL, EXECUTE, F_SNAPSHOT, F_SYNTH, TRADE
from .quality import MS, SEC

COLS = ("buy", "sell", "n_buy", "n_sell", "add", "n_add", "cancel", "n_cancel", "ofi", "batches", "move2", "moves")
C = {k: i for i, k in enumerate(COLS)}
WINDOWS_S = (1, 5, 10, 30, 60)


class Flow:
    """Aggressive volume, additions, cancellations and order flow imbalance over the last seconds, in exchange time."""
    BUCKET = 100 * MS

    def __init__(self, qty_scale: float, longest_s: int = 300):
        self.q, self.n = qty_scale, int(longest_s * SEC // self.BUCKET) + 2
        self.v = np.zeros((self.n, len(COLS)))
        self.at = 0  # bucket number of the newest bucket
        self.first = 0
        self.mid = 0.0
        self.delta = 0.0  # cumulative: bought minus sold since the start

    def _roll(self, b: int) -> None:
        if self.at == 0:
            self.at = self.first = b
        k = min(b - self.at, self.n)
        if k > 0:
            self.v[np.arange(b - k + 1, b + 1) % self.n] = 0
            self.at = b

    def update(self, ev: np.ndarray, r: dict) -> None:
        """`ev`: canonical events of a chunk, `r`: what LiveMarket.feed made of them."""
        if not len(ev):
            return
        b = ev["ts"] // self.BUCKET
        self._roll(int(b[-1]))
        keep = b > self.at - self.n
        size, typ = r["qty"] / self.q, ev["type"]
        real = keep & ((ev["flags"] & (F_SYNTH | F_SNAPSHOT)) == 0)
        i = b % self.n
        hit = ((typ == EXECUTE) | (typ == TRADE)) & real
        side = np.where(r["kind"] & 8, BID, ASK)
        if hit.any():
            up = hit & (side == ASK)
            dn = hit & (side == BID)
            np.add.at(self.v[:, C["buy"]], i[up], size[up])
            np.add.at(self.v[:, C["sell"]], i[dn], size[dn])
            self.delta += float(size[up].sum() - size[dn].sum())
            for m, k in ((up, "n_buy"), (dn, "n_sell")):  # one aggressive order can hit several resting ones
                t, j = np.unique(ev["ts"][m], return_index=True)
                np.add.at(self.v[:, C[k]], i[m][j], 1)
        for m, a, n in (((typ == ADD) & real, "add", "n_add"), ((typ == CANCEL) & real, "cancel", "n_cancel")):
            np.add.at(self.v[:, C[a]], i[m], size[m])
            np.add.at(self.v[:, C[n]], i[m], 1)
        bb = r["ts"] // self.BUCKET
        ok = (r["state"] == 0) & (bb > self.at - self.n)
        j = bb[ok] % self.n
        np.add.at(self.v[:, C["ofi"]], j, r["ofi"][ok] / self.q)
        np.add.at(self.v[:, C["batches"]], j, 1)
        if ok.any():
            mid = (r["bid"][ok] + r["ask"][ok]) / 2
            d = np.diff(mid, prepend=self.mid or mid[0])
            self.mid = float(mid[-1])
            np.add.at(self.v[:, C["move2"]], j, d * d)
            np.add.at(self.v[:, C["moves"]], j, d != 0)

    def window(self, seconds: float, t: int, tick: float = 1.0) -> dict:
        """Everything about the `seconds` before `t`."""
        b = int(t // self.BUCKET)
        k = min(int(seconds * SEC // self.BUCKET), self.n - 1)
        a = max(b - k + 1, self.at - self.n + 1, self.first)
        s = self.v[np.arange(a, min(b, self.at) + 1) % self.n].sum(0) if a <= self.at else np.zeros(len(COLS))
        x = dict(zip(COLS, s.tolist()))
        vol, n = x["buy"] + x["sell"], x["n_buy"] + x["n_sell"]
        have = max(self.BUCKET / SEC, min(seconds, (b - self.first + 1) * self.BUCKET / SEC))  # a young session has not seen the whole window
        return dict(seconds=seconds, complete=have >= seconds - 1e-9, buy=x["buy"], sell=x["sell"], net=x["buy"] - x["sell"], volume=vol, n_buy=x["n_buy"], n_sell=x["n_sell"], trades=n,
                    imbalance=(x["buy"] - x["sell"]) / vol if vol > 0 else None, buy_share=x["buy"] / vol if vol > 0 else None, trades_per_min=n / have * 60,
                    add=x["add"], cancel=x["cancel"], n_add=x["n_add"], n_cancel=x["n_cancel"], cancel_add=x["n_cancel"] / x["n_add"] if x["n_add"] else None,
                    ofi=x["ofi"], updates=x["batches"], vol_ticks=float(np.sqrt(x["move2"] / have)) / tick, mid_moves=x["moves"])

    def windows(self, t: int, tick: float = 1.0, seconds=WINDOWS_S) -> list[dict]:
        return [self.window(s, t, tick) for s in seconds]
