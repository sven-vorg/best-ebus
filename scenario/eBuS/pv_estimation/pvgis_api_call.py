import json
import logging
from datetime import date, datetime, timedelta
from math import floor
from pathlib import Path

import requests

from pv_estimation.pv_database import PVDatabase
 
logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)
 
HOURS_PER_DAY = 24
PVGIS_URL = "http://photovoltaic-geographic-information-system.ec.europa.eu/api/v6/power/broadband"
 
 
class PVGISApiCall:
 
    def __init__(self, stations: list, start_date: date | str, db_file: Path | str):
        """stations as provided by StationIdMatching (postprocessing.station_id_matching.Station).
        Results are added to the DuckDB at db_file (see pv_database.py). Data already stored
        for a (station, date) is never requested again and never overwritten."""
        self.stations = stations
        self.db = PVDatabase(db_file)
 
        if isinstance(start_date, str):
            start_date = date.fromisoformat(start_date)
        elif isinstance(start_date, datetime):
            start_date = start_date.date()
        self.start_date = start_date
 
        self.start_time = f"{self.start_date} 00:00:00"
        self.end_time = f"{self.start_date} 23:59:59"
 
    def main(self):
        # always check the database first, only missing stations are requested
        existing = self.db.get_existing_stations(self.start_date)
        fetched, skipped, failed = 0, 0, []
 
        for station in self.stations:
            station_id = str(station.id)
            if station.area is None:
                logger.warning("No area for station %s, skipping PV.", station_id)
                continue
            if not station.coordinates:
                continue
 
            peak_power = self.calculate_kWp(station.area)
            if station_id in existing:
                skipped += 1
                stored = existing[station_id]
                if stored is not None and stored != peak_power:
                    logger.warning(
                        "Station %s: stored PV data for %s uses %s kWp, area now gives %s kWp. "
                        "Stored data is kept.", station_id, self.start_date, stored, peak_power,
                    )
                continue
 
            try:
                raw_data = self.request_pv(station, peak_power)
            except (requests.RequestException, ValueError) as error:
                logger.error("PVGIS request failed for station %s: %s", station_id, error)
                failed.append(station_id)
                continue
 
            # stored right away, so an interrupted run keeps everything fetched so far
            power_rows, raw_row = self.build_rows(station_id, peak_power, raw_data)
            self.db.store(power_rows, [raw_row])
            fetched += 1
 
        logger.info(
            "PV call for %s completed: %d fetched, %d already stored, %d failed.",
            self.start_date, fetched, skipped, len(failed),
        )
        if failed:
            logger.warning("Failed stations (retried on the next run): %s", ", ".join(failed))
 
    def request_pv(self, station, peak_power: int) -> dict:
        lon_str, lat_str = station.coordinates.split(",")
        response = requests.get(
            PVGIS_URL,
            params={
                "latitude": float(lat_str.strip()),
                "longitude": float(lon_str.strip()),
                "installation_height": 5,  # above bus roof height
                "start_time": self.start_time,
                "end_time": self.end_time,
                "surface_position_optimisation_mode": "Orientation & Tilt",
                "frequency": "Hourly",
                "timezone": "Europe/Berlin",
                "peak_power": peak_power,  # kWp
            },
            timeout=60,
        )
        response.raise_for_status()
        raw_data = response.json()
        if len(raw_data.get("power", [])) != HOURS_PER_DAY:
            raise ValueError(
                f"expected {HOURS_PER_DAY} hourly values, got {len(raw_data.get('power', []))}"
            )
        return raw_data
 
    def build_rows(self, station_id: str, peak_power: int, raw_data: dict) -> tuple[list[dict], dict]:
        midnight = datetime.combine(self.start_date, datetime.min.time())
        power_rows = [
            {
                "station_id": station_id,
                "date": self.start_date,
                "ts": midnight + timedelta(hours=i),
                "hour_offset_s": (i + 1) * 3600,
                "peak_power": peak_power,
                "power_raw": p,
                "power_scaled": p * peak_power,
            }
            for i, p in enumerate(raw_data["power"])
        ]
        raw_row = {
            "station_id": station_id,
            "date": self.start_date,
            "response": json.dumps(raw_data),
        }
        return power_rows, raw_row
 
    def calculate_kWp(self, area) -> int:
        power_per_panel = 500
        area_per_panel = 2.4
        nr_of_panels = floor(int(area) / area_per_panel)
        return floor((nr_of_panels * power_per_panel) / 1000)
 