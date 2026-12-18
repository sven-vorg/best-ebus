from __future__ import annotations
__author__ = "Sven Vorgheim"
__license__ = "GPL v2 or later (In accoardance to SUMO)"
__maintainer__ = "Sven Vorgheim"
__email__ = "sven.vorgheim@fu-berlin.de"
__status__ = "Prototype"
__date__ = "02.07.2026"
 
import argparse
import csv
import logging
import os
import shutil
import subprocess
import sys
import tomllib
from datetime import date, datetime
from pathlib import Path

import sumolib

from output_processing.archive_output import archive_run
from paths import (
    AREA_FILE, BUS_ROUTES_FILE, BUS_STOPS_FILE, BUS_STOPS_NAME, DEFAULT_TRAFFIC_SOURCE, NETWORK_FILE,
    PV_DATABASE_FILE, ROUTES_NAME, STATION_ID_FILE, STATIONS_NAME, SUMO_DIR, SUMO_OUTPUT_DIR, TRAFFIC_NAME,
    TRIP_FILE, TYPE_NAME, TYPE_TEMPLATE_FILE, VEHICLES_NAME, ScenarioPaths, extended_traffic_file, resolve_config,
    scenario_name, solution_file, traffic_source_file,
)
from postprocessing.build_routes import BuildRoutes
from postprocessing.build_vehicles import BuildVehicles
from postprocessing.build_types import TypeBuilder
from postprocessing.build_charging_stations import ChargingStations
from postprocessing.extend_routes import ExtendRoutes
from postprocessing.extend_traffic import extend_traffic
from postprocessing.scenario_inputs import ScenarioInputs
from postprocessing.station_id_matching import Station, StationIdMatching
from preprocessing.heuristic_preprocessing import HeuristicPreprocessing
from pv_estimation.pv_database import PVDatabase, needs_pv_data, peak_power_kwp
from pv_estimation.pv_date_selector import PVDateSelector
from simulation.run_simulation import LOG_FORMAT, Job, build_command, parse_seeds, run_jobs

logger = logging.getLogger(__name__)

EXIT_PV_MISSING = 3  # exit code if PV data of a selected date is missing (fetch it outside the HPC)
COMPLETED_SEEDS_NAME = "completed_seeds.txt"  # in the output folder of a scenario run, one finished seed per line

 
def find_sumo_binary() -> Path:
    """Path of the sumo binary of the own SUMO build ($SUMO_HOME/bin), on any OS."""
    bin_dir = Path(os.environ["SUMO_HOME"]) / "bin"
    binary = shutil.which("sumo", path=str(bin_dir))
    if binary is None:
        raise FileNotFoundError(f"No sumo binary found in {bin_dir}")
    return Path(binary)
 
 
def get_sumo_version(sumo_binary: Path) -> str:
    """Version output of the sumo binary that is used for the simulation."""
    return subprocess.run([str(sumo_binary), "--version"], capture_output=True, text=True).stdout
 
 
