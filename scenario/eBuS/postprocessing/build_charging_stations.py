"""Skript to create the charging stations provided by StationIdMatching.

Each charging station can carry a stationary energy storage and a PV energy source,
which are simulated inside SUMO (MSStationaryEnergyStorage / MSEnergySourcePV).
Both are configured through <param> children of the <chargingStation>:
    ses.maximumStorageCapacity  capacity [Wh], enables the storage
    ses.stateOfChargeStartUp    initial state of charge as fraction of capacity [0..1]
    ses.drawTarget              passive grid draw until this fraction of capacity [0..1]
    ses.drawPower               passive grid draw power [W]
    pv.energyValueList          space separated PV energy per time frame [Wh]
    pv.timeFrame                length of one time frame [s], value k covers (k * timeFrame, (k + 1) * timeFrame]
"""
import datetime
import logging
from datetime import date
from pathlib import Path

from lxml import etree

from pv_estimation.pv_database import PVDatabase, needs_pv_data, peak_power_kwp

from .station_id_matching import Station

logger = logging.getLogger(__name__)


def format_value(value: float) -> str:
    """Write numbers without float noise, e.g. 67612.7717175 -> "67612.772", 0.0 -> "0"."""
    return f"{value:.3f}".rstrip("0").rstrip(".")


