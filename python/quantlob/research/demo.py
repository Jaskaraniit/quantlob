"""DEMO DATA: the full study on a synthetic market. Kept apart from the real experiments: own registry, own ids, own results."""
from __future__ import annotations

import shutil

from .experiments import ROOT, Registry
from .lab import run_lab
from .study import run_study

NAME, HOME = "demo_SYNTH", ROOT / "demo"


def registry() -> Registry:
    return Registry(HOME / "experiments", prefix="DEMO")


def build_demo(log=print) -> None:
    """Everything here is regenerated from a seed, so starting over loses nothing."""
    from ..data.adapters import load_dataset
    if HOME.exists():
        shutil.rmtree(HOME)
    load_dataset(NAME, refresh=True)
    run_study(NAME, out=HOME / "results", registry=registry(), log=log)
    run_lab(NAME, registry=registry(), results=HOME / "results", log=log)
