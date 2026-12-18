import calendar
import random
from datetime import date
from pathlib import Path
from pv_estimation.pv_database import PVDatabase

class PVDateSelector:
    """Selects reproducible random dates from a given month across a range of years."""

    MONTH_NAMES = {
        "de": ["januar", "februar", "märz", "april", "mai", "juni",
               "juli", "august", "september", "oktober", "november", "dezember"],
        "en": ["january", "february", "march", "april", "may", "june",
               "july", "august", "september", "october", "november", "december"],
    }

    def __init__(self, db_file: Path | str, start_year: int = 2014, end_year: int = 2025):
        # part of the selection: changing the range changes the dates of every seed
        self.start_year = start_year
        self.end_year = end_year
        # Map every month name (German and English) to its number
        self.months = {
            name: nr
            for names in self.MONTH_NAMES.values()
            for nr, name in enumerate(names, start=1)
        }
        self.db = PVDatabase(db_file, read_only=True)  # only reads the banned days

    def month_number(self, month: str | int) -> int:
        """Convert a month name or number (1-12) to its number."""
        if isinstance(month, int):
            if 1 <= month <= 12:
                return month
            raise ValueError(f"Invalid month number: {month}")

        key = month.strip().lower()
        if key.isdigit():
            return self.month_number(int(key))
        # Accept German "März" typed without the umlaut
        if key in ("maerz", "marz"):
            key = "märz"
        if key not in self.months:
            raise ValueError(f"Unknown month: {month}")
        return self.months[key]

    def date_selection(self, month: str | int = "august",
                       number_of_days: int = 4, seed: int = 42) -> list[date]:
        """Return n distinct dates from the given month, between start_year and end_year,
        in simulation order (day i of the simulation uses date i).

        Every seed has a fixed order of all days of the month in that range, banned or not; it
        does not depend on the database, so the dates of a seed never depend on which PV data is
        stored. The first n days of the order are the seed's dates. A banned one is replaced, in
        its own position, by the next day further down the order that is neither banned nor
        selected, so a newly banned day only changes that one date of the seeds that had picked
        it; every other date keeps its day of the simulation.
        Years may repeat, exact dates will not.
        """
        month_nr = self.month_number(month)
        banned_dates = self.db.get_banned_dates(month_nr)

        order = self.days_of_month(month_nr)  # chronological, the same for every seed
        if number_of_days > len(order):
            raise ValueError(f"Requested {number_of_days} dates, but month {month_nr} has only "
                             f"{len(order)} days from {self.start_year} to {self.end_year}.")
        random.Random(seed).shuffle(order)
        replacements = (d for d in order[number_of_days:] if d not in banned_dates)
        selected = []
        for d in order[:number_of_days]:
            if d in banned_dates:
                d = next(replacements, None)
                if d is None:
                    raise ValueError(
                        f"Requested {number_of_days} dates, but fewer non-banned dates "
                        f"are available in month {month_nr}."
                    )
            selected.append(d)
        return selected

    def days_of_month(self, month_nr: int) -> list[date]:
        """All days of the month in every year from start_year to end_year, chronological."""
        return [
            date(year, month_nr, day)
            for year in range(self.start_year, self.end_year + 1)
            for day in range(1, calendar.monthrange(year, month_nr)[1] + 1)
        ]