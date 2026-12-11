from __future__ import annotations
from dataclasses import astuple, dataclass, fields
from datetime import date

import sqlite3

from . import game_calendar

@dataclass(frozen=True)
class CareerStatistics:
    """Career totals. Every value is a whole number >= 0, and landed can't exceed thrown."""

    punches_thrown: int = 0
    punches_landed: int = 0
    punches_taken: int = 0
    knockdowns: int = 0
    times_knocked_down: int = 0
    titles_won: int = 0
    titles_defended: int = 0
    total_fans: int = 0


# Derived from the dataclass above so the two can never disagree.
CAREER_STAT_FIELDS = tuple(f.name for f in fields(CareerStatistics))


def stats_errors(stats: CareerStatistics) -> list[str]:
    errors: list[str] = []
    for name in CAREER_STAT_FIELDS:
        value = getattr(stats, name)
        if not isinstance(value, int) or isinstance(value, bool):
            errors.append(f"{name} must be a whole number.")
        elif value < 0:
            errors.append(f"{name} can't be negative.")
    if not errors and stats.punches_landed > stats.punches_thrown:
        errors.append("punches_landed can't exceed punches_thrown.")
    return errors


def add_career_statistics(
    conn: sqlite3.Connection, fighter_id: int, stats: CareerStatistics, recorded_on: date
) -> int:
    """Append a snapshot of a fighter's career statistics; returns the new career_stat_id.

    `recorded_on` is the in-game date; today's real date is stored alongside it.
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


def get_history(conn: sqlite3.Connection, fighter_id: int) -> list[dict]:
    """Every snapshot of one fighter, oldest first (empty for fighters with none yet)."""
    rows = conn.execute(
        "SELECT * FROM career_statistics WHERE fighter_id = ? ORDER BY career_stat_id", (fighter_id,)
    ).fetchall()
    return [dict(r) for r in rows]


def get_latest(conn: sqlite3.Connection, fighter_id: int) -> CareerStatistics:
    """The fighter's current totals: their newest snapshot, or all zeros if they have none.

    Use `dataclasses.replace(latest, punches_thrown=...)` to build the next snapshot.
    """
    row = conn.execute(
        "SELECT * FROM career_statistics WHERE fighter_id = ? ORDER BY career_stat_id DESC LIMIT 1",
        (fighter_id,),
    ).fetchone()
    if row is None:
        return CareerStatistics()
    return CareerStatistics(**{name: row[name] for name in CAREER_STAT_FIELDS})


# --------------------------------------------------------------------------- #
# Pre-fight data: refreshing a fighter's career statistics before a bout
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class PrefightBaseline:
    """What the pre-fight form starts from for one fighter."""

    loaded: CareerStatistics        # the form's starting values: the record from the last in-game year, else zeros
    latest: CareerStatistics        # the newest record of ANY age (zeros if none): totals can't fall below it
    has_recent_record: bool         # is there a record from within the last in-game year?
    latest_recorded_on: str | None  # in-game date of the newest record, if any
    is_debut: bool = False          # no professional fights yet (0-0-0): all zeros are the real numbers


def _is_debut(conn: sqlite3.Connection, fighter_id: int) -> bool:
    row = conn.execute("SELECT wins, losses, draws FROM records WHERE fighter_id = ?", (fighter_id,)).fetchone()
    return row is not None and row["wins"] == row["losses"] == row["draws"] == 0


def _row_to_stats(row: sqlite3.Row) -> CareerStatistics:
    return CareerStatistics(**{name: row[name] for name in CAREER_STAT_FIELDS})


def prefight_baseline(conn: sqlite3.Connection, fighter_id: int, today: date) -> PrefightBaseline:
    """The fighter's newest record if it is from the last in-game year; otherwise all zeros."""
    row = conn.execute(
        "SELECT * FROM career_statistics WHERE fighter_id = ? ORDER BY career_stat_id DESC LIMIT 1", (fighter_id,)
    ).fetchone()
    debut = _is_debut(conn, fighter_id)
    if row is None:
        return PrefightBaseline(CareerStatistics(), CareerStatistics(), False, None, debut)
    latest = _row_to_stats(row)
    recent = row["recorded_in_game_date"] >= game_calendar.one_year_before(today).isoformat()
    return PrefightBaseline(latest if recent else CareerStatistics(), latest, recent, row["recorded_in_game_date"], debut)

def evaluate_update(baseline: PrefightBaseline, current: CareerStatistics) -> dict:
    """The indicator for the Career statistics section: {'state': 'red'|'amber'|'green', 'reason': ...}.

    * red:   no record from the last in-game year and nothing entered yet (unless the fighter is a debut,
             0-0-0, whose numbers really are all zero: then green), or the numbers are not allowed
             (anything except total_fans below the fighter's newest record, a negative number, or
             punches_landed above punches_thrown)
    * amber: the record from the last in-game year is loaded and unchanged (nothing new to save)
    * green: the numbers were changed and are all allowed: a new record will be saved
    """
    for name in CAREER_STAT_FIELDS:
        if name != "total_fans" and getattr(current, name) < getattr(baseline.latest, name):
            since = f" (record of {baseline.latest_recorded_on})" if baseline.latest_recorded_on else ""
            return {"state": "red", "reason": (
                f"{name.replace('_', ' ')} can't go below {getattr(baseline.latest, name)}{since}; "
                f"it is now {getattr(current, name)}."
            )}
    errors = stats_errors(current)
    if errors:
        return {"state": "red", "reason": " ".join(errors)}
    if current == baseline.loaded:
        if baseline.has_recent_record:
            return {"state": "amber", "reason": f"Loaded from the record of {baseline.latest_recorded_on}; unchanged, so nothing will be saved."}
        if baseline.is_debut:
            return {"state": "green", "reason": "Debut fighter: all-zero career statistics will be saved."}
        return {"state": "red", "reason": "No career statistics from the last in-game year: enter the fighter's current numbers."}
    return {"state": "green", "reason": "Changed: a new career statistics record will be saved."}

def save_prefight_updates(conn: sqlite3.Connection, updates: list[tuple[int, CareerStatistics]], today: date) -> list[int]:
    """Save a new record for each (fighter_id, numbers) pair; all of them or none.

    Every update is re-checked with evaluate_update and must be 'green'.
    """
    new_ids: list[int] = []
    for fighter_id, current in updates:
        verdict = evaluate_update(prefight_baseline(conn, fighter_id, today), current)
        if verdict["state"] != "green":
            raise ValueError(f"Fighter #{fighter_id}: {verdict['reason']}")
        new_ids.append(add_career_statistics(conn, fighter_id, current, today))
    return new_ids

# --- UPDATE ---

# --- DELETE ---
