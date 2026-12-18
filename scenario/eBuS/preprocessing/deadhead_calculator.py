# Imports
import lxml.etree as etree
import logging
import pandas as pd
from pathlib import Path

logger = logging.getLogger(__name__)

class DeadheadCalculator():

    def __init__(
            self,
            net,
            stations: Path,
            routes_root,
            termination_points: set[str],
            deadhead_file: Path,
            routes_file: Path,
        ):
        # SUMO network, loaded once by the caller (sumolib.net.readNet)
        self.net = net
        # Routes (already parsed/trimmed upstream)
        self.routes_root = routes_root
        # Parse Stations
        self.station_root = etree.parse(stations).getroot()
        # bus stop ids of the first / last stops of the lines and of the depots (TerminationPoints)
        self.termination_points = termination_points
        # Set Output: run times and routes between all termination points
        self.deadhead_file = deadhead_file
        self.routes_file = routes_file

    def _get_stations(self):
        stations = []
        for bus_stop in self.station_root.findall("busStop"):
            if bus_stop.attrib["id"] in self.termination_points:
                lane = bus_stop.attrib["lane"]
                edge = lane.rsplit("_", 1)[0]
                stations.append({
                    "id": bus_stop.attrib["id"],
                    "name": bus_stop.attrib["name"],
                    "edge": edge,
                    "end_pos": bus_stop.attrib["endPos"],
                    "start_pos": bus_stop.attrib["startPos"],
                })
        return stations

    def _write_deadhead_time(self, time_rows):
        pd.DataFrame(time_rows).to_csv(
            self.deadhead_file,
            sep=";",
            index=False
        )
        logger.info("Written %s", self.deadhead_file)

    def calculate_station_deadheads(self):
        logger.info("Starting Network Deadhead Calculations")
        time_rows = []
        routes = []

        selected = self._get_stations()

        for origin in selected:
            from_edge = self.net.getEdge(origin["edge"])
            from_pos = float(origin["end_pos"])
            for dest in selected:
                to_edge = self.net.getEdge(dest["edge"])
                to_pos = float(dest["start_pos"])
                edges, cost = self.net.getFastestPath(
                    from_edge, to_edge, fromPos=from_pos, toPos=to_pos
                )
                edge_ids = [edge.getID() for edge in edges]
                time_rows.append({
                    "FromStopID": origin["id"],
                    "ToStopID": dest["id"],
                    "RunTime": round(cost),
                })
                routes.append({
                    "FromStopID": origin["id"],
                    "ToStopID": dest["id"],
                    "Edges": " ".join(edge_ids),
                })
        
        logger.info("Completed Network Deadhead Calculations")

        self._write_deadhead_time(time_rows)

        for route in routes:
            etree.SubElement(
                self.routes_root,
                "route",
                id=f"{route['FromStopID']}_{route['ToStopID']}",
                color="0,153,153",
                edges=route["Edges"],
            )

        etree.indent(self.routes_root, space="    ")
        tree = etree.ElementTree(self.routes_root)
        tree.write(
            self.routes_file,
            encoding="utf-8",
            xml_declaration=True,
            pretty_print=True,
        )
        logger.info("Written %s", self.routes_file)