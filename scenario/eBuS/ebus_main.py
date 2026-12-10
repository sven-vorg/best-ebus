from __future__ import annotations
__author__ = "Sven Vorgheim"
__license__ = "GPL v2 or later (In accoardance to SUMO)"
__maintainer__ = "Sven Vorgheim"
__email__ = "sven.vorgheim@fu-berlin.de"
__status__ = "Prototype"
__date__ = "02.07.2026"
 
import argparse
import logging
import os
import shutil
import subprocess
import sys
import tomllib
from datetime import date, datetime
from pathlib import Path
 
from output_processing.xml2csv import xml2csv
from output_processing.create_duckdb import import_files_into_db
from paths import (
    AREA_FILE, BUS_ROUTES_FILE, BUS_STOPS_FILE, CONFIG_DIR, DATABASE_DIR, DEFAULT_TRAFFIC_SOURCE, NETWORK_FILE,
    PV_DATABASE_FILE, ROUTES_NAME, STATION_ID_FILE, STATIONS_NAME, SUMO_DIR, SUMO_OUTPUT_DIR, TRAFFIC_NAME,
    TRIP_FILE, TYPE_NAME, TYPE_TEMPLATE_FILE, VEHICLES_NAME, ScenarioPaths, extended_traffic_file, solution_file,
    traffic_source_file,
)
from postprocessing.build_routes import BuildRoutes
from postprocessing.build_vehicles import BuildVehicles
from postprocessing.build_types import TypeBuilder
from postprocessing.build_charging_stations import ChargingStations
from postprocessing.extend_routes import ExtendRoutes
from postprocessing.extend_traffic import extend_traffic
from postprocessing.station_id_matching import Station, StationIdMatching
from preprocessing.heuristic_preprocessing import HeuristicPreprocessing
from pv_estimation.pv_database import PVDatabase
from pv_estimation.pvgis_api_call import PVGISApiCall
from pv_estimation.pv_date_selector import PVDateSelector
from simulation.run_simulation import Job, build_command, parse_seeds, run_jobs
 
# force: an imported module may already have configured the root logger, which would hide all INFO messages
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", force=True)
logger = logging.getLogger(__name__)
 
PV_MAX_ROUNDS = 3  # fetch rounds before missing PV data is an error
 
