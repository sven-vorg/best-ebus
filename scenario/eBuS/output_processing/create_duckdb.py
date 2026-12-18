"""Build a DuckDB database from the simulation output. Not part of the pipeline (ebus_main.py) and not run on the
HPC: run it locally on the runs you want to analyse, after unpacking their archive and merge_output.py.

Every file of a run folder <scenario>_run_<run_id>/ adds its rows to the table multirun_<type> (the names the
analysis notebooks query), with the columns scenario and run_id added:
  multirun_<type>.parquet                 merged by the pipeline (output_processing/merge_output.py), with seed
  <seed>_multirun_<type>.<csv|parquet>    per seed, older runs (also in a <seed>_directory/); seed is added

Usage:
    python create_duckdb.py                                    # every run in the output folder
    python create_duckdb.py <output folder or one run folder> --db results.duckdb
"""
from __future__ import annotations

import argparse
import logging
import re
import sys
from datetime import datetime
from pathlib import Path

import duckdb

# run directly: the folder containing paths.py must be on sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from paths import DATABASE_DIR, SUMO_OUTPUT_DIR  # noqa: E402

logger = logging.getLogger(__name__)

RUN_DIR_PATTERN = re.compile(r"^(?P<scenario>.+?)_run_(?P<run_id>.+)$")
SEED_FILE_PATTERN = re.compile(r"^(?P<seed>\d+)_multirun_(?P<type>.+)$")
MERGED_FILE_PATTERN = re.compile(r"^multirun_(?P<type>.+)$")

# file extension -> DuckDB table function used to read it
READERS = {
    ".csv": "read_csv_auto",
    ".parquet": "read_parquet",
}


def run_folder(data_file: Path, root: Path) -> re.Match | None:
    """The <scenario>_run_<run_id> folder the file belongs to (the nearest one up to root), as a match."""
    for folder in data_file.parents:
        if match := RUN_DIR_PATTERN.match(folder.name):
            return match
        if folder == root:
            return None
    return None


def import_files_into_db(output_dir: Path, db_file: Path) -> int:
    """Import every output file below output_dir into the new database db_file. Returns the number of files."""
    output_dir, db_file = Path(output_dir).resolve(), Path(db_file)
    if db_file.exists():
        raise FileExistsError(f"{db_file} exists; importing again would duplicate its rows. Choose another --db.")
    db_file.parent.mkdir(parents=True, exist_ok=True)

    # DuckDB 2.x writes storage version 999 by default ("latest"), which older readers
    # (e.g. the VS Code DuckDB extension, max. storage version 68) cannot open.
    # v1.5.0 -> storage version 68. Only applies when the file is newly created.
    con = duckdb.connect(str(db_file), config={"storage_compatibility_version": "v1.5.0"})
    imported = 0
    try:
        for data_file in sorted(f for f in output_dir.rglob("*") if f.suffix.lower() in READERS):
            run_match = run_folder(data_file, output_dir)
            seed_match = SEED_FILE_PATTERN.match(data_file.stem)
            merged_match = MERGED_FILE_PATTERN.match(data_file.stem) if data_file.suffix.lower() == ".parquet" else None
            if not run_match or not (seed_match or merged_match):
                continue  # e.g. pv_dates.csv, pv_missing_*.csv
            reader = READERS[data_file.suffix.lower()]
            params = [run_match["scenario"], run_match["run_id"]]
            if seed_match:
                output_type = seed_match["type"]
                select = f"SELECT *, ? AS scenario, ? AS run_id, ? AS seed FROM {reader}(?)"
                params.append(int(seed_match["seed"]))
            else:  # merged: has the seed column already
                output_type = merged_match["type"]
                select = f"SELECT *, ? AS scenario, ? AS run_id FROM {reader}(?)"
            params.append(str(data_file))
            table = "multirun_" + re.sub(r"[^a-zA-Z0-9_]", "_", output_type)
            exists = con.execute(
                "SELECT COUNT(*) FROM information_schema.tables WHERE table_name = ?", [table]
            ).fetchone()[0] > 0
            if exists:
                con.execute(f'INSERT INTO "{table}" BY NAME {select}', params)
            else:
                con.execute(f'CREATE TABLE "{table}" AS {select}', params)
            imported += 1
            logger.info("Imported %s -> %s (scenario=%s, run=%s)", data_file, table,
                        run_match["scenario"], run_match["run_id"])
    finally:
        con.close()
    return imported


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("output_dir", nargs="?", default=str(SUMO_OUTPUT_DIR),
                        help="output folder or a single run folder (default: %(default)s)")
    parser.add_argument("--db", default=str(DATABASE_DIR / f"ebus_{datetime.now():%Y%m%d_%H%M%S}.duckdb"),
                        help="new database file (default: %(default)s)")
    args = parser.parse_args()
    count = import_files_into_db(Path(args.output_dir), Path(args.db))
    logger.info("%s files imported into %s", count, args.db)
