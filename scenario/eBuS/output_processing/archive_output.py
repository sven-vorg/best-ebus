"""Pack the output folders of a finished run into one archive, ready to transfer from the HPC.

One uncompressed tar: most of the output is parquet, which is compressed already, and compressing tens of GB
would take long on one core for little gain. The folders are deleted only once the archive is complete and
checked, so /scratch holds one large file per run instead of many small ones.

The output is archived as SUMO wrote it; merging and the database happen locally after the transfer:
    tar -xf ebus_<run_id>.tar
    python output_processing/merge_output.py <unpacked folder>
    python output_processing/create_duckdb.py <unpacked folder> --db database/eBuS.duckdb
"""
from __future__ import annotations

import logging
import os
import shutil
import tarfile
from pathlib import Path

logger = logging.getLogger(__name__)

COPY_BUFFER = 16 * 1024 * 1024  # large blocks: much faster on a parallel file system than tarfile's default


def archive_run(run_dirs: list[Path], archive: Path) -> Path:
    """Write run_dirs (each as a top-level folder) into archive, check it and delete the folders.
    Written under a temporary name first, so a half-written archive never carries the final name."""
    expected = {
        f"{run_dir.name}/{path.relative_to(run_dir).as_posix()}": path.stat().st_size
        for run_dir in run_dirs
        for path in sorted(run_dir.rglob("*"))
        if path.is_file()
    }
    tmp = archive.with_name(archive.name + ".part")
    with tarfile.open(tmp, "w", copybufsize=COPY_BUFFER) as tar:
        for run_dir in run_dirs:
            tar.add(run_dir, arcname=run_dir.name)
    with tarfile.open(tmp, "r") as tar:
        archived = {m.name: m.size for m in tar.getmembers() if m.isfile()}
    if archived != expected:
        tmp.unlink()
        raise RuntimeError(f"Archive check failed for {archive.name}: "
                           f"{sorted(set(expected) ^ set(archived))[:5]} differ; output folders kept")
    os.replace(tmp, archive)
    for run_dir in run_dirs:
        shutil.rmtree(run_dir)
    logger.info("%s files (%.1f GB) archived to %s, output folders removed",
                len(expected), archive.stat().st_size / 1e9, archive)
    return archive
