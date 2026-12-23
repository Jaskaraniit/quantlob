"""Binary packs for the browser.

A pack is one plain script: QL.pack(name, header, base64). The payload is a gzip stream of all arrays. Every array is stored as
byte planes (all lowest bytes first, then all second bytes, ...), which roughly halves the size of slowly changing numbers.
Plain scripts load from disk, from the local server and inside a published page, where fetch() would not always be allowed.
"""
from __future__ import annotations

import base64
import gzip
import json
from pathlib import Path

import numpy as np

KINDS = {"u8": np.uint8, "u16": np.uint16, "u32": np.uint32, "i32": np.int32, "f32": np.float32, "f64": np.float64}


def encode(arrays: dict[str, tuple[str, np.ndarray]]) -> tuple[list, bytes]:
    head, body, at = [], [], 0
    for name, (kind, a) in arrays.items():
        x = np.ascontiguousarray(a)
        if kind[0] in "ui" and len(x) and (x.min() < np.iinfo(KINDS[kind]).min or x.max() > np.iinfo(KINDS[kind]).max):
            raise OverflowError(f"{name}: values {x.min()}..{x.max()} do not fit {kind}")
        x = x.astype(np.dtype(KINDS[kind]).newbyteorder("<"))
        raw = x.reshape(-1).view(np.uint8).reshape(-1, x.itemsize).T.tobytes()
        head.append([name, kind, int(x.size), at])
        body.append(raw)
        at += len(raw)
    return head, b"".join(body)


def pack_text(name: str, arrays: dict[str, tuple[str, np.ndarray]], level: int = 7, **info) -> str:
    head, body = encode(arrays)
    data = base64.b64encode(gzip.compress(body, level, mtime=0)).decode()
    return f"QL.pack({json.dumps(name)},{json.dumps(info | {'arrays': head, 'bytes': len(body)}, separators=(',', ':'))},\"{data}\");\n"


def write_pack(path: Path, name: str, arrays: dict[str, tuple[str, np.ndarray]], **info) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(pack_text(name, arrays, **info))
    return path.stat().st_size


def write_doc(path: Path, name: str, doc) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"QL.doc({json.dumps(name)},{json.dumps(doc, separators=(',', ':'))});\n")
    return path.stat().st_size
