from __future__ import annotations
from dataclasses import dataclass, field
from datetime import date

import sqlite3

from . import career_statistics, champions, contracts, records, weight_classes
from .career_statistics import CareerStatistics
from .records import FighterRecord

STANCES = ("Orthodox", "Southpaw")
STYLES = ("In Fighter", "Out Boxer", "Brawler", "Boxer Puncher")
NICKNAME_PLACEMENTS = ("Prefix", "Middle", "Suffix")

MIN_WEIGHT_LBS, MAX_WEIGHT_LBS = weight_classes.WEIGHT_FLOOR_LBS, 300
MIN_REACH_IN, MAX_REACH_IN = 63, 75

_SELECT_FIGHTER = """
    SELECT f.*, wc.name AS weight_class, c.name AS country_name,
           r.record_id, r.wins, r.ko_wins, r.losses, r.draws,
           (f.retired_in_game_date IS NULL) AS is_active
    FROM fighters f
    JOIN weight_classes wc ON wc.weight_class_id = f.weight_class_id
    JOIN countries c ON c.a2 = f.country
    LEFT JOIN records r ON r.fighter_id = f.fighter_id
"""

@dataclass(frozen=True)
class NewFighter:
    """The editable data of a fighter (used both for signing and for editing)."""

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

def _validate(
    conn: sqlite3.Connection,
    fighter: NewFighter,
    *,
    born_before: date,
    born_before_message: str,
    check_record: bool,
) -> dict:
    """ Check every rule; returns the cleaned text fields or raises ValueError """
    first = fighter.first_name.strip()
    last = fighter.last_name.strip()
    hometown = fighter.hometown.strip()
    nickname = (fighter.nickname or "").strip() or None
    placement = fighter.nickname_placement if nickname else None
    country = fighter.country.strip().upper()

    errors: list[str] = []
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
    if fighter.birthdate >= born_before:
        errors.append(born_before_message)
    if not MIN_WEIGHT_LBS <= fighter.weight_lbs <= MAX_WEIGHT_LBS:
        errors.append(f"Weight must be between {MIN_WEIGHT_LBS} and {MAX_WEIGHT_LBS} lbs.")
    if not MIN_REACH_IN <= fighter.reach_in <= MAX_REACH_IN:
        errors.append(f"Reach must be between {MIN_REACH_IN} and {MAX_REACH_IN} inches.")
    if fighter.stance not in STANCES:
        errors.append(f"Stance must be one of: {', '.join(STANCES)}.")
    if fighter.style not in STYLES:
        errors.append(f"Style must be one of: {', '.join(STYLES)}.")
    if check_record:
        errors.extend(records.record_errors(fighter.record))
    if errors:
        raise ValueError("\n".join(errors))

    return {
        "first_name": first, "last_name": last, "hometown": hometown,
        "nickname": nickname, "nickname_placement": placement, "country": country,
    }

def _weight_class_id_for(conn: sqlite3.Connection, weight_lbs: int) -> int:
    weight_class = weight_classes.class_for_weight(conn, weight_lbs)
    if weight_class is None:
        raise ValueError(f"No weight class covers {weight_lbs} lbs. Define one in Settings.")
    return weight_class["weight_class_id"]

def _raise_friendly(exc: sqlite3.IntegrityError, fighter: NewFighter) -> None:
    if "UNIQUE" in str(exc):
        raise ValueError(
            f"A fighter named {fighter.first_name.strip()} {fighter.last_name.strip()} "
            f"born {fighter.birthdate.isoformat()} already exists."
        ) from exc
    raise exc

# --- CREATE ---
def sign_fighter(conn: sqlite3.Connection, fighter: NewFighter, signed_on: date) -> int:
    """
    Validate and insert a new fighter, their record and an all-zero career statistics row
    Returns the new FighterID. Everything is saved in one transaction
    """
    clean = _validate(
        conn, fighter,
        born_before=signed_on,
        born_before_message="Birthday must be before the in-game signing date.",
        check_record=True,
    )
    weight_class_id = _weight_class_id_for(conn, fighter.weight_lbs)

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
                clean["first_name"], clean["last_name"], clean["nickname"],
                clean["nickname_placement"], clean["hometown"], clean["country"],
                fighter.birthdate.isoformat(), fighter.weight_lbs, weight_class_id,
                fighter.reach_in, fighter.stance, fighter.style,
                signed_on.isoformat(), date.today().isoformat(),
            ),
        )
    except sqlite3.IntegrityError as exc:
        _raise_friendly(exc, fighter)
    fighter_id = cursor.lastrowid
    records.create_record(conn, fighter_id, fighter.record)  # same transaction as the fighter
    career_statistics.add_career_statistics(conn, fighter_id, CareerStatistics(), signed_on)  # all zeros
    return fighter_id

# --- READ ---
def get_fighter(conn: sqlite3.Connection, fighter_id: int) -> dict | None:
    row = conn.execute(_SELECT_FIGHTER + " WHERE f.fighter_id = ?", (fighter_id,)).fetchone()
    return dict(row) if row else None

def list_fighters(conn: sqlite3.Connection, active_only: bool = False) -> list[dict]:
    where = " WHERE f.retired_in_game_date IS NULL" if active_only else ""
    rows = conn.execute(_SELECT_FIGHTER + where + " ORDER BY f.fighter_id").fetchall()
    return [dict(r) for r in rows]

