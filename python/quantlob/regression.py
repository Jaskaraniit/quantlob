"""Golden hashes: any change of the engine has to reproduce every recorded result bit for bit.

`tests/golden.json` was written by the V1 engine (c897c199f6d1) before the V2 optimizations.
Regenerate it only when a result is *meant* to change:  python -m quantlob golden --write
"""
from __future__ import annotations

import hashlib
import itertools
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from . import _core
from .config import FEES, base_config, latency, merge
from .data.dataset import SEC, Dataset, Instrument
from .sim import RunResult, compile_tape, run

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "tests/golden.json"
ARRAYS = ("fills", "orders", "equity", "mids_after")


def digest(a: np.ndarray) -> str:
    return hashlib.sha256(np.ascontiguousarray(a).tobytes()).hexdigest()[:16]


def fingerprint(r: RunResult) -> dict:
    return {k: digest(getattr(r, k)) for k in ARRAYS} | {"net": r.metrics["pnl_net"], "n_fills": len(r.fills), "n_orders": len(r.orders)}


def synthetic_cases() -> dict[str, tuple[Dataset, dict, int, int]]:
    """Every strategy, queue model and latency setting on one synthetic market. Needs no downloaded data."""
    ev = _core.run_commands(_core.generate_flow(dict(seed=33, n=60000, informed=0.3, mo_mu=1.0, mo_alpha=2.0, mo_beta=6.0)))[0]
    ds = Dataset("golden_market", ev, Instrument("GOLD", 100, 1e4), int(ev["ts"][0]), int(ev["ts"][-1]), synthetic=True)
    t0, t1 = ds.t0 + 60 * SEC, ds.t1 - 100 * SEC
    weights = dict(imb1=0.4, ofi_w1=0.2, trade_imb_w1=0.1, hawkes_imb=0.05)
    strategies = {
        "fixed": dict(kind=0, base_half_spread=0.5), "as": dict(kind=1, gamma=0.1, k=1.5, horizon_s=30),
        "glft": dict(kind=2, gamma=0.1, k=1.5, A=0.8, vol_coef=0.1, flow_coef=0.2),
        "signal": dict(kind=3, gamma=0.1, k=1.5, A=0.8, weights=weights, size_coef=0.3, inv_target_coef=0.5, inv_target_max=1.0, hysteresis=0.25)}
    hawkes = [[1.0, 2.0, 6.0], [1.0, 2.0, 6.0], [5.0, 1.0, 4.0], [8.0, 1.0, 4.0]]
    out = {}
    for (sn, st), qk, (ln, lat) in itertools.product(strategies.items(), range(5), {"0ms": latency(0), "1ms": latency(1), "20ms_jitter": latency(20, 0.5)}.items()):
        cfg = base_config(ds, latency=lat, strategy=st, fees=FEES["nasdaq_base"])
        out[f"{sn}/q{qk}/{ln}"] = (ds, merge(cfg, {"queue": dict(kind=qk, prob_power=1.5, phi=0.4), "features.hawkes": hawkes, "impact.signal_kappa": 0.1,
                                                 "risk": dict(max_pos=500, emergency_pos=450, max_loss=0.0)}), t0, t1)
    return out


def experiment_cases() -> dict[str, tuple]:
    """Every valid stored experiment whose raw data is available."""
    from .data.adapters import load_dataset
    from .research.experiments import Registry
    from .research.validation import Split
    reg, out, data = Registry(), {}, {}
    for i in reg.ids():
        e = reg.load(i)
        if e.get("void") or "digest" in e:  # whole-session experiments carry their own fingerprint, see Registry.reproduce
            continue
        name = e["dataset"]["name"]
        if name not in data:
            try:
                ds = load_dataset(name.removesuffix("_dev"))
            except FileNotFoundError:
                continue
            if name.endswith("_dev"):
                s = json.loads((ROOT / "results" / f"{ds.name}.json").read_text())["split"]
                ds = Split(*(tuple(s[k]) for k in ("train", "validation", "test"))).development(ds)
            data[name] = ds
        out[i] = (data[name], e["config"], *e["window"])
    return out


