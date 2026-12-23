import os
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / os.environ.get("QL_PYTHON", "python")))  # `make asan` points this to a sanitized build

from quantlob import _core  # noqa: E402

ADD, CANCEL, MODIFY, EXECUTE, TRADE, CLEAR = 1, 2, 3, 4, 5, 6
B, A = 1, -1


def ev(*rows):
    """rows: (ts, type, id, side, price, qty[, flags])"""
    out = np.zeros(len(rows), dtype=_core.event_dtype)
    for i, r in enumerate(rows):
        out[i] = (r[0], r[2], r[4], r[5], r[1], r[3], r[6] if len(r) > 6 else 0, 0)
    return out


@pytest.fixture(scope="session")
def synth():
    """A synthetic market as normalized events (clearly labelled: not real data)."""
    def make(seed=1, n=20000, **kw):
        cmds = _core.generate_flow(dict(seed=seed, n=n, **kw))
        return cmds, _core.run_commands(cmds)[0]
    return make


@pytest.fixture(scope="session")
def msft():
    """45 real minutes of MSFT, skipped when the LOBSTER sample is not downloaded."""
    from quantlob.data.adapters import load_dataset
    try:
        ds = load_dataset("lobster_MSFT")
    except FileNotFoundError:
        pytest.skip("LOBSTER sample not downloaded")
    return ds
