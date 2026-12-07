from __future__ import annotations
from datetime import date
from pathlib import Path

import logging
import tempfile

from api.PrizeFighterAPI import CareerStatistics, NewBout, NewFighter, PrizefighterAPI

logging.getLogger("api").setLevel(logging.ERROR)   # the tracker warns about missing flag images; not relevant here

# country code -> name. GH and NG exist as countries (so fighters can be from there) ...
STANDARD_COUNTRIES = {
    "US": "United States", "GB": "United Kingdom", "PH": "Philippines", "MX": "Mexico",
    "JP": "Japan", "GH": "Ghana", "NG": "Nigeria",
}

# (arena_id, name, country, city, capacity)  ... but have no arenas listed.
STANDARD_ARENAS = [
    (1, "US Garden", "US", "New York", 20000),
    (2, "Vegas Big", "US", "Las Vegas", 17000),
    (3, "US Small", "US", "Reno", 5000),
    (4, "London Big", "GB", "London", 18000),
    (5, "Manchester", "GB", "Manchester", 21000),
    (6, "Leeds", "GB", "Leeds", 3000),
    (7, "Araneta", "PH", "Quezon City", 14000),
    (8, "Manila Small", "PH", "Manila", 4000),
    (9, "Mexico City", "MX", "Mexico City", 22000),
    (10, "Tijuana", "MX", "Tijuana", 9000),
    (11, "Tokyo Dome", "JP", "Tokyo", 55000),
    (12, "Osaka", "JP", "Osaka", 12000),
]


class World:
    """One isolated tracker with its own arenas. Create one per test, call close() when done."""

    def __init__(self, arenas=STANDARD_ARENAS, countries=STANDARD_COUNTRIES):
        self._tmp = tempfile.TemporaryDirectory(prefix="arena_selector_test_")
        root = Path(self._tmp.name)
        (root / "country_flags").mkdir()
        (root / "countries.csv").write_text(
            "A-2,CountryName\n" + "".join(f"{code},{name}\n" for code, name in countries.items())
        )
        (root / "arenas.csv").write_text(
            "arena_id,arena_name,country,city,capacity,founded\n"
            + "".join(f"{i},{name},{country},{city},{capacity},2000\n" for i, name, country, city, capacity in arenas)
        )
        self.api = PrizefighterAPI(root)
        self.api.set_in_game_date(date(2026, 12, 7))   # a Monday: bouts can be scheduled
        self.welterweight = next(w["weight_class_id"] for w in self.api.get_weight_classes() if w["name"] == "Welterweight")
        self.saturday = self.api.get_upcoming_bout_days(1)[0]
        self._count = 0
        self.arenas = {a[0]: a for a in arenas}

    def close(self) -> None:
        self._tmp.cleanup()

    # ---- building blocks -------------------------------------------------
    def fighter(self, country: str, fans: int | None = None, snapshots: list[int] | None = None) -> int:
        """Sign a fighter from `country`. `fans` adds one career-statistics row; `snapshots` adds several (oldest first)."""
        self._count += 1
        n = self._count
        fighter_id = self.api.sign_fighter(NewFighter(
            "Test", f"Fighter{n:02d}", "Somewhere", country, date(1985 + n % 15, 1 + n % 12, 1 + n % 27),
            147, 66, "Orthodox", "Brawler",
        ))
        for total in ([fans] if fans is not None else []) + (snapshots or []):
            self.api.add_career_statistics(fighter_id, CareerStatistics(total_fans=total))
        return fighter_id

    def bout(self, red_country: str, blue_country: str, red_fans: int | None = None, blue_fans: int | None = None) -> int:
        """Schedule a bout between two new fighters (red from red_country, blue from blue_country)."""
        red, blue = self.fighter(red_country, red_fans), self.fighter(blue_country, blue_fans)
        return self.api.schedule_bout(NewBout(self.welterweight, red, blue, self.saturday, 10))

    def options(self, main: int, comain: int | None = None, keep_arena_id: int | None = None) -> dict:
        return self.api.get_venue_options(main, comain, keep_arena_id)


# ---- reading results -------------------------------------------------------
def ids(result: dict) -> list[int]:
    return [a["arena_id"] for a in result["options"]]


def why(result: dict, arena_id: int) -> list[str]:
    return next(a["why"] for a in result["options"] if a["arena_id"] == arena_id)


def describe(result: dict) -> str:
    """The result as a small table, for reading during a manual run."""
    who = "; ".join(f"{f['fighter_name']} {f['fans']:,}" for f in result["fans"])
    lines = [f"  fans {result['total_fans']:,} ({who}) | mode: {result['mode']} | red from {result['red_country']}, blue from {result['blue_country']}"]
    if not result["options"]:
        lines.append("  (no venues offered)")
    for i, a in enumerate(result["options"], start=1):
        lines.append(f"  {i}. #{a['arena_id']:<3} {a['arena_name']:<14} {a['country']}  {a['capacity']:>7,}   {', '.join(a['why'])}")
    return "\n".join(lines)