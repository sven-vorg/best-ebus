import random
from datetime import date, timedelta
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
        self.start = date(start_year, 1, 1)
        self.end = date(end_year, 12, 31)
        # Map every month name (German and English) to its number
        self.months = {
            name: nr
            for names in self.MONTH_NAMES.values()
            for nr, name in enumerate(names, start=1)
        }
        self.db = PVDatabase(db_file)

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
        """Return n distinct dates from the given month, between start_year and end_year.

        The same inputs and seed always produce the same output.
        Years may repeat, exact dates will not.
        """
        month_nr = self.month_number(month)

        banned_dates = self.db.get_banned_dates(month_nr)

        all_days = (self.start + timedelta(days=i)
                    for i in range((self.end - self.start).days + 1))
        candidates = [
                d for d in all_days
                if d.month == month_nr and d not in banned_dates
            ]

        if number_of_days > len(candidates):
            raise ValueError(
                f"Requested {number_of_days} dates, "
                f"but only {len(candidates)} non-banned dates "
                f"are available in month {month_nr}."
            )

        return random.Random(seed).sample(
            candidates,
            k=number_of_days
        )


if __name__ == "__main__":
    pass