class Scenario:
    """Everything of one scenario up to its simulation jobs. All files go to the directories of self.paths,
    so scenarios do not overwrite each other."""
 
    def __init__(self, config_path: Path, rebuild: bool = False) -> None:
        """Load and validate the scenario defined in config_path (cheap, nothing is generated yet)."""
        with open(config_path, "rb") as f:
            self.config = tomllib.load(f)
        self.rebuild = rebuild
        # "configs/summer.toml" -> "summer"
        self.name: str = scenario_name(config_path)
        # solution = "winter" -> files/postprocessing_input/winter_solution.json
        self.solution_file: Path = solution_file(self.config["heuristic_postprocessing"]["solution"])
        if not self.solution_file.is_file():
            raise FileNotFoundError(f"Solution file {self.solution_file} of scenario config {config_path.name} not found.")
 
        self.days: int = self.config["simulation"]["days"]
        self.seeds: list[int] = parse_seeds(self.config["run_simulation_seeds"]["seeds"])
        traffic_cfg = self.config.get("traffic", {})
        self.traffic_source: str = traffic_cfg.get("source", DEFAULT_TRAFFIC_SOURCE)
        self.density: float = traffic_cfg.get("traffic_density", 100)  # percent of the vehicles
        self.traffic_file: Path = extended_traffic_file(self.traffic_source, self.days, self.density)
        if not self.traffic_file.is_file() and not traffic_source_file(self.traffic_source).is_file():
            raise FileNotFoundError(f"Traffic source {traffic_source_file(self.traffic_source)} not found.")
 
        # PV only if it adds energy: with pv_factor 0 no dates are selected and no PV data is needed
        self.uses_pv: bool = self.config["energy_storage_system"]["pv_factor"] > 0

        self.paths = ScenarioPaths(self.name, self.days)  # directories are created by prepare_stations

        self.inputs: ScenarioInputs  # solution, trips, deadheads, vehicle types: set by prepare_stations
        self.stations: list[Station] = []
        self.dates_by_seed: dict[int, list[date]] = {}

    # ---- Phase 1: files of the scenario -------------------------------------------------------------

    def prepare_stations(self) -> None:
        """Preprocessing and the charging stations: all the PV check needs (see main)."""
        if self.paths.create_dirs():
            logger.info("%s: created %s and %s", self.name, self.paths.prep_dir, self.paths.electric_dir)
        net = sumolib.net.readNet(str(NETWORK_FILE))  # once, for the coordinates and the deadheads
        self.run_heuristic_preprocessing(net)
        # every input of the station matching, vehicles and routes, read once (the deadheads exist now)
        self.inputs = ScenarioInputs.load(self.solution_file, STATION_ID_FILE, TRIP_FILE, self.paths.deadhead,
                                          TYPE_TEMPLATE_FILE)
        self.stations = self.run_station_matching()

    def prepare_simulation_files(self) -> None:
        """Vehicles, routes and types of the scenario; after prepare_stations."""
        self.run_vehicles_and_routes()
        self.run_update_types()
        ExtendRoutes(self.paths.routes, self.paths.vehicles).main(self.paths.extended_routes, self.days)
 
    def run_heuristic_preprocessing(self, net) -> None:
        """Bus stops with coordinates, trimmed routes, deadheads (the optimizer's files: optimizer_input.py).
        The depots are those of the selected lines."""
        selected_lines: dict[str, list[str]] = self.config["heuristic_preprocessing"]["lines"]

        HeuristicPreprocessing(
            net=net,
            routes_file=BUS_ROUTES_FILE,
            stations_file=BUS_STOPS_FILE,
            selected_lines=selected_lines,
            stations_coordinates_file=self.paths.bus_stops,
            deadhead_file=self.paths.deadhead,
            preprocessed_routes_file=self.paths.preprocessed_routes,
        ).main()
        logger.info("%s: Heuristic Preprocessing completed", self.name)
 
    def run_station_matching(self) -> list[Station]:
        """
        Determine the charging stations: the depots and the bus stops selected
        in the solution, minus the inactive stations from the config.
        """
        stations = StationIdMatching(
            # with coordinates for the PV estimation
            station_root=self.paths.bus_stops,
            area_path=AREA_FILE,
            inputs=self.inputs,
            inactive_list=self.config["heuristic_postprocessing"].get("inactive_stations"),
        ).main()
        logger.info("%s: Station matching completed: %s charging stations", self.name, len(stations))
        return stations
 
    def run_vehicles_and_routes(self) -> None:
        """Write e_vehicles.rou.xml and e_routes.rou.xml of the scenario from the bus assignments of the solution."""
        cfg = self.config["heuristic_postprocessing"]
        BuildVehicles(
            inputs=self.inputs,
            vehicles_output=self.paths.vehicles,
            soc_percentage=cfg["soc_percentage"],
            offset=cfg.get("offset"),
        ).main()
        BuildRoutes(
            inputs=self.inputs,
            routes_path=self.paths.preprocessed_routes,
            output_path=self.paths.routes,
            despawn_offset=cfg.get("despawn_offset"),
        ).main()
        logger.info("%s: Vehicles and routes completed", self.name)
 
    def run_update_types(self) -> None:
        # the template is only read, the scenario gets its own types file
        TypeBuilder(
            template_file=TYPE_TEMPLATE_FILE,
            type_file=self.paths.type_file,
            constant_power_intake=self.config["vehicles"]["constant_power_intake"],
            energy_recuperation=self.config["vehicles"]["energy_recuperation"],
        ).run_update_types()
        logger.info("%s: Type Update completed", self.name)
 
    # ---- Phase 2/3: PV data and seed specific stations files --------------------------------------
 
    def select_dates(self, selector: PVDateSelector | None) -> None:
        """The PV dates of every seed (reproducible; days banned in the PV database are skipped).
        None without PV (pv_factor 0)."""
        if not self.uses_pv:
            self.dates_by_seed = {}
            return
        self.dates_by_seed = {
            seed: selector.date_selection(
                month=self.config["photovoltaic_storage_configuration"]["month"],
                number_of_days=self.days,
                seed=seed,
            )
            for seed in self.seeds
        }

    def pv_gaps(self, db: PVDatabase) -> dict[date, list[Station]]:
        """Every (date, station) pair without PV data in the database, grouped by date: each date of any seed
        against each station that needs PV data (needs_pv_data, the same rule as pv_backfill)."""
        needed = [st for st in self.stations if needs_pv_data(st)]
        gaps: dict[date, list[Station]] = {}
        for day in sorted({d for dates in self.dates_by_seed.values() for d in dates}):
            stored = db.get_existing_stations(day)  # station -> peak power; None if the power rows are missing
            absent = [st for st in needed if stored.get(str(st.id)) is None]
            if absent:
                gaps[day] = absent
        return gaps
 
    def build_station_files(self) -> None:
        """Write one stations file per seed, each with the PV data of that seed's dates (none without PV).
        Always rewritten, as the dates of a seed can change (a newly banned day, see PVDateSelector) and a file
        with an outdated date would not be noticed."""
        for seed in self.seeds:
            pv_dates = self.dates_by_seed.get(seed) if self.uses_pv else None
            self.build_charging_stations(pv_dates, self.paths.stations_file(seed))
            if pv_dates:
                logger.info("%s: seed %s uses PV dates %s", self.name, seed, ", ".join(d.isoformat() for d in pv_dates))
        if not self.uses_pv:
            logger.info("%s: no PV (pv_factor 0)", self.name)

    def build_charging_stations(self, pv_dates: list[date] | None, output_file: Path) -> None:
        """
        Write a stations file, including the stationary energy storage and PV
        parameters simulated inside SUMO, for the given PV dates (None: without PV).
        """
        cfg = self.config["heuristic_postprocessing"]
        ess_cfg = self.config["energy_storage_system"]
        ChargingStations(
            stations=self.stations,
            output_file=output_file,
            power=cfg["chargingstation_power"],
            total_power_factor=cfg["total_power_factor"],
            allow_depot_charging=cfg.get("allow_depot_charging", True),
            depot_total_power_factor=cfg.get("depot_total_power_factor", 2.0),
            ses_maximumStorageCapacity=ess_cfg.get("ess_capacity"),  # Wh, takes precedence over ess_factor
            ses_factor=ess_cfg.get("ess_factor"),  # capacity (kWh) = ess_factor * PV peak power (kWp)
            ses_stateOfChargeStartUp=ess_cfg["start_soc"],
            ses_drawTarget=ess_cfg["grid_charge_max_soc"],
            ses_drawPower=ess_cfg["grid_charge_power"] * 1000,  # kW -> W
            pv_db_file=PV_DATABASE_FILE if pv_dates else None,
            pv_dates=pv_dates or None,
            pv_factor=ess_cfg["pv_factor"],
        ).main()
 
    # ---- Phase 4: jobs ----------------------------------------------------------------------------
 
    def calculate_runtime(self) -> int:
        """Returns runtime in seconds + buffer for late vehicles"""
        return self.days * 86400 + 7200
 
    def output_dir(self, run_id: str) -> Path:
        return SUMO_OUTPUT_DIR / f"{self.name}_run_{run_id}"

    def completed_seeds(self, run_id: str) -> set[int]:
        """Seeds of the run whose simulation finished (see mark_completed); --resume skips them."""
        path = self.output_dir(run_id) / COMPLETED_SEEDS_NAME
        if not path.is_file():
            return set()
        return {int(seed) for seed in path.read_text(encoding="utf-8").split()}

    def mark_completed(self, run_id: str, seed: int) -> None:
        """Record a finished seed right away, so an interrupted run (time limit, crash) keeps it.
        Called by the main process only, so there is a single writer."""
        with open(self.output_dir(run_id) / COMPLETED_SEEDS_NAME, "a", encoding="utf-8") as f:
            f.write(f"{seed}\n")

    def write_pv_dates(self, run_id: str) -> Path:
        """The PV dates of every seed into the run's output: one row per seed and simulation day. With them the
        PV input of the run is known, as stored PV data is never changed (see PVDatabase.store)."""
        path = self.output_dir(run_id) / "pv_dates.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["seed", "day", "pv_date"])
            for seed, dates in sorted(self.dates_by_seed.items()):
                for day, pv_date in enumerate(dates, start=1):
                    writer.writerow([seed, day, pv_date.isoformat()])
        return path
 
    def jobs(self, run_id: str, sumo_binary: Path) -> list[Job]:
        """One job per seed. Each replaces the default files of the base sumocfg by the files of this scenario and seed."""
        cfg = self.config["run_simulation_seeds"]
        return [
            Job(
                scenario=self.name,
                seed=seed,
                sumocfg=(SUMO_DIR / cfg["sumocfg"]).resolve(),
                vehicles_file=self.paths.vehicles,
                file_overrides={
                    BUS_STOPS_NAME: self.paths.bus_stops,
                    ROUTES_NAME: self.paths.extended_routes,
                    VEHICLES_NAME: self.paths.vehicles,
                    TYPE_NAME: self.paths.type_file,
                    STATIONS_NAME: self.paths.stations_file(seed),
                    TRAFFIC_NAME: self.traffic_file,
                },
                end=self.calculate_runtime(),
                output_prefix=self.output_dir(run_id) / f"{seed}_multirun_",
                block_depot_charging=cfg.get("block_depot_charging_until_departure", False),
                sumo_binary=str(sumo_binary),
            )
            for seed in self.seeds
        ]
 
 