class ChargingStations:

    def __init__(
            self,
            stations: list[Station],
            output_file: Path,
            power: int = 150000,
            total_power_factor: float = 2,
            allow_depot_charging: bool = True,
            depot_total_power_factor: float = 2,
            ses_maximumStorageCapacity: float | None = None,
            ses_factor: float | None = None,
            ses_stateOfChargeStartUp: float = 0.0,
            ses_drawTarget: float = 0.0,
            ses_drawPower: float = 0.0,
            pv_db_file: Path | None = None,
            pv_dates: list[date] | None = None,
            pv_factor: float = 1.0,
            pv_timeFrame: int = 3600,
            ):
        """stations as provided by StationIdMatching, written to output_file (e_stations.add.xml).
        ses_maximumStorageCapacity sets the same storage capacity (Wh) for every station.
        Alternatively ses_factor sizes each station's storage as ses_factor * its PV peak power (kWp),
        giving the capacity in kWh. ses_maximumStorageCapacity takes precedence.
        Without both no storage is created, unless the station has PV data, then a storage
        of capacity 0 is created so the PV energy can be used directly.
        ses_drawPower is in W.
        pv_db_file is the DuckDB written by PVGISApiCall (see pv_database.py), pv_dates the
        simulated days in simulation order (they need not be consecutive). The 24 hourly PV
        energy values (Wh) of every date are stitched together, so the list has
        24 * len(pv_dates) values and day i of the simulation uses pv_dates[i].
        pv_factor scales those PV values.
        Without pv_db_file and pv_dates (a scenario without PV) no station gets PV data; the peak power for
        ses_factor then comes from the station areas (the rule the stored PV data is based on)."""
        self.stations = stations
        self.OUTPUT_FILE = output_file
        self.POWER = power
        self.TOTAL_POWER_FACTOR = total_power_factor
        self.ALLOW_DEPOT_CHARGING = allow_depot_charging
        self.DEPOT_TOTAL_POWER_FACTOR = depot_total_power_factor

        if pv_factor < 0:
            raise ValueError("pv_factor must not be negative.")
        if pv_timeFrame <= 0:
            raise ValueError("pv_timeFrame must be positive.")
        if (pv_db_file is None) != (pv_dates is None):
            raise ValueError("pv_db_file and pv_dates must be given together.")
        if pv_dates is not None and not pv_dates:
            raise ValueError("pv_dates must contain at least one date.")
        self.ses_maximumStorageCapacity = ses_maximumStorageCapacity
        self.ses_factor = ses_factor
        self.ses_stateOfChargeStartUp = ses_stateOfChargeStartUp
        self.ses_drawTarget = ses_drawTarget # in % of Capacity
        self.ses_drawPower = ses_drawPower # in W
        self.pv_factor = pv_factor
        self.pv_timeFrame = pv_timeFrame
        self.peak_power, self.pv_data = self.pv_lookup(pv_db_file, pv_dates)

    def pv_lookup(
            self, pv_db_file: Path | None, pv_dates: list[date] | None
    ) -> tuple[dict[str, float], dict[str, list[float]]]:
        """Read the scaled PV data of every date in pv_dates and return
        ({station_id: peak_power (kWp)}, {station_id: [Wh per hour]}).
        Each date contributes its 24 hourly values, appended in the given order.
        Only stations that need PV data (needs_pv_data) get it; stored rows of stations below one kWp
        are ignored, so the result never depends on what else happens to be stored.
        Raises if a station that needs PV data lacks it on any date (ebus_main checks this before).
        Without a database: the peak power from the station areas and no PV data."""
        if pv_db_file is None or pv_dates is None:
            return {str(s.id): float(peak_power_kwp(s.area)) for s in self.stations if needs_pv_data(s)}, {}
        if not Path(pv_db_file).exists():
            raise FileNotFoundError(f"PV database {pv_db_file} not found, run PVGISApiCall first.")
        database = PVDatabase(pv_db_file, read_only=True)
        station_ids = [str(station.id) for station in self.stations if needs_pv_data(station)]
        if not station_ids:
            return {}, {}

        peak_power: dict[str, float] = {}
        per_day: list[dict[str, list[float]]] = []
        for i, day in enumerate(pv_dates):
            # raises a ValueError naming the day if the database has no data for it
            df = database.get_scaled_power(day, station_ids).set_index("station_id")
            df.index = df.index.astype(str)

            day_peak_power = df["peak_power"].astype(float).to_dict()
            if i == 0:
                peak_power = day_peak_power
            else:
                changed = [s for s, p in day_peak_power.items() if s in peak_power and p != peak_power[s]]
                if changed:
                    logger.warning("Peak power on %s differs from %s for stations %s, using the first date's.",
                                   day, pv_dates[0], ", ".join(changed))

            hour_columns = sorted((c for c in df.columns if c != "peak_power"), key=int)
            if len(hour_columns) != 24:
                raise ValueError(f"PV data of {day} has {len(hour_columns)} hourly values, expected 24.")
            per_day.append({
                station_id: row.astype(float).tolist()
                for station_id, row in df[hour_columns].iterrows()
            })

        complete = set(per_day[0]).intersection(*per_day[1:])
        missing = {
            day: sorted(set(station_ids) - set(day_values))
            for day, day_values in zip(pv_dates, per_day)
            if set(station_ids) - set(day_values)
        }
        if missing:
            details = "; ".join(f"{day}: {', '.join(ids)}" for day, ids in missing.items())
            raise ValueError(f"PV data missing in {pv_db_file} for {details}")
        pv_data = {
            station_id: [value for day_values in per_day for value in day_values[station_id]]
            for station_id in complete
        }
        return peak_power, pv_data

    def storage_capacity(self, station_id: str) -> float | None:
        """Storage capacity (Wh) of a station or None if it has no storage."""
        if self.ses_maximumStorageCapacity is not None:
            return self.ses_maximumStorageCapacity
        if self.ses_factor is not None:
            if station_id not in self.peak_power:
                # no PV installation (no area/coordinates or below one kWp, see needs_pv_data):
                # a storage sized by the PV peak power would have capacity 0
                return None
            return self.peak_power[station_id] * self.ses_factor * 1000
        return None

    def pv_values(self, station_id: str) -> list[float] | None:
        """PV energy per time frame (Wh) of a station or None if it has no PV data."""
        if station_id not in self.pv_data:
            return None
        return [value * self.pv_factor for value in self.pv_data[station_id]]

    def add_energy_params(self, charging_station: etree._Element):
        """Add the ses.* and pv.* params to a charging station element."""
        station_id = charging_station.get("id")
        capacity = self.storage_capacity(station_id)
        pv_values = self.pv_values(station_id)
        if capacity is None and pv_values is None:
            return
        if capacity is None:
            # SUMO ignores a PV source without storage, capacity 0 uses the PV energy directly
            capacity = 0.0
        params = {
            "ses.maximumStorageCapacity": format_value(capacity),
            "ses.stateOfChargeStartUp": format_value(self.ses_stateOfChargeStartUp),
            "ses.drawTarget": format_value(self.ses_drawTarget),
            "ses.drawPower": format_value(self.ses_drawPower),
        }
        if pv_values is not None:
            params["pv.energyValueList"] = " ".join(format_value(value) for value in pv_values)
            params["pv.timeFrame"] = str(self.pv_timeFrame)
        for key, value in params.items():
            etree.SubElement(charging_station, "param", key=key, value=value)

    def charging_station_element(self, station: Station) -> etree._Element:
        """Create a <chargingStation> with its energy params, attributes set to None are left out."""
        if station.depot:
            power = 150000 if self.ALLOW_DEPOT_CHARGING else 0
            total_power = power * self.DEPOT_TOTAL_POWER_FACTOR
            charge_delay = None
        else:
            power = self.POWER
            total_power = self.POWER * self.TOTAL_POWER_FACTOR
            charge_delay = "21"
        attributes = {
            "id": station.id,
            "name": station.name,
            "lane": station.lane,
            "startPos": station.startPos,
            "endPos": station.endPos,
            "power": power,
            "totalPower": total_power,
            "efficiency": "0.95",
            "chargeInTransit": "false",
            "friendlyPos": "true",
            "parkingLength": station.parkingLength,
            "chargeDelay": charge_delay,
            "coordinates": station.coordinates,
            "area": station.area,
        }
        charging_station = etree.Element(
            "chargingStation",
            {key: str(value) for key, value in attributes.items() if value is not None},
        )
        self.add_energy_params(charging_station)
        return charging_station

    def main(self):

        # Create the root element
        additional = etree.Element(
            "additional",
            nsmap={"xsi": "http://www.w3.org/2001/XMLSchema-instance"}
            )
        additional.append(
            etree.Comment(
                f"Generated using {type(self).__name__} Skript on {str(datetime.datetime.now())}")
                )

        for station in self.stations:
            additional.append(self.charging_station_element(station))

        with_storage = len(additional.findall("chargingStation/param[@key='ses.maximumStorageCapacity']"))
        with_pv = len(additional.findall("chargingStation/param[@key='pv.energyValueList']"))
        logger.info("Created %s charging stations, %s with storage, %s with PV.",
                    len(self.stations), with_storage, with_pv)

        # Write the XML to a file
        tree = etree.ElementTree(additional)
        tree.write(
            str(self.OUTPUT_FILE),
            pretty_print=True,
            xml_declaration=True,
            encoding="UTF-8",
        )