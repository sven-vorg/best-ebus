"""All file and directory paths of the eBuS pipeline in one place.
 
Every file one step writes and another step reads is defined here, so the steps
receive full file paths and never build file names themselves.
 
Everything that depends on the scenario (lines, depots, solution, days) lives in a
directory of its own, so scenarios can be prepared and simulated side by side:
 
    files/scenarios/<scenario>/        intermediate files of the preprocessing
    sumo/electric/<scenario>/          SUMO input of the scenario
        e_routes.rou.xml, e_vehicles.rou.xml, e_type.add.xml
        e<days>_routes_extended.rou.xml
        seed_stations/e<days>_stations_<seed>.add.xml
    sumo/electric/extended_traffic/    e<days>_<source>_<density>pct.rou.gz, shared by all scenarios
                                       with the same traffic source, days and density
"""
from __future__ import annotations
 
from dataclasses import dataclass
from pathlib import Path
 
EBUS_DIR = Path(__file__).resolve().parent
SCENARIO_ROOT = EBUS_DIR.parent
 
# eBuS
CONFIG_DIR = EBUS_DIR / "configs"
FILES_DIR = EBUS_DIR / "files"
DATABASE_DIR = EBUS_DIR / "database"
PREPROCESSING_INPUT_DIR = FILES_DIR / "preprocessing_input"
POSTPROCESSING_INPUT_DIR = FILES_DIR / "postprocessing_input"
PV_DATABASE_FILE = EBUS_DIR / "pv_estimation/data/pv_ebus.duckdb"
 
# SUMO scenario
SUMO_DIR = SCENARIO_ROOT / "sumo"
SUMO_OUTPUT_DIR = SUMO_DIR / "output"
ELECTRIC_DIR = SUMO_DIR / "electric"
 
# Network, bus stops and original bus routes of the scenario (only read, never written)
NETWORK_FILE = SUMO_DIR / "berlin.net.xml"
BUS_STOPS_FILE = SUMO_DIR / "berlin_bus_stops.add.xml"
BUS_ROUTES_FILE = SUMO_DIR / "berlin_bus.rou.xml"
 
# Input from outside the pipeline (optimization / manual), the same for every scenario (only read)
STATION_ID_FILE = POSTPROCESSING_INPUT_DIR / "station_id_mapping.txt"
AREA_FILE = POSTPROCESSING_INPUT_DIR / "pv_area_estimation.csv"
TRIP_FILE = POSTPROCESSING_INPUT_DIR / "trips_vbb.txt"
 
# File names as they appear in the base sumocfg. A job replaces each of these entries by the
# file of its scenario / seed (see simulation.run_simulation), so the sumocfg is never edited.
ROUTES_NAME = "e_routes.rou.xml"
VEHICLES_NAME = "e_vehicles.rou.xml"
TYPE_NAME = "e_type.add.xml"
STATIONS_NAME = "e_stations.add.xml"
TRAFFIC_NAME = "berlin_traffic.rou.xml"
 
# Template of the vehicle types: every scenario gets a copy, which update_types then edits
TYPE_TEMPLATE_FILE = ELECTRIC_DIR / TYPE_NAME
 
# Traffic of the scenario: one-day source (relative to SUMO_DIR) and its multi-day versions
DEFAULT_TRAFFIC_SOURCE = "berlin_traffic.rou.xml"
EXTENDED_TRAFFIC_DIR = ELECTRIC_DIR / "extended_traffic"
 
 
def solution_file(name: str) -> Path:
    """Solution of the optimization, e.g. "winter" -> postprocessing_input/winter_solution.json."""
    return POSTPROCESSING_INPUT_DIR / f"{name}_solution.json"
 
 
def traffic_source_file(source: str) -> Path:
    """One-day traffic file, e.g. "berlin.rou.gz" -> sumo/berlin.rou.gz."""
    return SUMO_DIR / source
 
 
def extended_traffic_file(source: str, days: int, density: float) -> Path:
    """Traffic of the source for the given number of days and percentage of the vehicles,
    e.g. ("berlin.rou.gz", 5, 30) -> e5_berlin_30pct.rou.gz."""
    return EXTENDED_TRAFFIC_DIR / f"e{days}_{Path(source).name.split('.')[0]}_{density:g}pct.rou.gz"
 
 
@dataclass(frozen=True)
class ScenarioPaths:
    """All files written for one scenario."""
    scenario: str
    days: int
 
    # intermediate files of the preprocessing
    @property
    def prep_dir(self) -> Path:
        return FILES_DIR / "scenarios" / self.scenario
 
    @property
    def bus_stops_coordinates(self) -> Path:
        """Copy of BUS_STOPS_FILE with a "coordinates" param per bus stop (lon,lat), used for the trips and
        the PV estimation; not loaded by SUMO, which loads BUS_STOPS_FILE (loading both would duplicate the stops)."""
        return self.prep_dir / "e_bus_stops.add.xml"
 
    @property
    def trips_best(self) -> Path:
        """Trips of the selected lines, input for the optimization."""
        return self.prep_dir / "trips_best.txt"
 
    @property
    def termination_points(self) -> Path:
        """First and last stops of the selected lines plus the depots."""
        return self.prep_dir / "termination_points.txt"
 
    @property
    def deadhead(self) -> Path:
        """Run times and routes between all termination points."""
        return self.prep_dir / "deadhead_times.txt"
 
    @property
    def preprocessed_routes(self) -> Path:
        return self.prep_dir / "e_preprocessed_routes.rou.xml"
 
    # SUMO input of the scenario
    @property
    def electric_dir(self) -> Path:
        return ELECTRIC_DIR / self.scenario
 
    @property
    def routes(self) -> Path:
        return self.electric_dir / ROUTES_NAME
 
    @property
    def vehicles(self) -> Path:
        return self.electric_dir / VEHICLES_NAME
 
    @property
    def type_file(self) -> Path:
        return self.electric_dir / TYPE_NAME
 
    @property
    def extended_routes(self) -> Path:
        """The routes of the buses over all days."""
        return self.electric_dir / f"e{self.days}_routes_extended.rou.xml"
 
    @property
    def seed_stations_dir(self) -> Path:
        return self.electric_dir / "seed_stations"
 
    def stations_file(self, seed: int) -> Path:
        """Charging stations with the PV data of the dates of this seed."""
        return self.seed_stations_dir / f"e{self.days}_stations_{seed}.add.xml"
 
    def create_dirs(self) -> bool:
        """Create the directories of the scenario. True if the SUMO directory of the scenario is new."""
        created = not self.electric_dir.exists()
        for directory in (self.prep_dir, self.electric_dir, self.seed_stations_dir):
            directory.mkdir(parents=True, exist_ok=True)
        return created
 