# old config names "ebus_config_<scenario>.toml" still give "<scenario>" as scenario name
SCENARIO_CONFIG_PREFIX = "ebus_config_"
 
 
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
        self.name: str = config_path.stem.removeprefix(SCENARIO_CONFIG_PREFIX)
        # solution = "winter" -> files/postprocessing_input/winter_solution.json
        self.solution_file: Path = solution_file(self.config["heuristic_postprocessing"]["solution"])
        if not self.solution_file.is_file():
            raise FileNotFoundError(f"Solution file {self.solution_file} of scenario config {config_path.name} not found.")
 
        self.days: int = self.config["simulation"]["days"]
        self.seeds: list[int] = parse_seeds(self.config["run_simulation_seeds"]["seeds"])
        self.threads: int = self.config["run_simulation_seeds"].get("threads", 1)
        traffic_cfg = self.config.get("traffic", {})
        self.traffic_source: str = traffic_cfg.get("source", DEFAULT_TRAFFIC_SOURCE)
        self.density: float = traffic_cfg.get("traffic_density", 100)  # percent of the vehicles
        self.traffic_file: Path = extended_traffic_file(self.traffic_source, self.days, self.density)
        if not self.traffic_file.is_file() and not traffic_source_file(self.traffic_source).is_file():
            raise FileNotFoundError(f"Traffic source {traffic_source_file(self.traffic_source)} not found.")
 
        self.paths = ScenarioPaths(self.name, self.days)
        if self.paths.create_dirs():
            logger.info("Created Directory for scenario and seed specific files %s in sumo/electric", self.name)
 
        self.stations: list[Station] = []
        self.dates_by_seed: dict[int, list[date]] = {}
 
    # ---- Phase 1: files of the scenario -------------------------------------------------------------
 
    def prepare(self) -> None:
        self.run_heuristic_preprocessing()
        self.stations = self.run_station_matching()
        self.run_vehicles_and_routes()
        self.run_update_types()
        ExtendRoutes(self.paths.routes, self.paths.vehicles).main(self.paths.extended_routes, self.days)
 
    def run_heuristic_preprocessing(self) -> None:
        depots: tuple[str, ...] = tuple(self.config["heuristic_preprocessing"]["depots"])
        selected_lines: dict[str, list[str]] = self.config["heuristic_preprocessing"]["lines"]
 
        HeuristicPreprocessing(
            routes_file=BUS_ROUTES_FILE,
            stations_file=BUS_STOPS_FILE,
            network_file=NETWORK_FILE,
            selected_lines=selected_lines,
            depots=depots,
            stations_coordinates_file=self.paths.bus_stops_coordinates,
            trips_file=self.paths.trips_best,
            termination_points_file=self.paths.termination_points,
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
            station_root=self.paths.bus_stops_coordinates,
            area_path=AREA_FILE,
            solution_path=self.solution_file,
            station_id_path=STATION_ID_FILE,
            inactive_list=self.config["heuristic_postprocessing"].get("inactive_stations"),
        ).main()
        logger.info("%s: Station matching completed: %s charging stations", self.name, len(stations))
        return stations
 
    def run_vehicles_and_routes(self) -> None:
        """Write e_vehicles.rou.xml and e_routes.rou.xml of the scenario from the bus assignments of the solution."""
        cfg = self.config["heuristic_postprocessing"]
        BuildVehicles(
            solution_path=self.solution_file,
            vehicles_output=self.paths.vehicles,
            soc_percentage=cfg["soc_percentage"],
            tripp_dict=TRIP_FILE,
            deadhead_path=self.paths.deadhead,
            offset=cfg.get("offset"),
        ).main()
        BuildRoutes(
            solution_path=self.solution_file,
            station_id_map_path=STATION_ID_FILE,
            trips_path=TRIP_FILE,
            routes_path=self.paths.preprocessed_routes,
            deadhead_timing_path=self.paths.deadhead,
            output_path=self.paths.routes,
            despawn_offset=cfg.get("despawn_offset"),
        ).main()
        logger.info("%s: Vehicles and routes completed", self.name)
 
    def run_update_types(self) -> None:
        # the update edits the file it is given, so it gets the copy of the scenario and the template stays untouched
        shutil.copyfile(TYPE_TEMPLATE_FILE, self.paths.type_file)
        TypeBuilder(
            type_file=self.paths.type_file,
            constant_power_intake=self.config["vehicles"]["constant_power_intake"],
            energy_recuperation=self.config["vehicles"]["energy_recuperation"],
        ).run_update_types()
        logger.info("%s: Type Update completed", self.name)
 
    # ---- Phase 2/3: PV data and seed specific stations files --------------------------------------
 
    def select_dates(self, selector: PVDateSelector) -> None:
        """The PV dates of every seed (reproducible; days banned in the PV database are skipped)."""
        self.dates_by_seed = {
            seed: selector.date_selection(
                month=self.config["photovoltaic_storage_configuration"]["month"],
                number_of_days=self.days,
                seed=seed,
            )
            for seed in self.seeds
        }
 
    def run_pv_estimation(self) -> None:
        """Fetch the PV data of the stations from PVGIS into the PV database, for every date of any seed."""
        for day in sorted({d for dates in self.dates_by_seed.values() for d in dates}):
            PVGISApiCall(
                stations=self.stations,
                pv_date=day,
                db_file=PV_DATABASE_FILE,
            ).main()  # logs its own summary; failures are checked in prepare_pv_data
 
    def pv_gaps(self, db: PVDatabase) -> dict[date, list[str]]:
        """Dates of any seed for which the PV database lacks data, with the stations missing it. Checks the
        stations PVGISApiCall requests: those with an area and coordinates."""
        needed = [str(st.id) for st in self.stations if st.area is not None and st.coordinates]
        gaps: dict[date, list[str]] = {}
        for day in sorted({d for dates in self.dates_by_seed.values() for d in dates}):
            stored = db.get_existing_stations(day)  # station -> peak power; None if the power rows are missing
            absent = [station_id for station_id in needed if stored.get(station_id) is None]
            if absent:
                gaps[day] = absent
        return gaps
 
    def build_station_files(self) -> None:
        """Write one stations file per seed, each with the PV data of that seed's dates. Always rewritten, as the
        dates of a seed can change (see prepare_pv_data) and a file with an outdated date would not be noticed."""
        for seed, pv_dates in self.dates_by_seed.items():
            out = self.paths.stations_file(seed)
            self.build_charging_stations(pv_dates, out)
            logger.info("%s: seed %s uses PV dates %s", self.name, seed, ", ".join(d.isoformat() for d in pv_dates))
 
    def build_charging_stations(self, pv_dates: list[date], output_file: Path) -> None:
        """
        Write a stations file, including the stationary energy storage and PV
        parameters simulated inside SUMO, for the given PV dates.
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
            pv_db_file=PV_DATABASE_FILE,
            pv_dates=pv_dates,
            pv_factor=ess_cfg["pv_factor"],
        ).main()
 
    # ---- Phase 4: jobs ----------------------------------------------------------------------------
 
    def calculate_runtime(self) -> int:
        """Returns runtime in seconds + buffer for late vehicles"""
        return self.days * 86400 + 7200
 
    def output_dir(self, run_id: str) -> Path:
        return SUMO_OUTPUT_DIR / f"{self.name}_run_{run_id}"
 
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
 
 
def resolve_config(name: str) -> Path:
    """Accept a path to a config file, a file name in configs/ or a scenario name, e.g. "winter"."""
    for candidate in (Path(name), CONFIG_DIR / name, CONFIG_DIR / f"{name}.toml"):
        if candidate.is_file():
            return candidate.resolve()
    raise FileNotFoundError(f"No Configuration for {name} Scenario has been found.")
 
 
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
 
 
def prepare_pv_data(scenarios: list[Scenario], max_rounds: int = PV_MAX_ROUNDS) -> None:
    """Choose the PV dates of every seed and make sure the PV database holds data for all of them, for the
    stations of every scenario. Serial, as the PV database has one writer.
 
    PVGISApiCall only logs a failed station, and a date with incomplete PVGIS data is banned only while it is
    fetched, after it was selected. So the database is checked after every round: a banned date is replaced
    (the selection skips banned days) and a failed request is retried. Raises if data is still missing after
    max_rounds, so no stations file is built from incomplete data."""
    db = PVDatabase(PV_DATABASE_FILE)
    selector = PVDateSelector(db_file=PV_DATABASE_FILE)
    gaps: dict[str, dict[date, list[str]]] = {}
    for round_nr in range(1, max_rounds + 1):
        for s in scenarios:
            before = s.dates_by_seed
            s.select_dates(selector)
            for seed, dates in s.dates_by_seed.items():
                if before and before[seed] != dates:
                    logger.warning("%s seed %s: PV dates changed because of a banned day: %s -> %s", s.name, seed,
                                   ", ".join(map(str, before[seed])), ", ".join(map(str, dates)))
            s.run_pv_estimation()
        gaps = {s.name: g for s in scenarios if (g := s.pv_gaps(db))}
        if not gaps:
            logger.info("PV data complete for all scenarios")
            return
        logger.warning("PV data incomplete after round %s of %s: %s", round_nr, max_rounds,
                       "; ".join(f"{name} {day}: {len(ids)} stations" for name, g in gaps.items() for day, ids in g.items()))
    details = "\n".join(f"  {name} {day}: {', '.join(ids)}" for name, g in gaps.items() for day, ids in g.items())
    raise RuntimeError(f"PV data still missing after {max_rounds} rounds, check the PVGIS errors above:\n{details}")
 
 
def main(names: list[str], workers: int | None, rebuild: bool, dry_run: bool) -> None:
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")  # one per invocation, so a second run never collides
 
    # Phase 0: load everything first, so a typo or a missing file fails before hours of work
    scenarios = [Scenario(resolve_config(name), rebuild) for name in names]
    if len({s.name for s in scenarios}) != len(scenarios):
        raise ValueError(f"A scenario was given more than once: {names}")
 
    # Phase 1: files of each scenario
    for s in scenarios:
        logger.info("Preparing scenario %s with %s", s.name, s.solution_file.name)
        s.prepare()
 
    # Phase 2: shared data, one step at a time (one writer for the PV database)
    ensure_traffic_files(scenarios)
    prepare_pv_data(scenarios)
 
    # Phase 3: stations files per seed
    for s in scenarios:
        s.build_station_files()
 
    # Phase 4: one flat pool over all (scenario, seed) jobs
    sumo_binary = find_sumo_binary()
    jobs = [job for s in scenarios for job in s.jobs(run_id, sumo_binary)]
    if dry_run:
        print(f"Dry run: {len(jobs)} jobs for {len(scenarios)} scenarios, nothing is simulated", flush=True)
        if not jobs:
            print("No jobs: check run_simulation_seeds.seeds in the configs", flush=True)
        for job in jobs:
            print(" ".join(build_command(job)), flush=True)
        return
    logger.info("Running %s", get_sumo_version(sumo_binary))
    max_workers = workers or sum(s.threads for s in scenarios)
    start_time = datetime.now()
    results, errors = run_jobs(jobs, max_workers)
    logger.info("Simulation runtime: %s", datetime.now() - start_time)
    for (scenario, seed), restored_at in sorted(results.items()):
        if restored_at is not None:
            logger.info("%s seed %s: depot charging restored at %s s", scenario, seed, restored_at)
 
    # Phase 5: only scenarios whose seeds all finished
    failed = {scenario for scenario, _ in errors}
    complete = [s for s in scenarios if s.name not in failed]
    for s in complete:
        xml2csv(s.output_dir(run_id), max_workers)
        logger.info("%s: XML to CSV conversion completed", s.name)
    if complete:
        # unchanged until the new output structure is decided: imports all of SUMO_OUTPUT_DIR
        db_file = DATABASE_DIR / f"ebus_{run_id}.duckdb"
        import_files_into_db(SUMO_OUTPUT_DIR, db_file)
        logger.info("DuckDB database created: %s", db_file)
 
    if errors:
        for (scenario, seed), error in sorted(errors.items()):
            logger.error("FAILED %s seed %s: %s", scenario, seed, error)
        sys.exit(1)
 
 
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the eBuS pipeline for one or more scenarios in parallel.")
    parser.add_argument(
        "configs", nargs="+",
        help='scenario configs: a path, a file name in configs/ or a scenario name, e.g. "winter summer"',
    )
    parser.add_argument("--workers", type=int,
                        help="simulations in parallel (default: sum of run_simulation_seeds.threads of all scenarios)")
    parser.add_argument("--rebuild", action="store_true", help="ignore the cache of the generated files")
    parser.add_argument("--dry-run", action="store_true",
                        help="prepare everything, print the command of every job and stop before simulating")
    args = parser.parse_args()
    main(args.configs, args.workers, args.rebuild, args.dry_run)
 