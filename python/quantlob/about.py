"""Which QUANTLOB is this? Version, commit, build and hashes, for the terminal, `/health` and bug reports.

The commit comes from git, or from build/build.json in an image that was built without the git folder. Links are read from
CITATION.cff, so that the address of the project stands in one place.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import time
from functools import lru_cache

from . import __version__
from .published import HOME
from .research.experiments import ROOT, engine_version

BUILD = ROOT / "build" / "build.json"


@lru_cache(maxsize=1)
def commit() -> str:
    """Short commit, with a plus when files differ from it. "unknown" outside of git."""
    if BUILD.exists() and not (ROOT / ".git").exists():
        return json.loads(BUILD.read_text()).get("commit", "unknown")[:12]
    git = lambda *a: subprocess.run(["git", "-C", str(ROOT), *a], capture_output=True, text=True, timeout=10).stdout.strip()  # noqa: E731
    try:
        c = git("rev-parse", "--short=12", "HEAD")
        return (c + ("+" if git("status", "--porcelain", "--untracked-files=no") else "")) if c else "unknown"
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"


@lru_cache(maxsize=1)
def data_version() -> str:
    """Hash of the published results: equal hashes mean equal statistics."""
    h = hashlib.sha256()
    for f in sorted(HOME.glob("*.json")):
        h.update(f.name.encode() + f.read_bytes())
    return h.hexdigest()[:12]


@lru_cache(maxsize=1)
def links() -> dict:
    f = ROOT / "CITATION.cff"
    m = dict(re.findall(r'^(repository-code|url): "?([^"\n]+)"?', f.read_text(), re.M)) if f.exists() else {}
    return dict(github=m.get("repository-code"), site=m.get("url"))


def about() -> dict:
    return dict(version=__version__, commit=commit(), built=time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), engine=engine_version(), data=data_version(), links=links())


__all__ = ["about", "commit", "data_version", "links"]
