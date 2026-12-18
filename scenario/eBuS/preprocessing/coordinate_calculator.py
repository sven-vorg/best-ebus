"""Copy of the bus stops file (berlin_bus_stops.add.xml) with a "coordinates" param (lon,lat) per bus stop.

The copy (e_bus_stops.add.xml) is the bus stops file SUMO loads and the source of the charging stations'
coordinates for the PV data (see StationIdMatching). Further params of the bus stops can be added here.
"""

from pathlib import Path

from lxml import etree
from sumolib.geomhelper import positionAtShapeOffset


class CoordinateCalculator:

    def __init__(self, net, bus_stops_file_path: Path):
        """net: the SUMO network, loaded once by the caller (sumolib.net.readNet)."""
        self.net = net
        self.bus_stops_file_path = bus_stops_file_path

        # Load the bus stops XML
        self.bus_stops_tree = etree.parse(self.bus_stops_file_path)
        self.bus_stops_root = self.bus_stops_tree.getroot()

    @staticmethod
    def stop_position(stop, lane) -> float:
        """Position of the middle of the stop on its lane [m]. A busStop has startPos and endPos (SUMO defaults:
        0 and the lane length; negative values count from the end of the lane), no single "pos"."""
        length = lane.getLength()
        start = float(stop.get("startPos", 0))
        end = float(stop.get("endPos", length))
        start, end = (p + length if p < 0 else p for p in (start, end))
        return (start + end) / 2

    def add_coordinates_to_bus_stops(self):
        for stop in self.bus_stops_root.findall("busStop"):
            lane_id = stop.get("lane")

            lane = self.net.getLane(lane_id)
            if lane is None:
                continue  # skip stops referencing an unknown lane

            shape = lane.getShape()
            x, y = positionAtShapeOffset(shape, self.stop_position(stop, lane))
            lon, lat = self.net.convertXY2LonLat(x, y)

            # remove any existing "coordinates" param to avoid duplicates
            for existing_param in stop.findall("param[@key='coordinates']"):
                stop.remove(existing_param)

            param = etree.SubElement(stop, "param")
            param.set("key", "coordinates")
            param.set("value", f"{lon:.6f},{lat:.6f}")

        return self.bus_stops_tree

    def save(self, output_path: Path):
        """Write the bus stops with coordinates to output_path; the input file stays untouched."""
        if Path(output_path).resolve() == Path(self.bus_stops_file_path).resolve():
            raise ValueError(f"Refusing to overwrite the input file {output_path}.")
        self.bus_stops_tree.write(
            output_path,
            pretty_print=True,
            xml_declaration=True,
            encoding="UTF-8",
        )
