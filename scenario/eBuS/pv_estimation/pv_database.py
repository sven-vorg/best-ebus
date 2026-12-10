from datetime import date
from pathlib import Path

import duckdb
import pandas as pd

SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS pv_power (
        station_id    VARCHAR   NOT NULL,
        date          DATE      NOT NULL,   -- start_date of the request
        ts            TIMESTAMP NOT NULL,   -- hour of the value (Europe/Berlin)
        hour_offset_s INTEGER   NOT NULL,   -- (i+1)*3600, as in the old CSV columns
        peak_power    DOUBLE    NOT NULL,   -- kWp
        power_raw     DOUBLE,               -- as returned by PVGIS
        power_scaled  DOUBLE,               -- raw * peak_power
        PRIMARY KEY (station_id, ts)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS pv_raw_response (
        station_id VARCHAR NOT NULL,
        date       DATE    NOT NULL,
        response   JSON,                    -- complete PVGIS answer
        PRIMARY KEY (station_id, date)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS pv_area_estimation (
        station_id VARCHAR NOT NULL,
        area       INTEGER NOT NULL,        -- available area for PV installation at the station
        PRIMARY KEY (station_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS banned_days (
        date DATE NOT NULL,
        PRIMARY KEY (date)
    )
    """,
]


class PVDatabase:
    """DuckDB storage for PVGIS results. Creates the schema on init."""

    def __init__(self, db_file: Path | str):
        self.db_file = Path(db_file)
        self.db_file.parent.mkdir(parents=True, exist_ok=True)
        self.create_schema()

    def _connect(self) -> duckdb.DuckDBPyConnection:
        return duckdb.connect(
            str(self.db_file),
            config={"storage_compatibility_version": "v1.5.0"},
        )

    def create_schema(self) -> None:
        con = self._connect()
        try:
            for statement in SCHEMA:
                con.execute(statement)
        finally:
            con.close()

    def add_station_area(self, station_id: str | int, area: int | float) -> None:
        """Add the PV area estimation of a station, or update it if the station
        already has one."""
        area = int(area)  # same truncation as PVGISApiCall.calculate_kWp
        if area < 0:
            raise ValueError(f"area must not be negative, got {area}.")
        con = self._connect()
        try:
            con.execute(
                """
                INSERT INTO pv_area_estimation (station_id, area) VALUES (?, ?)
                ON CONFLICT (station_id) DO UPDATE SET area = excluded.area
                """,
                [str(station_id), area],
            )
        finally:
            con.close()

    def get_existing_stations(self, day: date) -> dict[str, float | None]:
        """Stations already fetched for this date (other dates don't matter),
        mapped to the peak power (kWp) their stored data was fetched with."""
        con = self._connect()
        try:
            rows = con.execute(
                """
                SELECT r.station_id, p.peak_power
                FROM pv_raw_response r
                LEFT JOIN (
                    SELECT DISTINCT station_id, peak_power FROM pv_power WHERE date = ?
                ) p USING (station_id)
                WHERE r.date = ?
                """,
                [day, day],
            ).fetchall()
        finally:
            con.close()
        return {str(station_id): peak_power for station_id, peak_power in rows}

    def get_scaled_power(self, day: date, station_ids: list[str] | None = None) -> pd.DataFrame:
        """Scaled PV power of one date in wide format, one row per station:
        station_id, peak_power, "3600", "7200", ... (hour columns as strings,
        like the old CSV). Optionally restricted to station_ids."""
        query = (
            "SELECT station_id, peak_power, hour_offset_s, power_scaled "
            "FROM pv_power WHERE date = ?"
        )
        params: list = [day]
        if station_ids is not None:
            query += " AND list_contains(?, station_id)"
            params.append([str(s) for s in station_ids])
        con = self._connect()
        try:
            long_df = con.execute(query, params).df()
        finally:
            con.close()
        if long_df.empty:
            raise ValueError(f"No PV data for {day} in {self.db_file}")
        wide = (
            long_df.pivot(
                index=["station_id", "peak_power"],
                columns="hour_offset_s",
                values="power_scaled",
            )
            .sort_index(axis=1)
            .reset_index()
        )
        wide.columns = [str(c) for c in wide.columns]
        return wide

    def store(self, power_rows: list[dict], raw_rows: list[dict]) -> None:
        """Add power values and raw responses in one transaction.
        Existing (station, date) rows are never overwritten."""
        power_df = pd.DataFrame(power_rows)
        raw_df = pd.DataFrame(raw_rows)
        con = self._connect()
        try:
            con.register("power_df", power_df)
            con.register("raw_df", raw_df)
            con.execute("BEGIN TRANSACTION")
            con.execute(
                """
                INSERT INTO pv_power
                SELECT station_id, date, ts, hour_offset_s,
                       peak_power, power_raw, power_scaled
                FROM power_df
                ON CONFLICT DO NOTHING
                """
            )
            con.execute(
                """
                INSERT INTO pv_raw_response
                SELECT station_id, date, response::JSON FROM raw_df
                ON CONFLICT DO NOTHING
                """
            )
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
        finally:
            con.close()

    def store_banned_date(self, date: date) -> None:
        """Stores dates with incomplete PC data in the banned_days table."""
        con = self._connect()
        try:
            con.execute(
                """
                INSERT INTO banned_days (date)
                VALUES (?)
                ON CONFLICT DO NOTHING
                """,
                [date]
            )
        finally:
            con.close()

    def get_banned_dates(self, month: int) -> set[date]:
        """Return banned dates for the given month."""
        con = self._connect()
        try:
            result = con.execute(
                """
                SELECT date
                FROM banned_days
                WHERE EXTRACT(MONTH FROM date) = ?
                """,
                [month]
            ).fetchall()

            return {row[0] for row in result}
        finally:
            con.close()