def archive_file(run_id: str) -> Path:
    """The archive of a finished run, with the output folders of all its scenarios."""
    return SUMO_OUTPUT_DIR / f"ebus_{run_id}.tar"


def ensure_traffic_files(scenarios: list[Scenario]) -> None:
    """The traffic files up to the simulation end; scenarios with the same source, days and density share one."""
    done: set[Path] = set()
    for s in scenarios:
        if s.traffic_file in done:
            continue
        done.add(s.traffic_file)
        if s.rebuild or not s.traffic_file.is_file():
            logger.info("Building %s, this takes a while", s.traffic_file.name)
            extend_traffic(traffic_source_file(s.traffic_source), s.traffic_file, s.calculate_runtime(), s.density)
 
 
class PVDataMissingError(RuntimeError):
    """The PV database lacks data for selected (date, station) pairs. The data has to be fetched outside the
    HPC (no internet there), locally with pv_estimation/pv_backfill.py --missing <csv>, and the database
    copied over."""

    def __init__(self, missing: dict[tuple[date, str], tuple[Station, set[str]]]) -> None:
        self.missing = missing  # (date, station id) -> (station, names of the scenarios that need it)
        days = sorted({day for day, _ in missing})
        super().__init__(
            f"PV data missing for {len(missing)} (date, station) pairs on {len(days)} dates "
            f"({', '.join(map(str, days))})"
        )

    def write_csv(self, path: Path) -> None:
        """One row per missing (date, station) pair, with everything a PVGIS request needs."""
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["date", "station_id", "coordinates", "area", "peak_power_kwp", "scenarios"])
            for (day, station_id), (station, scenario_names) in sorted(self.missing.items()):
                # area is set for every missing station (needs_pv_data), the check only keeps the types right
                kwp = peak_power_kwp(station.area) if station.area is not None else ""
                writer.writerow([day.isoformat(), station_id, station.coordinates, station.area, kwp,
                                 " ".join(sorted(scenario_names))])


