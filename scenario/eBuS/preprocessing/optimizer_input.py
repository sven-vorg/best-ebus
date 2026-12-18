"""Input files of the optimization (the heuristic) for the lines and depots of a scenario config.

Not part of the simulation pipeline (ebus_main.py), which only needs the routes and deadheads.
Writes to files/scenarios/<scenario>/ (or <EBUS_WORK_DIR>/scenarios/<scenario>/):
    trips_best.txt           trips of the selected lines
    termination_points.txt   first and last stops of the lines plus the depots
    deadhead_times.txt       run times between all termination points
and, as the pipeline does, the bus stops with coordinates and the preprocessed routes.

Usage (from scenario/eBuS):
    python preprocessing/optimizer_input.py summer
"""
import argparse
import logging
import sys
import tomllib
from pathlib import Path

# the eBuS folder on sys.path, so the pipeline's modules import when this file is run directly
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sumolib  # noqa: E402
from lxml import etree  # noqa: E402

from paths import (  # noqa: E402
    BUS_ROUTES_FILE, BUS_STOPS_FILE, NETWORK_FILE, ScenarioPaths, resolve_config, scenario_name,
)
from preprocessing.filter_lines import FilterLines  # noqa: E402
from preprocessing.heuristic_preprocessing import HeuristicPreprocessing, line_depots  # noqa: E402
from preprocessing.termination_points import TerminationPoints  # noqa: E402

logger = logging.getLogger(__name__)


def write_optimizer_input(config_name: str) -> Path:
    """Write the optimization's input files of the scenario config; returns their folder."""
    config_path = resolve_config(config_name)
    with open(config_path, "rb") as f:
        config = tomllib.load(f)
    lines = config["heuristic_preprocessing"]["lines"]
    paths = ScenarioPaths(scenario_name(config_path), config["simulation"]["days"])
    paths.create_dirs()

    net = sumolib.net.readNet(str(NETWORK_FILE))
    # the same preprocessing as the pipeline: bus stops with coordinates, deadhead times and routes
    HeuristicPreprocessing(
        net=net,
        routes_file=BUS_ROUTES_FILE,
        stations_file=BUS_STOPS_FILE,
        selected_lines=lines,
        stations_coordinates_file=paths.bus_stops,
        deadhead_file=paths.deadhead,
        preprocessed_routes_file=paths.preprocessed_routes,
    ).main()

    # the optimization's own files, from the routes of the selected lines
    filtered = FilterLines(BUS_ROUTES_FILE, lines)
    routes_root = filtered.main()
    filtered.write_trips(etree.parse(str(paths.bus_stops)).getroot(), paths.trips_best)
    TerminationPoints(routes_root, line_depots(lines)).write(paths.termination_points)

    for path in (paths.trips_best, paths.termination_points, paths.deadhead):
        logger.info("Written %s", path)
    return paths.prep_dir


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("config", help='scenario config: a path, a file name in configs/ or a scenario name')
    write_optimizer_input(parser.parse_args().config)
