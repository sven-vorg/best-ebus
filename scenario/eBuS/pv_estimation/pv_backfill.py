"""Fill the PV database from PVGIS, within the PVGIS rate limit. The only way PV data is fetched (needs
internet, so never on the HPC); the pipeline itself only checks the database.

Usage:
    # exactly the (date, station) pairs a run is missing (written by ebus_main.py, e.g. with --pv-only)
    python pv_backfill.py --missing ../../sumo/output/pv_missing_<run_id>.csv
    # a whole month for the stations of a stations file
    python pv_backfill.py --stations stations.xml --year 2023 --month 7
    python pv_backfill.py --stations stations.xml --year 2023 --month 7 --max-requests 100  # e.g. hourly cron
"""

import argparse
import calendar
import csv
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
 
from paths import PV_DATABASE_FILE  # noqa: E402
from pv_estimation.pv_database import PVDatabase, needs_pv_data  # noqa: E402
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
 
 
def fill(
    db: PVDatabase,
    wanted: dict[date, list[str]],
    fetch: FetchFn,
    *,
    max_requests: int | None = None,
    limiter: RateLimiter | None = None,
    max_consecutive_errors: int = 5,
) -> dict:
    """Request every (day, station) pair of `wanted` ({day: station ids}) the database lacks.

    Only missing pairs are requested, banned days are skipped, and days are
    processed one after another so each day is completed for all its stations
    before the next one starts. Safe to re-run.

    max_requests: stop after this many requests. None = run until all days are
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
    consecutive_errors = 0

    for day in sorted(wanted):
        stations = wanted[day]
        if day in db.get_banned_dates(day.month):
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


def fill_month(db: PVDatabase, year: int, month: int, station_ids: list[str], fetch: FetchFn, **kwargs) -> dict:
    """Try every day of `month`/`year` before today for every station in `station_ids` (see fill)."""
    stations = list(station_ids)
    today = date.today()
    days = [date(year, month, day_no) for day_no in range(1, calendar.monthrange(year, month)[1] + 1)]
    days = [day for day in days if day < today]  # no data for today / the future
    if not stations:
        logger.warning("No stations to process.")
    else:
        banned = db.get_banned_dates(month)
        logger.info(
            "%d-%02d: %d stations, %d banned days in this month",
            year, month, len(stations), sum(1 for d in banned if d.year == year),
        )
    return fill(db, {day: stations for day in days} if stations else {}, fetch, **kwargs)

 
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


def load_missing(csv_file: Path | str) -> tuple[dict[date, list[str]], list[Station]]:
    """Read a pv_missing_<run_id>.csv of ebus_main: ({date: station ids}, the stations)."""
    wanted: dict[date, list[str]] = {}
    stations: dict[str, Station] = {}
    with open(csv_file, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            station_id = row["station_id"]
            wanted.setdefault(date.fromisoformat(row["date"]), []).append(station_id)
            area = row["area"]
            stations[station_id] = Station(id=station_id, area=int(float(area)) if area else None,
                                           coordinates=row["coordinates"] or None)
    return wanted, list(stations.values())


def make_fetch(db: PVDatabase, db_file: str, stations_by_id: dict) -> FetchFn:
    """Adapter: fetch one station/day with the existing PVGISApiCall methods."""

    def fetch(station_id: str, day: date) -> tuple[list[dict], list[dict]]:
        station = stations_by_id[station_id]
        call = PVGISApiCall(db_file, day)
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
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--missing", metavar="CSV",
                        help="pv_missing_<run_id>.csv written by ebus_main.py: fetch exactly these (date, station) pairs")
    source.add_argument("--stations", help="charging stations XML file: fill --year/--month for its stations")
    parser.add_argument("--year", type=int)
    parser.add_argument("--month", type=int, choices=range(1, 13), metavar="1-12")
    parser.add_argument("--db", default=str(PV_DATABASE_FILE),
                        help="DuckDB file (default: the pipeline's PV database, see EBUS_PV_DB in paths.py: %(default)s)")
    parser.add_argument(
        "--max-requests",
        type=int,
        default=None,
        help="stop after this many requests (default: run until all pairs are done)",
    )
    args = parser.parse_args()
    if args.stations and (args.year is None or args.month is None):
        parser.error("--stations needs --year and --month")

    # force=True: always log to the console, whatever other modules configured
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s", force=True)

    db = PVDatabase(args.db)

    if args.missing:
        wanted, all_stations = load_missing(args.missing)
        source_name = args.missing
    else:
        wanted, all_stations = None, load_stations(args.stations)
        source_name = args.stations

    # all stations that are usable for a PVGIS request (the same rule as the pipeline's check)
    usable = {str(s.id): s for s in all_stations if needs_pv_data(s)}
    skipped = sorted(str(s.id) for s in all_stations if str(s.id) not in usable)
    logger.info("%s: %d stations, %d usable", source_name, len(all_stations), len(usable))
    if skipped:
        logger.warning("Skipping %d stations without usable area/coordinates: %s", len(skipped), skipped)
    # the areas the fetched data is based on
    db.add_station_areas({s.id: s.area for s in all_stations if s.area is not None})

    fetch = make_fetch(db, args.db, usable)
    if args.missing:
        wanted = {day: [s for s in ids if s in usable] for day, ids in wanted.items()}
        logger.info("%d (date, station) pairs on %d dates", sum(map(len, wanted.values())), len(wanted))
        stats = fill(db, wanted, fetch, max_requests=args.max_requests)
    else:
        stats = fill_month(db, args.year, args.month, list(usable), fetch, max_requests=args.max_requests)
    logger.info("Done: %s", stats)
    if args.missing:
        logger.info("Check again with ebus_main.py <scenarios> --pv-only: a day banned now gives the seeds that "
                    "had it a replacement date, which may need fetching as well.")
 
 
if __name__ == "__main__":
    main()
 