def missing_pv_data(scenarios: list[Scenario], db: PVDatabase) -> dict[tuple[date, str], tuple[Station, set[str]]]:
    """Every (date, station) pair any scenario needs and the PV database lacks, with the scenarios needing it."""
    missing: dict[tuple[date, str], tuple[Station, set[str]]] = {}
    for s in scenarios:
        for day, stations in s.pv_gaps(db).items():
            for station in stations:
                missing.setdefault((day, str(station.id)), (station, set()))[1].add(s.name)
    return missing


def check_pv_data(scenarios: list[Scenario]) -> None:
    """Choose the PV dates of every seed and check that the PV database holds data for every (date, station)
    pair of every scenario with PV. Raises PVDataMissingError otherwise, so no stations file is built from
    incomplete data. Only reads the database (the HPC has no internet); fetching is pv_backfill.py's job.
    Scenarios without PV (pv_factor 0) need no dates and no data; without any, the database is not opened."""
    with_pv = [s for s in scenarios if s.uses_pv]
    for s in scenarios:
        if not s.uses_pv:
            s.select_dates(None)  # no dates
            logger.info("%s: no PV (pv_factor 0), no PV data needed", s.name)
    if not with_pv:
        return
    db = PVDatabase(PV_DATABASE_FILE, read_only=True)
    selector = PVDateSelector(db_file=PV_DATABASE_FILE)
    for s in with_pv:
        s.select_dates(selector)
    missing = missing_pv_data(with_pv, db)
    if missing:
        raise PVDataMissingError(missing)
    logger.info("PV data complete for all scenarios with PV")
 
 
