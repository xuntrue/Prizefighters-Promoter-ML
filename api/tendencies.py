"""Fighting tendencies: how a fighter tends to fight, as nine 0-100 sliders.

Each tendency sits between two labels "A" and "B": 0 = pure A, 100 = pure B, 50 = no preference.
"Counter vs Aggressive" and "Cautious vs Reckless" are stored twice, once for the first half of a
bout and once for the second, because the game lets a fighter change approach after half time.

Like career statistics, tendencies are an APPEND-ONLY history: every save adds a full snapshot
stamped with the in-game and real dates; nothing is edited in place.

Pre-fight form rules (the Tendencies indicator):
* the form starts from the fighter's newest snapshot if it is from the last in-game year,
  otherwise every value starts at 50;
* red:   no snapshot from the last in-game year and the values are untouched (all 50), or a value is
         not a whole number from 0 to 100;
* amber: a snapshot from the last in-game year is loaded and unchanged (nothing to save);
* green: the values differ from what was loaded and are valid (a new snapshot will be saved).
"Changed" compares values, so moving a slider away and back to where it was is amber/red again.
"""

from __future__ import annotations
from dataclasses import astuple, dataclass, fields
from datetime import date

import sqlite3

from . import game_calendar

TENDENCY_MIN, TENDENCY_MAX, TENDENCY_DEFAULT = 0, 100, 50


@dataclass(frozen=True)
class Tendencies:
    """One snapshot of a fighter's tendencies. Every value is a whole number from 0 (A) to 100 (B)."""

    body_head: int = TENDENCY_DEFAULT
    single_combinations: int = TENDENCY_DEFAULT
    speed_power: int = TENDENCY_DEFAULT
    inside_outside: int = TENDENCY_DEFAULT
    block_dodge: int = TENDENCY_DEFAULT
    counter_aggressive_first_half: int = TENDENCY_DEFAULT
    cautious_reckless_first_half: int = TENDENCY_DEFAULT
    counter_aggressive_second_half: int = TENDENCY_DEFAULT
    cautious_reckless_second_half: int = TENDENCY_DEFAULT


# Derived from the dataclass so the two can never disagree (also used to build the table's columns).
TENDENCY_FIELDS = tuple(f.name for f in fields(Tendencies))

# For the UI, in display order: (field, label A (= 0), label B (= 100), group).
# group is "" for the whole-bout tendencies, else "First half" / "Second half".
TENDENCY_PAIRS: tuple[tuple[str, str, str, str], ...] = (
    ("body_head", "Body", "Head", ""),
    ("single_combinations", "Single Punches", "Combinations", ""),
    ("speed_power", "Speed", "Power", ""),
    ("inside_outside", "Inside", "Outside", ""),
    ("block_dodge", "Block", "Dodge", ""),
    ("counter_aggressive_first_half", "Counter", "Aggressive", "First half"),
    ("cautious_reckless_first_half", "Cautious", "Reckless", "First half"),
    ("counter_aggressive_second_half", "Counter", "Aggressive", "Second half"),
    ("cautious_reckless_second_half", "Cautious", "Reckless", "Second half"),
)
assert tuple(p[0] for p in TENDENCY_PAIRS) == TENDENCY_FIELDS, "TENDENCY_PAIRS must follow the Tendencies fields"
_LABELS = {name: (f"{a} vs {b}" + (f" ({group.lower()})" if group else "")) for name, a, b, group in TENDENCY_PAIRS}


def tendency_errors(values: Tendencies) -> list[str]:
    errors: list[str] = []
    for name in TENDENCY_FIELDS:
        value = getattr(values, name)
        if not isinstance(value, int) or isinstance(value, bool):
            errors.append(f"{_LABELS[name]} must be a whole number.")
        elif not TENDENCY_MIN <= value <= TENDENCY_MAX:
            errors.append(f"{_LABELS[name]} must be between {TENDENCY_MIN} and {TENDENCY_MAX} (it is {value}).")
    return errors


def _row_to_tendencies(row: sqlite3.Row) -> Tendencies:
    return Tendencies(**{name: row[name] for name in TENDENCY_FIELDS})


