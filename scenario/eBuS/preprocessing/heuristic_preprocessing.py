__author__ = "Sven Vorgheim"
__license__ = "GPL v2 or later (In accordance to SUMO)"
__maintainer__ = "Sven Vorgheim"
__email__ = "sven.vorgheim@fu-berlin.de"
__status__ = "Prototype"
__date__ = "02.07.2026"

# Imports
from pathlib import Path

from .filter_lines import FilterLines
from .cut_lines import CutLines
from .deadhead_calculator import DeadheadCalculator
from .termination_points import TerminationPoints
from .coordinate_calculator import CoordinateCalculator


def line_depots(selected_lines: dict[str, list[str]]) -> tuple[str, ...]:
    """The depots of the selected lines (config: line = [depot, type]), e.g. ("cicerostrasse", "muellerstrasse")."""
    return tuple(sorted({depot for depot, _ in selected_lines.values()}))


class HeuristicPreprocessing:
    """What the simulation needs from the network and the bus routes of the selected lines:
    the bus stops with coordinates, the routes trimmed to their first and last stop plus the deadhead routes
    between all termination points, and the deadhead run times. The input files of the optimization
    (trips, termination points) come from optimizer_input.py."""

    def __init__(
            self,
            net,
            routes_file: Path,
            stations_file: Path,
            selected_lines: dict[str, list[str]],
            stations_coordinates_file: Path,
            deadhead_file: Path,
            preprocessed_routes_file: Path):
        """net: the SUMO network, loaded once by the caller (sumolib.net.readNet).
        stations_file (berlin_bus_stops.add.xml) is only read, as the source of stations_coordinates_file
        (e_bus_stops.add.xml): the bus stops with coordinates, which every later step reads."""
        self.net = net
        self.routes_file = routes_file
        self.stations_file = stations_file
        self.selected_lines = selected_lines
        self.depots = line_depots(selected_lines)
        self.stations_coordinates_file = stations_coordinates_file
        self.deadhead_file = deadhead_file
        self.preprocessed_routes_file = preprocessed_routes_file

    def main(self):

        cc = CoordinateCalculator(self.net, self.stations_file)
        cc.add_coordinates_to_bus_stops()
        cc.save(self.stations_coordinates_file)

        routes_root = FilterLines(self.routes_file, self.selected_lines).main()
        termination_points = TerminationPoints(routes_root, self.depots).get_final_stop_ids()
        trimmed_root = CutLines(self.stations_coordinates_file, routes_root).trim_routes()

        # deadheads between the termination points computed above
        dc = DeadheadCalculator(
            self.net,
            self.stations_coordinates_file,
            trimmed_root,
            termination_points,
            self.deadhead_file,
            self.preprocessed_routes_file)
        dc.calculate_station_deadheads()
