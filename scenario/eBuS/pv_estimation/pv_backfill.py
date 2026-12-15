"""Fill the PV database month by month, within the PVGIS rate limit.
 
Usage:
    python pv_backfill.py --stations stations.xml --year 2023 --month 7
    python pv_backfill.py --stations stations.xml --year 2023 --month 7 --max-requests 100  # e.g. hourly cron
"""
 
import argparse
import calendar
import logging
import sys
import time
import xml.etree.ElementTree as ET
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
 
# pvgis_api_call.py imports "pv_estimation.pv_database", so the folder *containing*
# pv_estimation/ must be on sys.path (needed when running this file directly)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
 
from pv_estimation.pv_database import PVDatabase  # noqa: E402
from pv_estimation.pvgis_api_call import PVGISApiCall  # noqa: E402
 
logger = logging.getLogger(__name__)
 
# fetch(station_id, day) -> (power_rows, raw_rows), exactly what PVDatabase.store() expects
FetchFn = Callable[[str, date], tuple[list[dict], list[dict]]]
 
 
class IncompleteDataError(Exception):
    """Raised by the fetch function when PVGIS returns incomplete data for a day.
    The day is then banned and skipped from now on."""
 
 
class RateLimiter:
    """Sliding-window limiter: at most `max_calls` calls per `period_s` seconds."""
 
    def __init__(self, max_calls: int = 100, period_s: float = 3600.0):
        self.max_calls = max_calls
        self.period_s = period_s
        self._calls: deque[float] = deque()
 
    def wait(self) -> None:
        """Block until another call is allowed, then record it."""
        while True:
            now = time.monotonic()
            while self._calls and now - self._calls[0] >= self.period_s:
                self._calls.popleft()
            if len(self._calls) < self.max_calls:
                self._calls.append(now)
                return
            sleep_s = self.period_s - (now - self._calls[0]) + 0.5
            logger.info("Rate limit reached, sleeping %.0f s", sleep_s)
            time.sleep(sleep_s)
 
 
def fill_month(
    db: PVDatabase,
    year: int,
    month: int,
    station_ids: list[str],
    fetch: FetchFn,
    *,
    max_requests: int | None = None,
    limiter: RateLimiter | None = None,
    max_consecutive_errors: int = 5,
) -> dict:
    """Try every day of `month`/`year` for every station in `station_ids`.
 
    Only missing (station, day) combinations are requested, banned days are
    skipped, and days are processed one after another so each day is completed
    for all stations before the next one starts. Safe to re-run.
 
    max_requests: stop after this many requests. None = run until the month is
                  done, sleeping whenever the rate limit is hit.
    Returns counters; "aborted" is True if too many consecutive requests failed.
    """
    limiter = limiter or RateLimiter(max_calls=100, period_s=3600.0)
    stats = {
        "requests": 0,
        "stored": 0,
        "already_present": 0,
        "banned_days": 0,
        "errors": 0,
        "aborted": False,
    }
 
    stations = list(station_ids)
    if not stations:
        logger.warning("No stations to process.")
        return stats
 
    banned = db.get_banned_dates(month)
    today = date.today()
    logger.info(
        "%d-%02d: %d stations, %d banned days in this month",
        year, month, len(stations), sum(1 for d in banned if d.year == year),
    )
    consecutive_errors = 0
 
    for day_no in range(1, calendar.monthrange(year, month)[1] + 1):
        day = date(year, month, day_no)
        if day >= today:
            break  # no data for today / the future
        if day in banned:
            logger.info("%s: banned day, skipping", day)
            continue
 
        existing = db.get_existing_stations(day)
        missing = [s for s in stations if s not in existing]
        stats["already_present"] += len(stations) - len(missing)
        logger.info("%s: %d to fetch, %d already stored", day, len(missing), len(stations) - len(missing))
 
        for station_id in missing:
            if max_requests is not None and stats["requests"] >= max_requests:
                return stats
 
            limiter.wait()
            stats["requests"] += 1
            try:
                power_rows, raw_rows = fetch(station_id, day)
            except IncompleteDataError:
                logger.warning("Incomplete data on %s (station %s), banning day", day, station_id)
                db.store_banned_date(day)
                stats["banned_days"] += 1
                break  # skip remaining stations of this day
            except Exception:
                logger.exception("Request failed for station %s on %s", station_id, day)
                stats["errors"] += 1
                consecutive_errors += 1
                if consecutive_errors >= max_consecutive_errors:
                    logger.error("%d consecutive errors, aborting", consecutive_errors)
                    stats["aborted"] = True
                    return stats
                continue
 
            db.store(power_rows, raw_rows)
            stats["stored"] += 1
            consecutive_errors = 0
            logger.info("%s: stored station %s (request %d)", day, station_id, stats["requests"])
 
    return stats
 
 
