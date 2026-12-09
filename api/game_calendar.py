from __future__ import annotations
from datetime import date, timedelta

import calendar

MONDAY, FRIDAY, SATURDAY = 0, 4, 5                  # date.weekday() values
GAME_WEEKDAYS = {"Monday": MONDAY, "Friday": FRIDAY, "Saturday": SATURDAY}
WEEKS_PER_MONTH = 4
_GAME_DAY_IN_WEEK = {MONDAY: 1, FRIDAY: 6, SATURDAY: 7}

def _week_monday(d: date) -> date:
    return d - timedelta(days=d.weekday())

def _monday_number(monday: date) -> int:
    """Which Monday of its real month this is (1st, 2nd, ... 5th)."""
    return (monday.day - 1) // 7 + 1

def is_valid_game_date(d: date) -> bool:
    return d.weekday() in _GAME_DAY_IN_WEEK and _monday_number(_week_monday(d)) <= WEEKS_PER_MONTH

def require_valid(d: date) -> None:
    """Raise ValueError (with the nearest valid date) unless `d` is a real in-game date."""
    if is_valid_game_date(d):
        return
    if d.weekday() not in _GAME_DAY_IN_WEEK:
        why = f"{d:%A} is not a game day (only Monday, Friday and Saturday exist)."
    else:
        why = "that week belongs to a 5th Monday, which the game skips."
        why = why[0].upper() + why[1:]
    raise ValueError(f"{d.isoformat()} is not a valid in-game date. {why} Next valid date: {snap_forward(d).isoformat()}.")

def game_date_parts(d: date) -> tuple[int, int, int, int]:
    """(year, month, week 1-4, weekday) of the game month a valid date belongs to.

    The month is the real month of the week's Monday, so a Saturday that rolled into the
    next real month still reports the earlier month.
    """
    require_valid(d)
    monday = _week_monday(d)
    return monday.year, monday.month, _monday_number(monday), d.weekday()

def game_date_from_parts(year: int, month: int, week: int, weekday: int) -> date:
    """The real date for week 1-4 of a game month; weekday is MONDAY, FRIDAY or SATURDAY."""
    if not 1 <= week <= WEEKS_PER_MONTH:
        raise ValueError(f"Week must be 1-{WEEKS_PER_MONTH}.")
    if weekday not in _GAME_DAY_IN_WEEK:
        raise ValueError("Weekday must be Monday, Friday or Saturday.")
    first = date(year, month, 1)
    first_monday = first + timedelta(days=(7 - first.weekday()) % 7)
    return first_monday + timedelta(weeks=week - 1, days=weekday)  # Mon/Fri/Sat = +0/+4/+5 days

def game_day_number(d: date) -> int:
    """The game's own day of the month, 1-28 (Mondays 1/8/15/22, Fridays 6/13/20/27, ...)."""
    _, _, week, weekday = game_date_parts(d)
    return 7 * (week - 1) + _GAME_DAY_IN_WEEK[weekday]

# --- CREATE ---

# --- READ ---
def describe_game_date(d: date) -> str:
    """e.g. 'Saturday, week 4 of December 2026 (game day 28)'."""
    year, month, week, _ = game_date_parts(d)
    return f"{d:%A}, week {week} of {calendar.month_name[month]} {year} (game day {game_day_number(d)})"

def game_dates_in_month(year: int, month: int) -> list[date]:
    """The 12 real dates of a game month, in order."""
    return [
        game_date_from_parts(year, month, week, weekday)
        for week in range(1, WEEKS_PER_MONTH + 1)
        for weekday in (MONDAY, FRIDAY, SATURDAY)
    ]

def next_game_date(d: date) -> date:
    """The next date in the game after `d`: Mon -> Fri -> Sat -> next week's Monday."""
    require_valid(d)
    if d.weekday() == MONDAY:
        return d + timedelta(days=4)
    if d.weekday() == FRIDAY:
        return d + timedelta(days=1)
    monday = _week_monday(d) + timedelta(weeks=1)
    while _monday_number(monday) > WEEKS_PER_MONTH:   # skip a 5th Monday's week
        monday += timedelta(weeks=1)
    return monday

# --- UPDATE ---
def snap_forward(d: date) -> date:
    """`d` itself if valid, otherwise the first valid in-game date after it."""
    for offset in range(0, 15):
        candidate = d + timedelta(days=offset)
        if is_valid_game_date(candidate):
            return candidate
    raise RuntimeError("No valid in-game date within two weeks; this should be impossible.")

def upcoming_bout_days(after: date, count: int) -> list[date]:
    """The next `count` bout days (Saturdays) strictly after the valid in-game date `after`."""
    require_valid(after)
    days: list[date] = []
    d = after
    while len(days) < count:
        d = next_game_date(d)
        if d.weekday() == SATURDAY:
            days.append(d)
    return days

def one_year_before(d: date) -> date:
    """The same game date a year earlier (same game month, week and day), for 'within the last in-game year'."""
    if is_valid_game_date(d):
        year, month, week, weekday = game_date_parts(d)
        return game_date_from_parts(year - 1, month, week, weekday)
    try:                                   # a date that isn't a game date: plain calendar arithmetic
        return d.replace(year=d.year - 1)
    except ValueError:                     # 29 February
        return d.replace(year=d.year - 1, day=28)


def can_request_bout(d: date) -> bool:
    """Bout scheduling requests can only be made on a Monday or Friday."""
    return is_valid_game_date(d) and d.weekday() in (MONDAY, FRIDAY)


def is_bout_day(d: date) -> bool:
    """Bouts can only take place on a Saturday (of a non-skipped week)."""
    return is_valid_game_date(d) and d.weekday() == SATURDAY

# --- DELETE ---
