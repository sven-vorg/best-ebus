"""The optimizer's solution and the tables it refers to, read once per scenario.

StationIdMatching, BuildVehicles and BuildRoutes get one ScenarioInputs instead of file paths, so every
file is parsed once and the classes work on plain dicts.
"""
from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path

from lxml import etree


@dataclass(frozen=True)
class Trip:
    """One trip of the timetable (trips_vbb.txt)."""
    original_id: str  # its route in the preprocessed routes, e.g. "101_9633"
    start_stop: str
    end_stop: str
    depart: float  # [s]
    arrive: float  # [s]


@dataclass(frozen=True)
class VehicleType:
    """A vType of e_type.add.xml, found by its friendly_name (the bus_type_name in the solution)."""
    id: str
    capacity: float  # battery capacity [Wh]


@dataclass(frozen=True)
class ScenarioInputs:
    solution: dict
    stop_ids: dict[str, str]  # number of a station or depot in the solution (as str) -> bus stop id
    trips: dict[int, Trip]  # TRIP_ID -> trip
    deadheads: dict[tuple[str, str], int]  # (from stop, to stop) -> run time [s]
    vehicle_types: dict[str, VehicleType]  # friendly_name -> vType

    @classmethod
    def load(cls, solution_file: Path, station_id_file: Path, trip_file: Path, deadhead_file: Path,
             type_file: Path) -> ScenarioInputs:
        """solution_file: the optimizer's solution; station_id_file: station_id_mapping.txt (its "stops" section);
        trip_file: trips_vbb.txt; deadhead_file: deadhead_times.txt of the preprocessing; type_file: the vehicle
        types (e_type.add.xml) with a friendly_name param per vType."""
        with open(solution_file, encoding="utf-8") as f:
            solution = json.load(f)
        with open(station_id_file, encoding="utf-8") as f:
            stop_ids = json.load(f)["stops"]
        with open(trip_file, newline="", encoding="utf-8") as f:
            trips = {
                int(row["TRIP_ID"]): Trip(
                    original_id=row["ORIGINAL_TRIP_ID"],
                    start_stop=row["START_STOP_ID"],
                    end_stop=row["END_STOP_ID"],
                    depart=float(row["START_TIMESTAMP"]),
                    arrive=float(row["END_TIMESTAMP"]),
                )
                for row in csv.DictReader(f, delimiter=";")
            }
        with open(deadhead_file, newline="", encoding="utf-8") as f:
            deadheads = {(row["FromStopID"], row["ToStopID"]): int(row["RunTime"])
                         for row in csv.DictReader(f, delimiter=";")}
        vehicle_types = {}
        for vtype in etree.parse(str(type_file)).getroot().iter("vType"):
            name = vtype.find("param[@key='friendly_name']")
            capacity = vtype.find("param[@key='device.battery.capacity']")
            if name is not None and capacity is not None:
                vehicle_types[name.get("value")] = VehicleType(vtype.get("id"), float(capacity.get("value")))
        return cls(solution, stop_ids, trips, deadheads, vehicle_types)

    def vehicle_type(self, bus_type_name: str, bus_id) -> VehicleType:
        """The vType of a bus type of the solution; raises if no vType has it as friendly_name."""
        if bus_type_name not in self.vehicle_types:
            raise ValueError(f"Bus {bus_id}: no vType in e_type.add.xml has friendly_name '{bus_type_name}' "
                             f"(known: {', '.join(sorted(self.vehicle_types))})")
        return self.vehicle_types[bus_type_name]
