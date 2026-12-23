"""Command line: python -m quantlob <command>"""
from __future__ import annotations

import argparse
import json


def main() -> None:
    ap = argparse.ArgumentParser(prog="quantlob", description="Limit order book simulation and market-making research")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("study", help="calibrate, select, freeze, then open the locked test window once")
    p.add_argument("datasets", nargs="+", help="for example lobster_MSFT bitstamp_btcusd")
    p.add_argument("--latency-ms", type=float, default=1.0)
    p.add_argument("--dry-run", action="store_true", help="rehearse on development data; does not touch the test window or the registry")
    p = sub.add_parser("lab", help="robustness, capacity, Monte Carlo and cross-excitation runs on development data (needs a finished study)")
    p.add_argument("datasets", nargs="+")
    p.add_argument("--fresh", action="store_true", help="run again although the stored results are up to date")
    p = sub.add_parser("demo", help="open the terminal on the synthetic market; makes that market and its study first if they are not there (no licensed data)")
    p.add_argument("--rebuild", action="store_true", help="make the synthetic market and its study again")
    p.add_argument("--no-serve", action="store_true", help="only make them")
    p.add_argument("--port", type=int, default=8765)
    p = sub.add_parser("cross", help="compare all studied markets: baselines, latency, queues, fees, transfer, generalization")
    p.add_argument("datasets", nargs="*")
    p.add_argument("--fresh", action="store_true", help="run markets again that are already stored")
    p = sub.add_parser("catalog", help="check the quality of every installed session")
    p = sub.add_parser("golden", help="write the regression record tests/golden.json")
    p.add_argument("--write", action="store_true", required=True, help="overwrite it; only when results are meant to change")
    p = sub.add_parser("prove", help="after a change of the C++ code: run every stored experiment again and compare all of it, bit for bit")
    p = sub.add_parser("report", help="write a report for every experiment, plus the summary and the terminal")
    p.add_argument("ids", nargs="*")
    p = sub.add_parser("compare", help="compare experiments")
    p.add_argument("ids", nargs="*")
    p = sub.add_parser("reproduce", help="re-run an experiment and check that every fill is identical")
    p.add_argument("id")
    p = sub.add_parser("terminal", help="build the terminal from stored results")
    p.add_argument("--out")
    p = sub.add_parser("serve", help="open the terminal with the engine behind it")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--public", action="store_true", help="read-only server for visitors: see docs/deployment.md")
    p.add_argument("--host", default="127.0.0.1", help="address to listen on, only with --public")
    p.add_argument("--site", help="folder of the built site, only with --public")
    p.add_argument("--live", action="store_true", help="public server: follow Bitstamp BTCUSD and ETHUSD")
    p.add_argument("--paper", action="store_true", help="public server: run paper strategies on them")
    p = sub.add_parser("live-report", help="recorded live sessions: compare with their replay and write the report (JSON, CSV, PDF)")
    p.add_argument("ids", nargs="*", help="session numbers; without one, all sessions are listed")
    sub.add_parser("live-bench", help="speed and stress test of the live chain on recorded messages; writes results/livebench.json")
    p = sub.add_parser("bench", help="benchmark on real and synthetic data")
    p = sub.add_parser("validate", help="models against what happened: fill probability, markout, volatility, queue, signal, spread; writes results/validation.json")
    p.add_argument("datasets", nargs="*")
    sub.add_parser("safety", help="search the complete source code for any way to send an order to an exchange; writes results/safety.json")
    p = sub.add_parser("check", help="run every test suite and record the result for the terminal")
    a = ap.parse_args()

    if a.cmd == "study":
        from .research.study import run_study
        for d in a.datasets:
            run_study(d, a.latency_ms, a.dry_run)
    elif a.cmd == "lab":
        from .research.lab import run_lab
        for d in a.datasets:
            run_lab(d, fresh=a.fresh)
    elif a.cmd == "demo":
        from .research.demo import HOME, build_demo
        if a.rebuild or not (HOME / "results/demo_SYNTH.json").exists():
            build_demo()
            from .terminal.export import SITE
            (SITE / "data/index.js").unlink(missing_ok=True)  # the terminal is built again with it
        if not a.no_serve:
            from .terminal.server import serve
            serve(a.port, demo=True)
    elif a.cmd == "cross":
        from .research.cross import run_cross
        print(json.dumps(run_cross(a.datasets or None, fresh=a.fresh)["answer"], indent=1))
    elif a.cmd == "catalog":
        from .data.catalog import catalog
        for k, r in catalog().items():
            print(f"{k:28s} {r['events']:>12,} events  {r['qa']}")
    elif a.cmd == "golden":
        from .regression import write
        print(write())
    elif a.cmd == "prove":
        from concurrent.futures import ProcessPoolExecutor
        from .regression import prove, record_proof
        with ProcessPoolExecutor(3, max_tasks_per_child=1) as ex:
            got = list(ex.map(prove, range(3), [3] * 3))
        good, bad = (sum(x) for x in zip(*got))
        print(f"{good} experiments identical, {bad} different")
        if bad:
            raise SystemExit(1)
        print(record_proof(good))
    elif a.cmd == "report":
        from .research import report
        if a.ids:
            print("\n".join(report.experiment_report(i) for i in a.ids))
        else:
            from .research.summary import write_summary
            from .terminal.export import build
            print(f"{len(report.write_all())} experiment reports")
            print(write_summary())
            print(build())
    elif a.cmd == "compare":
        from .research.experiments import Registry
        for r in Registry().compare(a.ids or None):
            print("  ".join(f"{k}={v:.3f}" if isinstance(v, float) else f"{k}={v}" for k, v in r.items() if k != "void") + ("  VOID" if r["void"] else ""))
    elif a.cmd == "reproduce":
        from .research.study import reproduce
        print(json.dumps(reproduce(a.id), indent=1))
    elif a.cmd == "terminal":
        from .terminal.export import build
        print(build(a.out))
    elif a.cmd == "serve":
        if a.public:
            from .terminal.public import serve as public
            public(a.port, a.host, a.site, a.live, a.paper)
        else:
            from .terminal.server import serve
            serve(a.port)
    elif a.cmd == "live-bench":
        from .live.bench import main
        main()
    elif a.cmd == "live-report":
        from .live.report import write
        from .live.sessions import Session, compare, recover, sessions
        from .research.modelcheck import session as modelcheck
        from .research.study import clean
        for i in a.ids:
            s = Session(i)
            print(f"{i}: {compare(s)['verdict']}")
            (s.folder / "model.json").write_text(json.dumps(clean(modelcheck(s))))
            print(f"{i}: {write(s)['minutes']:.1f} minutes, {s.folder}/report.pdf")
        if not a.ids:
            for i in recover():
                print(f"{i}: was cut off, recovered")
            for r in sessions():
                print(f"{r['id']:44s} {r['status']:10s} {r['events'] or 0:>10,} events  {r['compared'] or 'not compared yet'}")
    elif a.cmd == "bench":
        from .research.benchmark import run_benchmark
        print(json.dumps(run_benchmark(), indent=1))
    elif a.cmd == "validate":
        from .research.modelcheck import run
        run(a.datasets or None)
    elif a.cmd == "safety":
        from .safety import report
        x = report()
        for b in x["bad"]:
            print(f"{b['file']}:{b['line']}  {b['what']}")
        print(f"{x['files']} files, {x['lines']:,} lines, {len(x['calls'])} network calls, {len(x['addresses'])} addresses, all public market data")
        print(x["verdict"])
        raise SystemExit(0 if x["impossible"] and not x["gateway"] else 1)
    elif a.cmd == "check":
        from .research.check import run_checks
        raise SystemExit(run_checks())


if __name__ == "__main__":
    try:
        main()
    except (FileNotFoundError, FileExistsError, KeyError) as e:  # wrong name or missing data: a sentence, not a traceback
        raise SystemExit(f"quantlob: {e.args[0] if e.args and isinstance(e.args[0], str) else e}") from None
