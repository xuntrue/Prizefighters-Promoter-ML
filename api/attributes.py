"""Attributes: how physically fit a fighter is before a bout, as eleven ratings from 0.5 to 10.0.

Five physical attributes (Strength, Speed, Stamina, Endurance, Chin) and six punches (Jab, Cross,
Lead Hook, Rear Hook, Lead Uppercut, Rear Uppercut). Every value moves in steps of 0.5.

Like tendencies and skills, attributes are an APPEND-ONLY history of full snapshots, dated in-game
and in real life. Stored as REAL: halves are exact in binary floating point, so 7.5 stays 7.5.

Pre-fight form rules (the Attributes indicator), the same as tendencies and skills:
* the form starts from the newest snapshot if it is from the last in-game year, otherwise every
  attribute starts at the minimum, 0.5;
* red:   no snapshot from the last in-game year and nothing changed, or a value is not allowed
         (outside 0.5-10.0, or not a multiple of 0.5);
* amber: a snapshot from the last in-game year is loaded and unchanged (nothing to save);
* green: the values differ from what was loaded and are allowed (a new snapshot will be saved).
Attributes may go down as well as up (no floor): fitness can drop.
"""

from __future__ import annotations
from dataclasses import astuple, dataclass, fields
from datetime import date

import math
import sqlite3

from . import game_calendar

MIN_ATTRIBUTE = 0.5
MAX_ATTRIBUTE = 10.0
ATTRIBUTE_STEP = 0.5

# Display labels, in display order (the UI puts a gap between the two groups).
PHYSICAL_ATTRIBUTE_FIELDS = ("Strength", "Speed", "Stamina", "Endurance", "Chin")
PUNCH_ATTRIBUTE_FIELDS = ("Jab", "Cross", "Lead Hook", "Rear Hook", "Lead Uppercut", "Rear Uppercut")


def attribute_field(label: str) -> str:
    """'Lead Hook' -> 'lead_hook': the dataclass field and table column for a label."""
    return label.lower().replace(" ", "_")


@dataclass(frozen=True)
class Attributes:
    """One snapshot. Every value is from 0.5 to 10.0 in steps of 0.5; the defaults are the minimum."""

    strength: float = MIN_ATTRIBUTE
    speed: float = MIN_ATTRIBUTE
    stamina: float = MIN_ATTRIBUTE
    endurance: float = MIN_ATTRIBUTE
    chin: float = MIN_ATTRIBUTE
    jab: float = MIN_ATTRIBUTE
    cross: float = MIN_ATTRIBUTE
    lead_hook: float = MIN_ATTRIBUTE
    rear_hook: float = MIN_ATTRIBUTE
    lead_uppercut: float = MIN_ATTRIBUTE
    rear_uppercut: float = MIN_ATTRIBUTE


ATTRIBUTE_FIELDS = tuple(f.name for f in fields(Attributes))
# Star rating for matchmaking: the 11 attributes summed (11 x 0.5 = 5.5 up to 110), divided by STAR_DIVISOR,
# capped at MAX_STARS. 105 points (an average of 9.5) is the full six stars.
STAR_DIVISOR = 17.5
MAX_STARS = 6


def star_rating(attributes: Attributes) -> float:
    """Stars out of MAX_STARS (fractional: 3.4 = three full stars and 40% of the fourth)."""
    return min(MAX_STARS, sum(getattr(attributes, f) for f in ATTRIBUTE_FIELDS) / STAR_DIVISOR)


_LABELS = {attribute_field(label): label for label in PHYSICAL_ATTRIBUTE_FIELDS + PUNCH_ATTRIBUTE_FIELDS}
assert tuple(_LABELS) == ATTRIBUTE_FIELDS, "the label lists must follow the Attributes fields"


def attribute_errors(values: Attributes) -> list[str]:
    errors: list[str] = []
    for name in ATTRIBUTE_FIELDS:
        value = getattr(values, name)
        label = _LABELS[name]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            errors.append(f"{label} must be a number.")
        elif not MIN_ATTRIBUTE <= value <= MAX_ATTRIBUTE:
            errors.append(f"{label} must be from {MIN_ATTRIBUTE} to {MAX_ATTRIBUTE} (it is {value}).")
        elif not (value / ATTRIBUTE_STEP).is_integer():
            errors.append(f"{label} must be in steps of {ATTRIBUTE_STEP} (it is {value}).")
    return errors


