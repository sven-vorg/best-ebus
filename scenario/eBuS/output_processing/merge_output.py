"""Merge the per-seed SUMO output of a scenario run into one parquet file per output type.

Runs locally, after the run's archive was transferred from the HPC and unpacked (see archive_output.py):
    python output_processing/merge_output.py <unpacked folder or one run folder>

SUMO writes <seed>_multirun_<type>.<parquet|csv|xml> per seed into the run folder <scenario>_run_<run_id>/.
merge_run
  1. converts the xml outputs to csv (SUMO's xml2csv, needs SUMO_HOME),
  2. writes all seeds of each type into multirun_<type>.parquet with an added seed column
     (multirun_<type> is also the table name in create_duckdb.py and the analysis),
  3. checks that the merged file has as many rows as its inputs, and only then deletes the per-seed files.

Safe to repeat, e.g. after an interruption: an output type whose per-seed files are gone has been merged already.
"""
from __future__ import annotations

import argparse
import logging
import os
import re
import shutil
import sys
from pathlib import Path

import duckdb

# run directly: the folder containing output_processing/ must be on sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from output_processing.xml2csv import xml2csv  # noqa: E402

logger = logging.getLogger(__name__)

SEED_FILE = re.compile(r"^(?P<seed>\d+)_multirun_(?P<type>.+)\.(?P<ext>parquet|csv|xml)$")
MERGED_PREFIX = "multirun_"
READERS = {".parquet": "read_parquet", ".csv": "read_csv_auto"}


def _sql_str(value: str | Path) -> str:
    """value as SQL string literal (for statements that take no parameters, like COPY and SET)."""
    return "'" + str(value).replace("'", "''") + "'"


def merge_run(run_dir: Path, seeds: list[int], threads: int = 1) -> list[Path]:
    """Merge the per-seed output files in run_dir (see module doc). seeds: all seeds of the scenario; an output
    type that lacks one of them raises before anything is deleted. Returns the merged files written now."""
    run_dir = Path(run_dir)
    xml2csv(run_dir, threads)  # <name>.xml -> <name>.csv next to it

    # output type -> seed -> its files (an xml output has its xml and the csv made from it)
    groups: dict[str, dict[int, list[Path]]] = {}
    for path in run_dir.iterdir():
        if match := SEED_FILE.match(path.name):
            groups.setdefault(match["type"], {}).setdefault(int(match["seed"]), []).append(path)

    tmp_dir = run_dir / ".merge_tmp"  # DuckDB spills here if the memory limit is reached
    con = duckdb.connect()
    con.execute(f"SET threads = {max(1, threads)}")
    con.execute(f"SET temp_directory = {_sql_str(tmp_dir)}")

    merged: list[Path] = []
    try:
        for output_type, by_seed in sorted(groups.items()):
            target = run_dir / f"{MERGED_PREFIX}{output_type}.parquet"
            missing = sorted(set(seeds) - set(by_seed))
            if missing and target.exists():
                # interrupted while deleting: the merged file is complete (it only gets its name when it is)
                for f in (f for files in by_seed.values() for f in files):
                    f.unlink()
                logger.info("%s: removed per-seed %s files left over from an earlier merge", run_dir.name, output_type)
                continue
            if missing:
                raise FileNotFoundError(f"{run_dir.name}: {output_type} output missing for seeds {missing}; "
                                        "nothing of it merged or deleted")
            # the file to read per seed: parquet or csv (the csv of an xml output)
            data = {seed: next(f for f in files if f.suffix in READERS) for seed, files in sorted(by_seed.items())}
            to_delete = [f for files in by_seed.values() for f in files]

            nonempty = {seed: f for seed, f in data.items() if f.stat().st_size > 0}
            if len(nonempty) < len(data):
                logger.warning("%s: %s is empty for seeds %s", run_dir.name, output_type,
                               sorted(set(data) - set(nonempty)))
            if not nonempty:
                logger.warning("%s: %s is empty for every seed, no %s written", run_dir.name, output_type, target.name)
            else:
                selects = [f"SELECT *, {seed} AS seed FROM {READERS[f.suffix]}({_sql_str(f)})"
                           for seed, f in nonempty.items()]
                rows_in = sum(con.execute(f"SELECT count(*) FROM {READERS[f.suffix]}({_sql_str(f)})").fetchone()[0]
                              for f in nonempty.values())
                tmp = target.with_name(target.name + ".tmp")
                con.execute(f"COPY ({' UNION ALL BY NAME '.join(selects)}) TO {_sql_str(tmp)} "
                            "(FORMAT parquet, COMPRESSION zstd)")
                rows_out = con.execute(f"SELECT count(*) FROM read_parquet({_sql_str(tmp)})").fetchone()[0]
                if rows_out != rows_in:
                    tmp.unlink()
                    raise RuntimeError(f"{run_dir.name}: {target.name} has {rows_out} rows, its inputs {rows_in}; "
                                       "per-seed files kept")
                os.replace(tmp, target)  # a half-written file never carries the final name
                merged.append(target)
                logger.info("%s: %s seeds -> %s (%s rows)", run_dir.name, len(nonempty), target.name, f"{rows_out:,}")
            for f in to_delete:
                f.unlink()
    finally:
        con.close()
        shutil.rmtree(tmp_dir, ignore_errors=True)
    return merged


RUN_DIR = re.compile(r"^.+?_run_.+$")
COMPLETED_SEEDS_NAME = "completed_seeds.txt"  # written by ebus_main.py, one finished seed per line


def merge_folder(folder: Path, threads: int) -> None:
    """Merge every run folder <scenario>_run_<run_id>/ in folder (or folder itself, if it is one). The seeds of a
    run are those in its completed_seeds.txt."""
    run_dirs = [folder] if RUN_DIR.match(folder.name) else sorted(
        d for d in folder.iterdir() if d.is_dir() and RUN_DIR.match(d.name))
    if not run_dirs:
        raise FileNotFoundError(f"No run folder <scenario>_run_<run_id> in {folder}")
    for run_dir in run_dirs:
        seeds_file = run_dir / COMPLETED_SEEDS_NAME
        if not seeds_file.is_file():
            logger.warning("%s: no %s, skipped (older run or not finished)", run_dir.name, COMPLETED_SEEDS_NAME)
            continue
        seeds = sorted({int(s) for s in seeds_file.read_text(encoding="utf-8").split()})
        merged = merge_run(run_dir, seeds, threads)
        logger.info("%s: %s", run_dir.name, ", ".join(p.name for p in merged) or "nothing left to merge")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", help="unpacked archive (or output folder) with run folders, or one run folder")
    parser.add_argument("--threads", type=int, default=os.process_cpu_count() or 1,
                        help="parallel conversions and DuckDB threads (default: %(default)s)")
    args = parser.parse_args()
    merge_folder(Path(args.folder), args.threads)