@dataclass
class Station:
    """Minimal stand-in for the Station objects PVGISApiCall expects."""
 
    id: str
    area: int | None
    coordinates: str | None  # "lon,lat"
 
 
def load_stations(xml_file: Path | str) -> list[Station]:
    """Read the <chargingStation> elements (id, area, coordinates) from the XML."""
    stations = []
    for el in ET.parse(xml_file).getroot().iter("chargingStation"):
        area = el.get("area")
        stations.append(
            Station(
                id=el.get("id"),
                area=int(float(area)) if area else None,
                coordinates=el.get("coordinates"),
            )
        )
    return stations
 
 
def make_fetch(db: PVDatabase, db_file: str, stations_by_id: dict) -> FetchFn:
    """Adapter: fetch one station/day with the existing PVGISApiCall methods."""
 
    def fetch(station_id: str, day: date) -> tuple[list[dict], list[dict]]:
        station = stations_by_id[station_id]
        call = PVGISApiCall(db_file, [station], day)
        peak_power = call.calculate_kWp(station.area)
        try:
            raw_data = call.request_pv(station, peak_power)
        except ValueError:
            # request_pv already bans the day when PVGIS returns missing hours;
            # tell fill_month so it skips the remaining stations of that day
            if day in db.get_banned_dates(day.month):
                raise IncompleteDataError(str(day)) from None
            raise
        power_rows, raw_row = call.build_rows(station_id, peak_power, raw_data)
        return power_rows, [raw_row]
 
    return fetch
 
 
def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--year", type=int, required=True)
    parser.add_argument("--month", type=int, required=True, choices=range(1, 13), metavar="1-12")
    parser.add_argument("--db", default="data/pv_ebus.duckdb", help="DuckDB file (default: %(default)s)")
    parser.add_argument("--stations", required=True, help="charging stations XML file")
    parser.add_argument(
        "--max-requests",
        type=int,
        default=None,
        help="stop after this many requests (default: run until the month is done)",
    )
    args = parser.parse_args()
 
    # force=True: always log to the console, whatever other modules configured
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s", force=True)
 
    db = PVDatabase(args.db)
 
    # all XML stations that are usable for a PVGIS request
    probe = PVGISApiCall(args.db, [], date.today())
    all_stations = load_stations(args.stations)
    usable = {
        str(s.id): s
        for s in all_stations
        if s.area is not None and s.coordinates and probe.calculate_kWp(s.area) > 0
    }
    skipped = sorted(str(s.id) for s in all_stations if str(s.id) not in usable)
    logger.info("%s: %d stations in XML, %d usable", args.stations, len(all_stations), len(usable))
    if skipped:
        logger.warning("Skipping %d stations without usable area/coordinates: %s", len(skipped), skipped)
 
    stats = fill_month(
        db,
        args.year,
        args.month,
        list(usable),
        make_fetch(db, args.db, usable),
        max_requests=args.max_requests,
    )
    logger.info("Done: %s", stats)
 
 
if __name__ == "__main__":
    main()
 