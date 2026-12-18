import json
import logging
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

from pv_estimation.pv_database import PVDatabase, peak_power_kwp

logger = logging.getLogger(__name__)

HOURS_PER_DAY = 24
PVGIS_URL = "http://photovoltaic-geographic-information-system.ec.europa.eu/api/v6/power/broadband"


class PVGISApiCall:
    """One PVGIS request for one station and date (needs internet, never on the HPC). Which pairs are
    requested, the rate limit and the storing are up to pv_backfill.py."""

    def __init__(self, db_file: Path | str, pv_date: date | str):
        """db_file: the PV database (see pv_database.py), written to when PVGIS returns incomplete data
        (the date is banned then)."""
        self.db = PVDatabase(db_file)
 
        if isinstance(pv_date, str):
            pv_date = date.fromisoformat(pv_date)
        elif isinstance(pv_date, datetime):
            pv_date = pv_date.date()
        self.pv_date = pv_date
 
        self.start_time = f"{self.pv_date} 00:00:00"
        self.end_time = f"{self.pv_date} 23:59:59"
 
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
        return peak_power_kwp(area)
 