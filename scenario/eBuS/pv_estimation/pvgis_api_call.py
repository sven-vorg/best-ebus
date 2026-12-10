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
 
    def __init__(self, db_file: Path | str, stations: list, pv_date: date | str):
        """stations as provided by StationIdMatching (postprocessing.station_id_matching.Station).
        Results are added to the DuckDB at db_file (see pv_database.py). Data already stored
        for a (station, date) is never requested again and never overwritten."""
        self.stations = stations
        self.db = PVDatabase(db_file)
 
        if isinstance(pv_date, str):
            pv_date = date.fromisoformat(pv_date)
        elif isinstance(pv_date, datetime):
            pv_date = pv_date.date()
        self.pv_date = pv_date
 
        self.start_time = f"{self.pv_date} 00:00:00"
        self.end_time = f"{self.pv_date} 23:59:59"
 
    def main(self):
        # always check the database first, only missing stations are requested
        existing = self.db.get_existing_stations(self.pv_date)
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
                        "Stored data is kept.", station_id, self.pv_date, stored, peak_power,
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
            self.pv_date, fetched, skipped, len(failed),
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
        power = raw_data.get("power", [])
        if len(power) != HOURS_PER_DAY:
            raise ValueError(f"expected {HOURS_PER_DAY} hourly values, got {len(power)}")
        missing = [hour for hour, value in enumerate(power) if value is None]
        if missing:
            self.db.store_banned_date(date=self.pv_date)
            raise ValueError(f"PVGIS returned no value for hours {missing} on {self.pv_date}")
        return raw_data
 
    def build_rows(self, station_id: str, peak_power: int, raw_data: dict) -> tuple[list[dict], dict]:
        midnight = datetime.combine(self.pv_date, datetime.min.time())
        power_rows = [
            {
                "station_id": station_id,
                "date": self.pv_date,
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
            "date": self.pv_date,
            "response": json.dumps(raw_data),
        }
        return power_rows, raw_row
 
    def calculate_kWp(self, area) -> int:
        power_per_panel = 500
        area_per_panel = 2.4
        nr_of_panels = floor(int(area) / area_per_panel)
        return floor((nr_of_panels * power_per_panel) / 1000)
 