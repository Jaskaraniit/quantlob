"""Make the public edition of the results from a complete local project. python scripts/publish_results.py PATH_TO_LOCAL_PROJECT

What may leave the computer that holds the exchange data:
    yes   configurations, hashes, seeds, totals, averages, distributions, P&L paths of our own simulated orders
    no    messages, orders, books, trades, quotes and every series of prices

The complete project has to have a built terminal (`python -m quantlob terminal`), because its documents are what is published. The
script copies them to results/published/, leaves out what is not allowed, and refuses to write anything that still looks like a price
series. tests/test_public.py repeats that search on the files in the repository.
"""
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from quantlob.published import HOME, NOT_PUBLIC, series_of_prices, without  # noqa: E402


def terminal(path: Path) -> dict:
    t = path.read_text()
    return json.loads(t[t.index("{"):t.rindex("}") + 1])


def save(path: Path, doc: dict) -> int:
    """One line per entry of the first level: small, and still readable as a difference."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{\n" + ",\n".join(f"{json.dumps(k)}: {json.dumps(v, separators=(',', ':'), ensure_ascii=False)}" for k, v in doc.items()) + "\n}\n")
    return path.stat().st_size


def main(src: Path) -> None:
    data = src / "terminal" / "data"
    index = terminal(data / "index.js")
    if HOME.exists():
        shutil.rmtree(HOME)
    metas, total = [], 0
    for m in index["datasets"]:
        if m["demo"]:
            continue
        doc = without(terminal(data / f"doc/{m['name']}.js"))
        if found := series_of_prices(doc, m["stats"]["price"], m["instrument"]["tick"]):
            raise SystemExit(f"{m['name']}: this looks like a series of prices: {found}")
        total += save(HOME / f"{m['name']}.json", doc)
        metas.append({k: v for k, v in m.items() if k not in ("on_disk", "bytes", "free")})
    cross = without(terminal(data / "cross.js"))
    for m in metas:
        if found := series_of_prices(cross["markets"][m["name"]], m["stats"]["price"], m["instrument"]["tick"]):
            raise SystemExit(f"cross-market study, {m['name']}: this looks like a series of prices: {found}")
    total += save(HOME / "cross.json", cross)
    names = {m["market"] for m in metas}
    total += save(HOME / "index.json", dict(engine=index["engine"], not_public=NOT_PUBLIC, datasets=metas, markets=[x for x in index["universe"]["markets"] if x["symbol"] in names], catalog={k: v for k, v in terminal(data / "catalog.js").items() if not k.startswith("demo")}))
    # the registry: every experiment with its configuration and digest, and the ledger of the locked tests
    for f in sorted((src / "experiments").glob("*/experiment.json")):
        to = ROOT / "experiments" / f.parent.name / f.name
        to.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(f, to)
    ledger = json.loads((src / "experiments/test_lock.json").read_text())
    for e in ledger:  # who opened which window, when, with which configuration, and which runs came out; the runs themselves are above
        r = e["result"]
        e["result"] = dict(window=r["window"], experiments=r["experiments"], baseline={f: dict(experiment=x["experiment"]) for f, x in r.get("baseline", {}).items()})
    (ROOT / "experiments/test_lock.json").write_text(json.dumps(ledger, indent=1))
    for f in ("benchmark", "comparison", "livebench", "validation", "tests", "safety"):
        shutil.copy(src / f"results/{f}.json", ROOT / f"results/{f}.json")
    print(f"{len(metas)} studies, {total / 1e6:.1f} MB in {HOME.relative_to(ROOT)}")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
