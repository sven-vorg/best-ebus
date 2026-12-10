"""Extend the one-day background traffic (e.g. BeST berlin.rou.gz) to the length of the simulation by
repeating the same 24 hours, optionally thinned to a share of the vehicles.
 
Day k replays the day shifted by k * 86400 s, the last (partial) day only up to the simulation end.
Cloned ids get the prefix "d<k>_". With density < 100 only that percentage of the entries is kept
(evenly spread: 50 -> every second, 30 -> 3 of 10); the same entries are kept on every day.
The source is read once; the output stays sorted by departure time, which SUMO needs when it reads lazily.
"""
from __future__ import annotations
 
import gzip
import logging
import os
import shutil
import xml.etree.ElementTree as ET
from contextlib import ExitStack
from fractions import Fraction
from math import ceil
from pathlib import Path
 
logger = logging.getLogger(__name__)
 
DAY = 86400
 
# tag -> (start-time attribute, end-time attribute or None)
TIME_TAGS = {
    "vehicle": ("depart", None),
    "trip": ("depart", None),
    "person": ("depart", None),
    "flow": ("begin", "end"),
}
 
 
def _open(path: Path, mode: str, level: int = 6):
    if str(path).endswith(".gz"):
        return gzip.open(path, mode, compresslevel=level, encoding="utf-8")
    return open(path, mode, encoding="utf-8")
 
 
def _shifted(elem: ET.Element, begin_attr: str, end_attr: str | None, offset: float, prefix: str) -> str:
    """Serialize elem as a clone shifted by offset; elem itself is left unchanged."""
    old = {a: elem.get(a) for a in ("id", begin_attr, end_attr) if a and elem.get(a) is not None}
    try:
        if "id" in old:
            elem.set("id", prefix + old["id"])
        for attr in (begin_attr, end_attr):
            if attr in old:
                elem.set(attr, f"{float(old[attr]) + offset:.2f}")
        return ET.tostring(elem, encoding="unicode")
    finally:
        for attr, value in old.items():
            elem.set(attr, value)
 
 
def extend_traffic(in_path: Path, out_path: Path, end: int, density: float = 100) -> tuple[int, int]:
    """Write the traffic of in_path repeated daily until end [s] to out_path (.rou.gz or .rou.xml),
    keeping density percent of the entries. Returns (original entries kept, clones)."""
    share = Fraction(str(density)) / 100
    if not 0 < share <= 1:
        raise ValueError(f"density must be in (0, 100], got {density}")
    num, den = share.numerator, share.denominator
 
    in_path, out_path = Path(in_path), Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # day k replays the departures in [0, hi) of the original day shifted by k * DAY
    windows = {k: float(min(DAY, end - k * DAY)) for k in range(1, ceil(end / DAY))}
    part_path = out_path.with_name(f"{out_path.stem}.part{out_path.suffix}")  # renamed when complete
    tmp_paths = {k: out_path.with_name(f"{out_path.stem}.day{k}.tmp{out_path.suffix}") for k in windows}
    n_seen = n_kept = n_cloned = 0
 
    try:
        with _open(in_path, "rt") as fin, _open(part_path, "wt") as fout, ExitStack() as stack:
            tmps = {k: stack.enter_context(_open(p, "wt", level=1)) for k, p in tmp_paths.items()}
            context = ET.iterparse(fin, events=("start", "end"))
            _, root = next(context)  # consume the <routes ...> start tag
            fout.write('<?xml version="1.0" encoding="UTF-8"?>\n<routes>\n')
 
            depth = 0
            for event, elem in context:
                if event == "start":
                    depth += 1
                    continue
                if depth == 1:  # direct child of <routes>
                    keep = True
                    begin_attr, end_attr = TIME_TAGS.get(elem.tag, (None, None))
                    try:
                        t = float(elem.get(begin_attr)) if begin_attr else None
                    except (TypeError, ValueError):  # no time or e.g. depart="triggered": always kept
                        t = None
                    if t is not None:
                        keep = (n_seen + 1) * num // den > n_seen * num // den  # density filter
                        n_seen += 1
                        if keep:
                            for k, hi in windows.items():
                                if 0 <= t < hi:
                                    tmps[k].write(_shifted(elem, begin_attr, end_attr, k * DAY, f"d{k}_"))
                                    tmps[k].write("\n")
                                    n_cloned += 1
                    if keep:
                        fout.write(ET.tostring(elem, encoding="unicode"))
                        fout.write("\n")
                        n_kept += 1
                        if n_kept % 200_000 == 0:
                            logger.info("  ...kept %s entries, cloned %s", f"{n_kept:,}", f"{n_cloned:,}")
                    elem.clear()
                    root.clear()
                depth -= 1
 
            stack.close()  # flush the day files, then append them in order
            for k in sorted(tmp_paths):
                with _open(tmp_paths[k], "rt") as ftmp:
                    shutil.copyfileobj(ftmp, fout)
            fout.write("</routes>\n")
        os.replace(part_path, out_path)  # a half-written file must never look finished
    finally:
        for p in (part_path, *tmp_paths.values()):
            p.unlink(missing_ok=True)
 
    logger.info("Traffic until %s s (%s%% of the vehicles) written to %s (%s entries, %s clones)",
                end, f"{density:g}", out_path, f"{n_kept:,}", f"{n_cloned:,}")
    return n_kept, n_cloned
 