def _row_to_attributes(row: sqlite3.Row) -> Attributes:
    return Attributes(**{name: row[name] for name in ATTRIBUTE_FIELDS})


# --- CREATE ---
def add_attributes(conn: sqlite3.Connection, fighter_id: int, values: Attributes, recorded_on: date) -> int:
    """Append a snapshot; returns the new attribute_id. `recorded_on` is the in-game date (real date added)."""
    errors = attribute_errors(values)
    if errors:
        raise ValueError("\n".join(errors))
    columns = ", ".join(ATTRIBUTE_FIELDS)              # names come from our own dataclass
    placeholders = ", ".join("?" for _ in ATTRIBUTE_FIELDS)
    try:
        cursor = conn.execute(
            f"INSERT INTO attributes (fighter_id, {columns}, recorded_in_game_date, recorded_real_date) "
            f"VALUES (?, {placeholders}, ?, ?)",
            (fighter_id, *(float(v) for v in astuple(values)), recorded_on.isoformat(), date.today().isoformat()),
        )
    except sqlite3.IntegrityError as exc:
        if "FOREIGN KEY" in str(exc):
            raise ValueError(f"Fighter #{fighter_id} does not exist.") from exc
        raise
    return cursor.lastrowid


# --- READ ---
def _newest_row(conn: sqlite3.Connection, fighter_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM attributes WHERE fighter_id = ? ORDER BY attribute_id DESC LIMIT 1", (fighter_id,)
    ).fetchone()


def get_latest(conn: sqlite3.Connection, fighter_id: int) -> Attributes | None:
    """The fighter's newest snapshot, or None if none was ever recorded."""
    row = _newest_row(conn, fighter_id)
    return _row_to_attributes(row) if row else None


def get_history(conn: sqlite3.Connection, fighter_id: int) -> list[dict]:
    """Every snapshot of one fighter, oldest first."""
    rows = conn.execute(
        "SELECT * FROM attributes WHERE fighter_id = ? ORDER BY attribute_id", (fighter_id,)
    ).fetchall()
    return [dict(r) for r in rows]


# --------------------------------------------------------------------------- #
# Pre-fight data
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class AttributesBaseline:
    """What the pre-fight Attributes form starts from for one fighter."""

    loaded: Attributes              # the snapshot from the last in-game year, else every value 0.5
    has_recent_record: bool
    latest_recorded_on: str | None  # in-game date of the newest snapshot of any age, if any


def prefight_baseline(conn: sqlite3.Connection, fighter_id: int, today: date) -> AttributesBaseline:
    row = _newest_row(conn, fighter_id)
    if row is None:
        return AttributesBaseline(Attributes(), False, None)
    recent = row["recorded_in_game_date"] >= game_calendar.one_year_before(today).isoformat()
    return AttributesBaseline(_row_to_attributes(row) if recent else Attributes(), recent, row["recorded_in_game_date"])


def evaluate_update(baseline: AttributesBaseline, current: Attributes) -> dict:
    """The indicator for the Attributes section: {'state': 'red'|'amber'|'green', 'reason': ...} (rules above)."""
    errors = attribute_errors(current)
    if errors:
        return {"state": "red", "reason": " ".join(errors)}
    if current == baseline.loaded:
        if baseline.has_recent_record:
            return {"state": "amber", "reason": f"Loaded from the record of {baseline.latest_recorded_on}; unchanged, so nothing will be saved."}
        return {"state": "red", "reason": "No attributes from the last in-game year: enter the fighter's current attributes."}
    return {"state": "green", "reason": "Changed: a new attributes record will be saved."}


def save_prefight_updates(conn: sqlite3.Connection, updates: list[tuple[int, Attributes]], today: date) -> list[int]:
    """Save a new snapshot for each (fighter_id, values) pair; each must evaluate to green."""
    new_ids: list[int] = []
    for fighter_id, current in updates:
        verdict = evaluate_update(prefight_baseline(conn, fighter_id, today), current)
        if verdict["state"] != "green":
            raise ValueError(f"Fighter #{fighter_id} attributes: {verdict['reason']}")
        new_ids.append(add_attributes(conn, fighter_id, current, today))
    return new_ids
