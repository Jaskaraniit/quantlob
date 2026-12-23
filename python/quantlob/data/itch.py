"""NASDAQ TotalView-ITCH 5.0 day files -> one normalized session per stock.

    python -m quantlob.data.itch 2025-12-08 MSFT NVDA        from Nasdaq's public sample server
    python -m quantlob.data.itch 2025-12-08 MSFT --file S120825-v50.txt.gz

A day is 5 to 18 GB, so the file is streamed: downloaded in ranges, unpacked, filtered, and never stored. The gzip checksum at its
end proves that nothing was lost. The files are Nasdaq's; no license to pass them on comes with them. See docs/data.md.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import time
import urllib.request
import zlib
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from http.client import HTTPException
from pathlib import Path
from typing import Iterator

from .. import _core
from .dataset import SEC, Dataset, Instrument

SERVER = "https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/"
FOLD = 9 * 3600 + 20 * 60  # orders entered before 09:20 become the opening book
LAST = 16 * 3600 + 5 * 60
DATA = Path(__file__).resolve().parents[3] / "data"


def midnight(day: str) -> int:
    """Exchange-local midnight as ns since 1970 on a clock that never changes: date and time of day are plain arithmetic, and
    sessions of different days can never overlap."""
    return (dt.date.fromisoformat(day) - dt.date(1970, 1, 1)).days * 86400 * SEC


def file_name(day: str) -> str:
    d = dt.date.fromisoformat(day)
    return f"S{d:%m%d%y}-v50.txt.gz"


def download(url: str, connections: int = 12, piece: int = 4 << 20, ahead: int = 96, slow_s: float = 12, log=print) -> Iterator[bytes]:
    """The file in order, fetched as parallel ranges. At most `ahead` pieces wait in memory. The server lets some connections hang,
    so a request has a deadline, and a piece that everything waits for is asked for a second time while the first request runs on."""
    def ask(rng: str) -> tuple[bytes, dict]:
        err: Exception = OSError("no answer")
        for k in range(12):
            try:
                end = time.monotonic() + 40
                with urllib.request.urlopen(urllib.request.Request(url, headers={"Range": rng, "User-Agent": "python-urllib/3"}), timeout=8) as r:
                    out = bytearray()
                    while b := r.read(1 << 18):
                        out += b
                        if time.monotonic() > end:
                            raise OSError("too slow")
                    return bytes(out), dict(r.headers)
            except (OSError, HTTPException) as e:
                err = e
                time.sleep(min(10, 0.5 * 1.6**k))
        raise OSError(f"{url}: {err}")
    size = int(ask("bytes=0-0")[1]["Content-Range"].split("/")[1])
    n, t0, got, twice = -(-size // piece), time.time(), 0, 0

    def part(i: int) -> bytes:
        want = min(size, (i + 1) * piece) - i * piece
        for _ in range(6):
            b = ask(f"bytes={i * piece}-{i * piece + want - 1}")[0]
            if len(b) == want:
                return b
        raise OSError(f"{url}: piece {i} stays incomplete")
    with ThreadPoolExecutor(connections) as ex, ThreadPoolExecutor(4) as spare:
        jobs, nxt = {}, 0
        for i in range(n):
            while nxt < n and nxt < i + ahead:
                jobs[nxt] = ex.submit(part, nxt)
                nxt += 1
            f = [jobs.pop(i)]
            while not (done := wait(f, timeout=slow_s, return_when=FIRST_COMPLETED)[0]):
                if len(f) < 4:
                    f.append(spare.submit(part, i))
                    twice += 1
            b = next(iter(done)).result()
            got += len(b)
            if i % 128 == 127 or i == n - 1:
                log(f"  {got / 1e9:.2f} of {size / 1e9:.2f} GB, {got / 1e6 / (time.time() - t0):.0f} MB/s, {twice} pieces asked twice", flush=True)
            yield b


def pieces(path: Path, piece: int = 8 << 20) -> Iterator[bytes]:
    with open(path, "rb") as f:
        while b := f.read(piece):
            yield b


def read_day(stream: Iterator[bytes], day: str, symbols: list[str], source: str) -> list[Dataset]:
    base = midnight(day)
    p = _core.ItchParser(list(symbols), base, base + LAST * SEC)
    z = zlib.decompressobj(31)
    for b in stream:
        while b:
            try:
                p.feed(z.decompress(b))
            except zlib.error as e:
                raise ValueError(f"{source}: the file is damaged ({e}); nothing was stored") from e
            b = z.unused_data
            if z.eof and b:  # several gzip members in one file
                z = zlib.decompressobj(31)
            elif z.eof:
                break
    if not z.eof or p.left_over:
        raise ValueError(f"{source}: the file ends early; its checksum could not be verified")
    system = [(c, int(t)) for c, t in p.system]
    hours = {c: t for c, t in system}
    out = []
    for s in symbols:
        ev, q = p.take(s)
        if not q["listed"] or not len(ev):
            print(f"  {s}: not in this file")
            continue
        raw = len(ev)
        ev = _core.slice_events(ev, base + FOLD * SEC, base + LAST * SEC)
        q["halts"] = [[int(t), c] for t, c in q["halts"]]
        q |= dict(day=day, messages=raw, folded=raw - len(ev), market_open=hours.get("Q"), market_close=hours.get("M"), checksum="gzip CRC verified")
        out.append(Dataset(f"itch_{s}_{day}", ev, Instrument(s, 100, 1e4), int(ev["ts"][0]), int(ev["ts"][-1]), source=source, meta=q))
    return out


def fetch(day: str, symbols: list[str], file: Path | None = None, root: Path = DATA, connections: int = 12) -> list[Dataset]:
    have = [s for s in symbols if (root / "normalized" / f"itch_{s}_{day}.json").exists()]
    if have:
        print(f"  already installed: {', '.join(have)}")
        symbols = [s for s in symbols if s not in have]
        if not symbols:
            return []
    busy = root / "normalized" / f".itch_{day}.busy"
    if busy.exists() and Path(f"/proc/{busy.read_text() or 0}").exists():
        print(f"  {day} is being fetched by process {busy.read_text()}")
        return []
    busy.write_text(str(os.getpid()))
    name = file_name(day)
    stream = pieces(file) if file else download(SERVER + name, connections)
    out = read_day(stream, day, symbols, f"Nasdaq TotalView-ITCH 5.0 sample, {name}")
    for d in out:
        d.save(root / "normalized")
        print(f"  {d.name}: {len(d):,} events, {d.events.nbytes / 1e6:.0f} MB", flush=True)
    busy.write_text("")
    return out


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    a.add_argument("day", help="YYYY-MM-DD")
    a.add_argument("symbols", nargs="+")
    a.add_argument("--file", type=Path)
    a.add_argument("--connections", type=int, default=12)
    x = a.parse_args()
    t = time.time()
    fetch(x.day, x.symbols, x.file, connections=x.connections)
    print(f"{x.day}: {time.time() - t:.0f} s, {os.getpid()}")