def main(names: list[str], workers: int | None, rebuild: bool, dry_run: bool,
         pv_only: bool = False, resume: str | None = None) -> None:
    if resume:
        run_id = resume  # continue that run in its output folders
        if archive_file(run_id).is_file():
            logger.info("Run %s is complete and archived: %s, nothing to do", run_id, archive_file(run_id))
            return
    else:
        # one per invocation, so a second run never collides; in a Slurm job with the job id, as in its log name
        run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
        if os.environ.get("SLURM_JOB_ID"):
            run_id += f"_{os.environ['SLURM_JOB_ID']}"
    # first in the log, so a run stopped by the time limit can still be continued with --resume
    logger.info("Run ID %s, output in %s", run_id, SUMO_OUTPUT_DIR)

    # Phase 0: load everything first, so a typo or a missing file fails before hours of work
    scenarios = [Scenario(resolve_config(name), rebuild) for name in names]
    if len({s.name for s in scenarios}) != len(scenarios):
        raise ValueError(f"A scenario was given more than once: {names}")
    if resume and not any(s.output_dir(run_id).is_dir() for s in scenarios):
        raise FileNotFoundError(f"--resume {run_id}: no output folder <scenario>_run_{run_id} in {SUMO_OUTPUT_DIR} "
                                f"for {', '.join(names)}")

    # Phase 1: preprocessing and charging stations of each scenario, all the PV check needs
    for s in scenarios:
        logger.info("Preparing scenario %s with %s", s.name, s.solution_file.name)
        s.prepare_stations()

    # Phase 2: PV dates and the check of the PV database, before anything long-running (only reads)
    try:
        check_pv_data(scenarios)
    except PVDataMissingError as e:
        report = SUMO_OUTPUT_DIR / f"pv_missing_{run_id}.csv"
        e.write_csv(report)
        logger.error("%s. List: %s", e, report)
        logger.error("Fetch the data outside the HPC (no internet there), locally with the list: "
                     "python pv_estimation/pv_backfill.py --missing <list>, check again with "
                     "python ebus_main.py %s --pv-only, then copy %s to the cluster.",
                     " ".join(names), PV_DATABASE_FILE)
        sys.exit(EXIT_PV_MISSING)
    if pv_only:
        logger.info("PV data complete, stopping (--pv-only)")
        return

    # Phase 3: simulation files of each scenario, the traffic and the stations files per seed
    for s in scenarios:
        s.prepare_simulation_files()
    ensure_traffic_files(scenarios)
    for s in scenarios:
        s.build_station_files()
 
    # Phase 4: one flat pool over all (scenario, seed) jobs, without the seeds an interrupted run already completed
    sumo_binary = find_sumo_binary()
    completed = {s.name: s.completed_seeds(run_id) for s in scenarios}
    jobs = [job for s in scenarios for job in s.jobs(run_id, sumo_binary) if job.seed not in completed[s.name]]
    if resume:
        logger.info("Resuming run %s: %s seeds already completed, %s to simulate", run_id,
                    sum(len(seeds) for seeds in completed.values()), len(jobs))
    if dry_run:
        print(f"Dry run: {len(jobs)} jobs for {len(scenarios)} scenarios, nothing is simulated", flush=True)
        if not jobs:
            print("No jobs: check run_simulation_seeds.seeds in the configs", flush=True)
        for job in jobs:
            print(" ".join(build_command(job)), flush=True)
        return
    for s in scenarios:
        if s.uses_pv:
            logger.info("%s: PV dates written to %s", s.name, s.write_pv_dates(run_id))
    logger.info("Running %s", get_sumo_version(sumo_binary))
    # one simulation per CPU; process_cpu_count, unlike cpu_count, only counts the CPUs this process may use
    max_workers = workers or os.process_cpu_count() or 1
    by_name = {s.name: s for s in scenarios}
    start_time = datetime.now()
    results, errors = run_jobs(jobs, max_workers,
                               on_done=lambda job: by_name[job.scenario].mark_completed(run_id, job.seed))
    logger.info("Simulation runtime: %s", datetime.now() - start_time)
    for (scenario, seed), restored_at in sorted(results.items()):
        if restored_at is not None:
            logger.info("%s seed %s: depot charging restored at %s s", scenario, seed, restored_at)

    # Phase 5: once every seed of every scenario has finished (in this or an earlier, resumed invocation), all
    # output folders of the run into one archive to transfer. Merging and the database happen locally after the
    # transfer (output_processing/merge_output.py and create_duckdb.py), not on the HPC.
    if all(set(s.seeds) <= s.completed_seeds(run_id) for s in scenarios):
        archive_run([s.output_dir(run_id) for s in scenarios], archive_file(run_id))
        logger.info("Run complete. Transfer %s, then locally: tar -xf, merge_output.py, create_duckdb.py",
                    archive_file(run_id))

    if errors:
        for (scenario, seed), error in sorted(errors.items()):
            logger.error("FAILED %s seed %s: %s", scenario, seed, error)
        logger.error("Rerun only the missing seeds with: python ebus_main.py %s --resume %s", " ".join(names), run_id)
        sys.exit(1)
 
 