def search_fighters(
    conn: sqlite3.Connection,
    fighter_id: str = "",
    first_name: str = "",
    last_name: str = "",
    status: str = "all",
) -> list[dict]:
    """(fighter_id, first_name, last_name, retired_in_game_date) rows matching all non-empty filters.

    The ID filter matches the start of the ID; the name filters match anywhere in the
    name, ignoring case. Filtering is done in Python so non-ASCII names compare correctly.
    `status` is "active", "retired" or "all".
    """
    if status not in ("active", "retired", "all"):
        raise ValueError("status must be 'active', 'retired' or 'all'.")
    id_q = fighter_id.strip()
    first_q = first_name.strip().casefold()
    last_q = last_name.strip().casefold()
    rows = conn.execute(
        "SELECT fighter_id, first_name, last_name, retired_in_game_date FROM fighters ORDER BY fighter_id"
    ).fetchall()
    return [
        dict(r) for r in rows
        if str(r["fighter_id"]).startswith(id_q)
        and first_q in r["first_name"].casefold()
        and last_q in r["last_name"].casefold()
        and (status == "all" or (r["retired_in_game_date"] is None) == (status == "active"))
    ]

# --- UPDATE ---
def update_fighter(
    conn: sqlite3.Connection, fighter_id: int, fighter: NewFighter, update_record: bool = False
) -> None:
    """Overwrite a fighter's editable data.

    The signing dates never change. The weight class is only re-derived when the
    weight changes. The record is only touched when `update_record` is True.
    """
    current = conn.execute(
        "SELECT signed_in_game_date, weight_lbs, weight_class_id, retired_in_game_date "
        "FROM fighters WHERE fighter_id = ?",
        (fighter_id,),
    ).fetchone()
    if current is None:
        raise ValueError(f"Fighter #{fighter_id} does not exist.")
    if current["retired_in_game_date"]:
        raise ValueError(f"Fighter #{fighter_id} is retired, and retired fighters can't be edited.")

    signed_on = date.fromisoformat(current["signed_in_game_date"])
    clean = _validate(
        conn, fighter,
        born_before=signed_on,
        born_before_message=f"Birthday must be before the date this fighter was signed ({signed_on.isoformat()}).",
        check_record=update_record,
    )
    if fighter.weight_lbs == current["weight_lbs"]:
        weight_class_id = current["weight_class_id"]  # unchanged weight keeps the stored class
    else:
        weight_class_id = _weight_class_id_for(conn, fighter.weight_lbs)

    try:
        conn.execute(
            """
            UPDATE fighters SET
                first_name = ?, last_name = ?, nickname = ?, nickname_placement = ?,
                hometown = ?, country = ?, birthdate = ?, weight_lbs = ?,
                weight_class_id = ?, reach_in = ?, stance = ?, style = ?
            WHERE fighter_id = ?
            """,
            (
                clean["first_name"], clean["last_name"], clean["nickname"],
                clean["nickname_placement"], clean["hometown"], clean["country"],
                fighter.birthdate.isoformat(), fighter.weight_lbs, weight_class_id,
                fighter.reach_in, fighter.stance, fighter.style, fighter_id,
            ),
        )
    except sqlite3.IntegrityError as exc:
        _raise_friendly(exc, fighter)

    if update_record:
        existing = records.get_record_for_fighter(conn, fighter_id)
        if existing:
            records.update_record(conn, existing["record_id"], fighter.record)
        else:
            records.create_record(conn, fighter_id, fighter.record)

def retire_fighter(conn: sqlite3.Connection, fighter_id: int, retired_on: date) -> None:
    """Mark a fighter as retired as of the given in-game date (today's real date is stored too)."""
    row = conn.execute(
        "SELECT signed_in_game_date, retired_in_game_date FROM fighters WHERE fighter_id = ?",
        (fighter_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"Fighter #{fighter_id} does not exist.")
    if row["retired_in_game_date"]:
        raise ValueError(f"Fighter #{fighter_id} is already retired (since {row['retired_in_game_date']}).")
    signed_on = date.fromisoformat(row["signed_in_game_date"])
    belts = champions.get_belts_held(conn, fighter_id)
    allowed, message = champions.vacate_status(retired_on)
    if belts and not allowed:
        names = ", ".join(b["weight_class"] for b in belts)
        raise ValueError(f"Fighter #{fighter_id} holds the {names} championship, and retiring vacates it. {message}")
    if retired_on < signed_on:
        raise ValueError(
            f"The in-game date ({retired_on.isoformat()}) is earlier than the date this fighter was "
            f"signed ({signed_on.isoformat()}). Correct the in-game date in Settings first."
        )
    pending = conn.execute(
        "SELECT COUNT(*) FROM bouts WHERE status <> 'completed' AND (red_fighter_id = ? OR blue_fighter_id = ?)",
        (fighter_id, fighter_id),
    ).fetchone()[0]
    if pending:
        raise ValueError(
            f"Fighter #{fighter_id} has {pending} upcoming bout(s). Cancel them before retiring this fighter."
        )
    conn.execute(
        "UPDATE fighters SET retired_in_game_date = ?, retired_real_date = ? WHERE fighter_id = ?",
        (retired_on.isoformat(), date.today().isoformat(), fighter_id),
    )
    champions.vacate_belts_held_by(conn, fighter_id, retired_on, "RETIRED")  # vacant, logged in belt_history
    contracts.end_contracts_on_retirement(conn, fighter_id, retired_on)  # and their gym contract ends

def reinstate_fighter(conn: sqlite3.Connection, fighter_id: int) -> None:
    """Undo a retirement (for corrections or comebacks); the fighter becomes active again."""
    cursor = conn.execute(
        "UPDATE fighters SET retired_in_game_date = NULL, retired_real_date = NULL "
        "WHERE fighter_id = ? AND retired_in_game_date IS NOT NULL",
        (fighter_id,),
    )
    if cursor.rowcount == 0:
        raise ValueError(f"Fighter #{fighter_id} does not exist or is not retired.")

# --- DELETE ---