# --- CREATE ---
def add_tendencies(conn: sqlite3.Connection, fighter_id: int, values: Tendencies, recorded_on: date) -> int:
    """Append a snapshot; returns the new tendency_id. `recorded_on` is the in-game date (real date added)."""
    errors = tendency_errors(values)
    if errors:
        raise ValueError("\n".join(errors))
    columns = ", ".join(TENDENCY_FIELDS)              # names come from our own dataclass
    placeholders = ", ".join("?" for _ in TENDENCY_FIELDS)
    try:
        cursor = conn.execute(
            f"INSERT INTO tendencies (fighter_id, {columns}, recorded_in_game_date, recorded_real_date) "
            f"VALUES (?, {placeholders}, ?, ?)",
            (fighter_id, *astuple(values), recorded_on.isoformat(), date.today().isoformat()),
        )
    except sqlite3.IntegrityError as exc:
        if "FOREIGN KEY" in str(exc):
            raise ValueError(f"Fighter #{fighter_id} does not exist.") from exc
        raise
    return cursor.lastrowid


# --- READ ---
def _newest_row(conn: sqlite3.Connection, fighter_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM tendencies WHERE fighter_id = ? ORDER BY tendency_id DESC LIMIT 1", (fighter_id,)
    ).fetchone()


def get_latest(conn: sqlite3.Connection, fighter_id: int) -> Tendencies | None:
    """The fighter's newest snapshot, or None if they have none (unlike career statistics, 50s are not a fact)."""
    row = _newest_row(conn, fighter_id)
    return _row_to_tendencies(row) if row else None


def get_history(conn: sqlite3.Connection, fighter_id: int) -> list[dict]:
    """Every snapshot of one fighter, oldest first."""
    rows = conn.execute(
        "SELECT * FROM tendencies WHERE fighter_id = ? ORDER BY tendency_id", (fighter_id,)
    ).fetchall()
    return [dict(r) for r in rows]


# --------------------------------------------------------------------------- #
# Pre-fight data: refreshing a fighter's tendencies before a bout
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class TendencyBaseline:
    """What the pre-fight Tendencies form starts from for one fighter."""

    loaded: Tendencies              # the form's starting values: the snapshot from the last in-game year, else all 50
    has_recent_record: bool         # did `loaded` come from a snapshot within the last in-game year?
    latest_recorded_on: str | None  # in-game date of the newest snapshot of any age, if any


def prefight_baseline(conn: sqlite3.Connection, fighter_id: int, today: date) -> TendencyBaseline:
    row = _newest_row(conn, fighter_id)
    if row is None:
        return TendencyBaseline(Tendencies(), False, None)
    recent = row["recorded_in_game_date"] >= game_calendar.one_year_before(today).isoformat()
    loaded = _row_to_tendencies(row) if recent else Tendencies()
    return TendencyBaseline(loaded, recent, row["recorded_in_game_date"])


def evaluate_update(baseline: TendencyBaseline, current: Tendencies) -> dict:
    """The indicator for the Tendencies section: {'state': 'red'|'amber'|'green', 'reason': ...} (rules above)."""
    errors = tendency_errors(current)
    if errors:
        return {"state": "red", "reason": " ".join(errors)}
    if current == baseline.loaded:
        if baseline.has_recent_record:
            return {"state": "amber", "reason": f"Loaded from the record of {baseline.latest_recorded_on}; unchanged, so nothing will be saved."}
        return {"state": "red", "reason": "No tendencies from the last in-game year: set the fighter's current tendencies."}
    return {"state": "green", "reason": "Changed: a new tendencies record will be saved."}


def save_prefight_updates(conn: sqlite3.Connection, updates: list[tuple[int, Tendencies]], today: date) -> list[int]:
    """Save a new snapshot for each (fighter_id, values) pair; each must evaluate to green. All or none
    (the caller's transaction rolls everything back if one fails)."""
    new_ids: list[int] = []
    for fighter_id, current in updates:
        verdict = evaluate_update(prefight_baseline(conn, fighter_id, today), current)
        if verdict["state"] != "green":
            raise ValueError(f"Fighter #{fighter_id} tendencies: {verdict['reason']}")
        new_ids.append(add_tendencies(conn, fighter_id, current, today))
    return new_ids
