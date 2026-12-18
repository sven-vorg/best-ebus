from __future__ import annotations
import logging
from pathlib import Path
from lxml import etree

from .scenario_inputs import ScenarioInputs

logger = logging.getLogger(__name__)

class BuildVehicles:
    def __init__(
        self,
        inputs: ScenarioInputs,
        vehicles_output: Path,
        soc_percentage: int,
        offset: int | None = None,
    ):
        """One vehicle per bus of the solution (inputs: see ScenarioInputs), its vType and battery capacity
        from e_type.add.xml (the vType whose friendly_name is the bus_type_name of the solution)."""
        self.inputs = inputs
        self.VEHICLES_OUTPUT = vehicles_output
        self.SOC_PERCENTAGE = soc_percentage
        self.OFFSET = offset

    def main(self):
        nsmap = {"xsi": "http://www.w3.org/2001/XMLSchema-instance"}
        vehicles_root = etree.Element("routes", nsmap=nsmap)

        for bus in self.inputs.solution["bus_assignments"]:
            self._build_vehicles(bus, vehicles_root)

        self.run_sort_routes(vehicles_root)
        self._write_xml(vehicles_root, self.VEHICLES_OUTPUT)
        logger.info("Wrote %s", self.VEHICLES_OUTPUT)


    def _build_vehicles(self, bus, vehicles_root):
        bus_id = f"bus_{bus['bus_id']}"
        vehicle_type = self.inputs.vehicle_type(bus["bus_type_name"], bus["bus_id"])
        vehicle = etree.SubElement(
            vehicles_root,
            "vehicle",
            id=bus_id,
            type=vehicle_type.id,
            route=f"{bus_id}_route",
            depart=str(self.calculate_departure(bus, self.OFFSET)),
            color="1,0,0",
        )
        # state of charge at the start of the simulation [Wh]
        etree.SubElement(
            vehicle,
            "param",
            key="device.battery.chargeLevel",
            value=str(vehicle_type.capacity / 100 * self.SOC_PERCENTAGE),
        )

    def calculate_departure(self, bus, offset = None) -> int:

        if offset is None:
            return 0

        trip_sequence: list = bus["trip_sequence"]
        # the depot's bus stop, from the depot number of the solution (station_id_mapping.txt)
        start_depot = self.inputs.stop_ids[str(bus["start_depot"])]

        first_trip = self.inputs.trips[trip_sequence[0]]
        deadhead_start = self.inputs.deadheads[(start_depot, first_trip.start_stop)]

        return max(0, int(first_trip.depart - deadhead_start - offset))


    def run_sort_routes(self, root: etree.Element) -> None:
        """
        SUMO requires vehicles in a route file to appear in ascending
        departure order, so sort the vehicle elements in place by depart.
        """
        root[:] = sorted(root, key=lambda vehicle: int(vehicle.get("depart")))

    def _write_xml(self, root: etree.Element, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        etree.ElementTree(root).write(
            str(path),
            encoding="UTF-8",
            xml_declaration=True,
            pretty_print=True,
            )