if __name__ == "__main__":
    # force: an imported module may already have configured the root logger, which would hide all INFO messages
    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT, force=True)
    parser = argparse.ArgumentParser(description="Run the eBuS pipeline for one or more scenarios in parallel.")
    parser.add_argument(
        "configs", nargs="+",
        help='scenario configs: a path, a file name in configs/ or a scenario name, e.g. "winter summer"',
    )
    parser.add_argument("--workers", type=int,
                        help="simulations in parallel (default: the CPUs available to this process); "
                             "in a Slurm script: --workers ${SLURM_CPUS_PER_TASK}")
    parser.add_argument("--rebuild", action="store_true",
                        help="build the extended traffic again even if it exists (the only file reused between runs; "
                             "all other generated files are rebuilt on every call)")
    parser.add_argument("--dry-run", action="store_true",
                        help="prepare everything, print the command of every job and stop before simulating")
    parser.add_argument("--pv-only", action="store_true",
                        help="stop after the PV check. Missing PV data always ends the run with exit code "
                             f"{EXIT_PV_MISSING} and a pv_missing_<run_id>.csv; fetch it locally with "
                             "pv_estimation/pv_backfill.py --missing <csv>")
    parser.add_argument("--resume", metavar="RUN_ID",
                        help="continue an interrupted run in its output folders, simulating only the seeds not in "
                             f"their {COMPLETED_SEEDS_NAME}; RUN_ID is the end of the folder name, e.g. "
                             "20261217_143000_123456 for summer_run_20261217_143000_123456")
    args = parser.parse_args()
    main(args.configs, args.workers, args.rebuild, args.dry_run, args.pv_only, args.resume)
 