def recorded(eid: str) -> dict[str, str]:
    """Fingerprint of the arrays that an experiment stored when it was made."""
    from .research.experiments import Registry
    x = Registry().series(eid)
    return {k: digest(x[k]) for k in ARRAYS}


def compute(cases: dict[str, tuple], workers: int = 4, tape: bool = False) -> dict[str, dict]:
    """Fingerprints of all runs, from the live order book or from a compiled tape."""
    def one(case):
        ds, cfg, t0, t1 = case
        ev = ds.window(t0, t1)
        return fingerprint(run(ds, cfg, t0, t1, events=ev, tape=compile_tape(ev, cfg) if tape else None))
    with ThreadPoolExecutor(workers) as ex:
        return dict(zip(cases, ex.map(one, cases.values())))


def prove(part: int = 0, parts: int = 1, log=print) -> tuple[int, int]:
    """Run every valid stored experiment again and compare every order, fill, P&L point and markout with the stored one."""
    from .data.adapters import load_dataset
    from .research.demo import HOME, registry
    from .research.experiments import Registry
    from .research.validation import Split
    jobs: dict[str, list] = {}
    for reg in (Registry(), registry()):
        for i in reg.ids():
            e = reg.load(i)
            if not e.get("void"):
                jobs.setdefault(e["dataset"]["name"], []).append((reg, i, e))
    good = bad = 0
    for n in sorted(jobs, key=lambda n: -len(jobs[n]) * jobs[n][0][2]["dataset"]["events"])[part::parts]:
        base = n.removesuffix("_dev")
        ds = load_dataset(base)
        if n.endswith("_dev"):
            f = ROOT / "results" / f"{base}.json"
            s = json.loads((f if f.exists() else HOME / "results" / f.name).read_text())["split"]
            ds = Split(*(tuple(s[k]) for k in ("train", "validation", "test"))).development(ds)
        last, ev = None, None
        for reg, i, e in sorted(jobs[n], key=lambda x: x[2]["window"]):
            if e["window"] != last:
                last, ev = e["window"], ds.window(*e["window"])
            now = fingerprint(run(ds, e["config"], *last, events=ev))
            want = e["digest"] if "digest" in e else {k: digest(reg.series(i)[k]) for k in ARRAYS}
            same = all(now[k] == want[k] for k in ARRAYS)
            good, bad = good + same, bad + (not same)
            if not same:
                log(f"{i} differs: {', '.join(k for k in ARRAYS if now[k] != want[k])}")
    return good, bad


def record_proof(experiments: int) -> str:
    """Add the present engine to the versions whose results are interchangeable. Called only after `prove` found no difference."""
    import time
    from .research.experiments import ENGINES, engine_version
    g = json.loads(GOLDEN.read_text())
    if compute(synthetic_cases()) != g["synthetic"] or compute(synthetic_cases(), tape=True) != g["synthetic"]:
        raise AssertionError("the golden record does not come out")
    doc = json.loads(ENGINES.read_text()) if ENGINES.exists() else dict(identical={})
    doc["identical"][engine_version()] = dict(proven=time.strftime("%Y-%m-%d", time.gmtime()), synthetic=len(g["synthetic"]), experiments=experiments)
    ENGINES.write_text(json.dumps(doc, indent=1))
    return f"{ENGINES}: {', '.join(doc['identical'])}"


def write() -> str:
    from .research.experiments import engine_version
    doc = dict(engine=engine_version(), synthetic=compute(synthetic_cases()), experiments=compute(experiment_cases()))
    GOLDEN.write_text(json.dumps(doc, indent=1))
    return f"{GOLDEN}: {len(doc['synthetic'])} synthetic runs, {len(doc['experiments'])} experiments"
