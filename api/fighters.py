from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import date

from . import records, weight_classes
from .records import FighterRecord

STANCES = ("Orthodox", "Southpaw")
STYLES = ("In Fighter", "Out Boxer", "Brawler", "Boxer Puncher")
NICKNAME_PLACEMENTS = ("Prefix", "Middle", "Suffix")

MIN_WEIGHT_LBS, MAX_WEIGHT_LBS = weight_classes.WEIGHT_FLOOR_LBS, 300
MIN_REACH_IN, MAX_REACH_IN = 63, 75

_SELECT_FIGHTER = """
    SELECT f.*, wc.name AS weight_class, c.name AS country_name,
        r.record_id, r.wins, r.ko_wins, r.losses, r.draws
    FROM fighters f
    JOIN weight_classes wc ON wc.weight_class_id = f.weight_class_id
    JOIN countries c ON c.a2 = f.country
    LEFT JOIN records r ON r.fighter_id = f.fighter_id
"""

@dataclass(frozen=True)
class NewFighter:
    first_name: str
    last_name: str
    hometown: str
    country: str  # A-2 code
    birthdate: date
    weight_lbs: int
    reach_in: int
    stance: str
    style: str
    nickname: str | None = None
    nickname_placement: str | None = None
    record: FighterRecord = field(default_factory=FighterRecord)

def format_fighter_name(
    first: str, last: str, nickname: str | None = None, placement: str | None = None
) -> str:
    """ 'First Last', with 'Nickname' in single quotes placed per `placement` """
    first, last = first.strip(), last.strip()
    nick = (nickname or "").strip()
    if not nick:
        return f"{first} {last}".strip()
    quoted = f"'{nick}'"
    if placement == "Prefix":
        parts = [quoted, first, last]
    elif placement == "Middle":
        parts = [first, quoted, last]
    else:  # Suffix
        parts = [first, last, quoted]
    return " ".join(p for p in parts if p)

def age_years_months(birth: date, on: date) -> tuple[int, int]:
    """ Completed (years, months) between `birth` and `on` """
    months = (on.year - birth.year) * 12 + (on.month - birth.month)
    if on.day < birth.day:
        months -= 1
    return divmod(months, 12)

# --- CREATE ---
def sign_fighter(conn: sqlite3.Connection, fighter: NewFighter, signed_on: date) -> int:
    """ Validate and insert a new fighter; returns the new FighterID """
    first = fighter.first_name.strip()
    last = fighter.last_name.strip()
    hometown = fighter.hometown.strip()
    nickname = (fighter.nickname or "").strip() or None
    placement = fighter.nickname_placement if nickname else None
    country = fighter.country.strip().upper()

    errors: list[str] = []
    errors.extend(records.record_errors(fighter.record))

    if not first:
        errors.append("First name is required.")
    if not last:
        errors.append("Last name is required.")
    if not hometown:
        errors.append("Hometown is required.")
    if nickname and placement not in NICKNAME_PLACEMENTS:
        errors.append("Choose where the nickname goes (Prefix, Middle or Suffix).")
    if conn.execute("SELECT 1 FROM countries WHERE a2 = ?", (country,)).fetchone() is None:
        errors.append(f"Unknown country code '{country}'.")
    if fighter.birthdate >= signed_on:
        errors.append("Birthday must be before the in-game signing date.")
    if not MIN_WEIGHT_LBS <= fighter.weight_lbs <= MAX_WEIGHT_LBS:
        errors.append(f"Weight must be between {MIN_WEIGHT_LBS} and {MAX_WEIGHT_LBS} lbs.")
    if not MIN_REACH_IN <= fighter.reach_in <= MAX_REACH_IN:
        errors.append(f"Reach must be between {MIN_REACH_IN} and {MAX_REACH_IN} inches.")
    if fighter.stance not in STANCES:
        errors.append(f"Stance must be one of: {', '.join(STANCES)}.")
    if fighter.style not in STYLES:
        errors.append(f"Style must be one of: {', '.join(STYLES)}.")
    if errors:
        raise ValueError("\n".join(errors))

    weight_class = weight_classes.class_for_weight(conn, fighter.weight_lbs)
    if weight_class is None:
        raise ValueError(f"No weight class covers {fighter.weight_lbs} lbs. Define one in Settings.")

    try:
        cursor = conn.execute(
            """
            INSERT INTO fighters (
                first_name, last_name, nickname, nickname_placement, hometown, country,
                birthdate, weight_lbs, weight_class_id, reach_in, stance, style,
                signed_in_game_date, created_real_date
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                first, last, nickname, placement, hometown, country,
                fighter.birthdate.isoformat(), fighter.weight_lbs,
                weight_class["weight_class_id"], fighter.reach_in,
                fighter.stance, fighter.style,
                signed_on.isoformat(), date.today().isoformat(),
            ),
        )
    except sqlite3.IntegrityError as exc:
        if "UNIQUE" in str(exc):
            raise ValueError(
                f"{first} {last} (born {fighter.birthdate.isoformat()}) is already signed."
            ) from exc
        raise

    fighter_id = cursor.lastrowid
    records.create_record(conn, fighter_id, fighter.record)  # same transaction as the fighter

    return fighter_id

# --- READ ---
def get_fighter(conn: sqlite3.Connection, fighter_id: int) -> dict | None:
    row = conn.execute(_SELECT_FIGHTER + " WHERE f.fighter_id = ?", (fighter_id,)).fetchone()
    return dict(row) if row else None

def list_fighters(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(_SELECT_FIGHTER + " ORDER BY f.fighter_id").fetchall()
    return [dict(r) for r in rows]

# --- UPDATE ---

# --- DELETE ---
