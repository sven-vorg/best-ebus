"""Run SUMO simulations via libsumo (or TraCI), one per job (scenario and seed), optionally with blocked depot charging.

The blocking itself lives in simulation.depot_charging_control; this module starts, steps and closes the simulations.
A job carries everything its simulation needs, so the base sumocfg is never edited and jobs of different
scenarios can run side by side in one process pool.
"""
from __future__ import annotations

import logging
import os
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping

from lxml import etree

# prefer the tools of the own SUMO build (with the stationary energy storage) over installed packages
sys.path.insert(0, os.path.join(os.environ["SUMO_HOME"], "tools"))
try:
    import libsumo as traci
except ImportError:
    import traci

from simulation.depot_charging_control import block_until_buses_left, bus_ids

logger = logging.getLogger(__name__)

LOG_FORMAT = "%(asctime)s [%(levelname)s] %(message)s"  # of the pipeline (ebus_main) and its worker processes

# input lists of the sumocfg that a job can override -> command line option
INPUT_OPTIONS = {"route-files": "--route-files", "additional-files": "--additional-files"}

JobKey = tuple[str, int]  # (scenario, seed)


@dataclass(frozen=True)
class Job:
    """One simulation: one seed of one scenario."""
    scenario: str
    seed: int
    sumocfg: Path                       # base sumocfg, shared by all jobs
    vehicles_file: Path                 # vehicles of the scenario (for the depot charging block)
    file_overrides: Mapping[str, Path]  # file name in the sumocfg -> file to use instead
    end: int                            # simulation end [s]
    output_prefix: Path                 # prepended to the name of every output file
    block_depot_charging: bool
    sumo_binary: str

    @property
    def key(self) -> JobKey:
        return self.scenario, self.seed


def parse_seeds(seeds: str) -> list[int]:
    """Seeds as space-separated list ("70 67 75") or as "start:stop" range ("0:100", stop excluded)."""
    if ":" in seeds:
        start, stop = map(int, seeds.split(":"))
        return list(range(start, stop))
    return [int(seed) for seed in seeds.split()]


def overridden_inputs(sumocfg: Path, overrides: Mapping[str, Path]) -> dict[str, str]:
    """The route-files and additional-files lists of the sumocfg as command line options, with every entry whose
    file name is a key of overrides replaced by the given file (all paths absolute). Everything else the sumocfg
    lists (bus stops, other additional files, ...) stays as it is.
    Raises if an override matches no entry, since it would silently do nothing."""
    sumocfg = Path(sumocfg).resolve()
    root = etree.parse(str(sumocfg)).getroot()
    unused = set(overrides)
    options: dict[str, str] = {}
    for tag, option in INPUT_OPTIONS.items():
        element = root.find(f".//{tag}")
        if element is None:
            continue
        # paths in a sumocfg are relative to the sumocfg; entries are separated by commas and/or whitespace
        entries = [(sumocfg.parent / entry).resolve() for entry in element.get("value").replace(",", " ").split()]
        replaced = []
        for entry in entries:
            if entry.name in overrides:
                unused.discard(entry.name)
                entry = Path(overrides[entry.name]).resolve()
            replaced.append(str(entry))
        options[option] = ",".join(replaced)
    if unused:
        raise ValueError(f"{sorted(unused)} not found in route-files or additional-files of {sumocfg}")
    return options


def build_command(job: Job) -> list[str]:
    """Command line for one simulation run."""
    # SUMO inserts the prefix after the directory of each output file (the sumocfg directory for plain file names
    # in the sumocfg), so an absolute prefix ends up appended to the sumocfg path: it has to be relative to it
    prefix = Path(os.path.relpath(job.output_prefix, job.sumocfg.parent)).as_posix()
    cmd = [
        job.sumo_binary,
        "-c", str(job.sumocfg),
        "--seed", str(job.seed),
        "--end", str(job.end),
        "--output-prefix", prefix,
    ]
    for option, value in overridden_inputs(job.sumocfg, job.file_overrides).items():
        cmd += [option, value]
    return cmd


def run(job: Job) -> float | None:
    """Run one simulation; the working directory is the directory of the sumocfg.
    Returns the time [s] at which the depot charging was restored, None without blocking."""
    label = f"{job.scenario} seed {job.seed}"
    # everything that needs the caller's relative paths happens before the chdir
    cmd = build_command(job)
    buses = bus_ids(job.vehicles_file) if job.block_depot_charging else set()
    job.output_prefix.parent.mkdir(parents=True, exist_ok=True)
    logger.info("%s: %s", label, " ".join(cmd))

    os.chdir(job.sumocfg.parent)
    traci.start(cmd)
    end = traci.simulation.getEndTime()

    restored_at = block_until_buses_left(buses, job.seed) if job.block_depot_charging else None

    # rest of the simulation without any interaction
    if traci.simulation.getTime() < end:
        traci.simulationStep(end)
    traci.close()
    logger.info("%s: simulation finished.", label)
    return restored_at


def _init_worker() -> None:
    """Logging of a worker process: with the spawn / forkserver start methods (Windows, Linux from Python 3.14)
    a worker does not run the caller's logging setup, so its messages would be lost."""
    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT)


def run_jobs(
        jobs: list[Job], max_workers: int, on_done: Callable[[Job], None] | None = None,
) -> tuple[dict[JobKey, float | None], dict[JobKey, Exception]]:
    """Run all jobs, up to max_workers in parallel (separate processes, as libsumo allows only one simulation
    per process; each job gets a fresh process). A failing job is logged, the other jobs still finish.
    on_done is called in this process right after each job that finished without error.
    Returns ({job key: time the depot charging was restored}, {job key: error}) for finished and failed jobs."""
    logger.info("Running %s jobs with %s (%s parallel).", len(jobs), traci.__name__, max_workers)
    results: dict[JobKey, float | None] = {}
    errors: dict[JobKey, Exception] = {}
    with ProcessPoolExecutor(max_workers=max(1, min(max_workers, len(jobs))), max_tasks_per_child=1,
                             initializer=_init_worker) as pool:
        futures = {pool.submit(run, job): job for job in jobs}
        for future in as_completed(futures):
            job = futures[future]
            try:
                results[job.key] = future.result()
            except Exception as e:
                logger.error("%s seed %s failed: %s", job.scenario, job.seed, e)
                errors[job.key] = e
                continue
            if on_done is not None:
                on_done(job)
    return results, errors