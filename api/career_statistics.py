from __future__ import annotations
from dataclasses import astuple, dataclass, fields
from datetime import date

import sqlite3

@dataclass(frozen=True)
class CareerStatistics:
    """ Career totals. Every value is a whole number >= 0, and landed can't exceed thrown """
    punches_thrown: int = 0
    punches_landed: int = 0
    punches_taken: int = 0
    knockdowns: int = 0
    times_knocked_down: int = 0
    titles_won: int = 0
    titles_defended: int = 0
    total_fans: int = 0

CAREER_STAT_FIELDS = tuple(f.name for f in fields(CareerStatistics)) # Derived from the dataclass above so the two can never disagree

def stats_errors(stats: CareerStatistics) -> list[str]:
    errors: list[str] = []
    for name in CAREER_STAT_FIELDS:
        value = getattr(stats, name)
        if not isinstance(value, int) or isinstance(value, bool):
            errors.append(f"{name} must be a whole number.")
        elif value < 0:
            errors.append(f"{name} can't be negative.")
    if not errors and stats.punches_landed > stats.punches_thrown: # Only check this if the other values are valid, otherwise it will be confusing
        errors.append("punches_landed can't exceed punches_thrown.")
    return errors

# --- CREATE ---
def add_career_statistics(
    conn: sqlite3.Connection, fighter_id: int, stats: CareerStatistics, recorded_on: date
) -> int:
    """
    Append a snapshot of a fighter's career statistics; returns the new career_stat_id
    `recorded_on` is the in-game date; today's real date is stored alongside it
    """
    errors = stats_errors(stats)
    if errors:
        raise ValueError("\n".join(errors))

    columns = ", ".join(CAREER_STAT_FIELDS)            # names come from our own dataclass
    placeholders = ", ".join("?" for _ in CAREER_STAT_FIELDS)
    try:
        cursor = conn.execute(
            f"INSERT INTO career_statistics (fighter_id, {columns}, recorded_in_game_date, recorded_real_date) "
            f"VALUES (?, {placeholders}, ?, ?)",
            (fighter_id, *astuple(stats), recorded_on.isoformat(), date.today().isoformat()),
        )
    except sqlite3.IntegrityError as exc:
        if "FOREIGN KEY" in str(exc):
            raise ValueError(f"Fighter #{fighter_id} does not exist.") from exc
        raise
    return cursor.lastrowid

# --- READ ---
def get_history(conn: sqlite3.Connection, fighter_id: int) -> list[dict]:
    """ Every snapshot of one fighter, oldest first (empty for fighters with none yet) """
    rows = conn.execute(
        "SELECT * FROM career_statistics WHERE fighter_id = ? ORDER BY career_stat_id", (fighter_id,)
    ).fetchall()
    return [dict(r) for r in rows]


def get_latest(conn: sqlite3.Connection, fighter_id: int) -> CareerStatistics:
    """
    The fighter's current totals: their newest snapshot, or all zeros if they have none
    Use `dataclasses.replace(latest, punches_thrown=...)` to build the next snapshot
    """
    row = conn.execute(
        "SELECT * FROM career_statistics WHERE fighter_id = ? ORDER BY career_stat_id DESC LIMIT 1",
        (fighter_id,),
    ).fetchone()
    if row is None:
        return CareerStatistics()
    return CareerStatistics(**{name: row[name] for name in CAREER_STAT_FIELDS})

# --- UPDATE ---

# --- DELETE ---
