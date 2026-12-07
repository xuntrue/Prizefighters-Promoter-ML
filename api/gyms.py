from __future__ import annotations
from dataclasses import dataclass
from datetime import date

import sqlite3

GYM_STRENGTHS = ("Jab", "Cross", "Lead Hook", "Rear Hook", "Lead Uppercut", "Rear Uppercut")
RATING_MIN, RATING_MAX = 0, 10

_SELECT = """
    SELECT g.gym_id, g.gym_name, g.country, c.name AS country_name, g.strength,
           g.training_coach, g.conditioning_coach, g.fight_promoter,
           (SELECT COUNT(*) FROM contracts k WHERE k.gym_id = g.gym_id
              AND k.terminated_in_game_date IS NULL AND k.expires_in_game_date > :today) AS active_contracts
    FROM gyms g JOIN countries c ON c.a2 = g.country
"""

@dataclass(frozen=True)
class NewGym:
    gym_name: str
    country: str            # A-2 code
    strength: str           # one of GYM_STRENGTHS
    training_coach: int     # 0-10: how good the gym is at each of these
    conditioning_coach: int
    fight_promoter: int

def _validate(conn: sqlite3.Connection, gym: NewGym, exclude_id: int | None = None) -> NewGym:
    """Check every rule; returns the gym with the name and country tidied, or raises ValueError."""
    name = gym.gym_name.strip()
    country = gym.country.strip().upper()
    errors: list[str] = []
    if not name:
        errors.append("Gym name is required.")
    elif conn.execute(
        "SELECT 1 FROM gyms WHERE lower(gym_name) = lower(?) AND gym_id IS NOT ?", (name, exclude_id)
    ).fetchone():
        errors.append(f"A gym named '{name}' already exists.")
    if conn.execute("SELECT 1 FROM countries WHERE a2 = ?", (country,)).fetchone() is None:
        errors.append(f"Unknown country code '{country}'.")
    if gym.strength not in GYM_STRENGTHS:
        errors.append(f"Strength must be one of: {', '.join(GYM_STRENGTHS)}.")
    for label, value in (("Training coach", gym.training_coach), ("Conditioning coach", gym.conditioning_coach),
                         ("Fight promoter", gym.fight_promoter)):
        if not isinstance(value, int) or isinstance(value, bool) or not RATING_MIN <= value <= RATING_MAX:
            errors.append(f"{label} must be a whole number from {RATING_MIN} to {RATING_MAX}.")
    if errors:
        raise ValueError("\n".join(errors))
    return NewGym(name, country, gym.strength, gym.training_coach, gym.conditioning_coach, gym.fight_promoter)

# --- CREATE ---
def create_gym(conn: sqlite3.Connection, gym: NewGym) -> int:
    gym = _validate(conn, gym)
    return conn.execute(
        "INSERT INTO gyms (gym_name, country, strength, training_coach, conditioning_coach, fight_promoter) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (gym.gym_name, gym.country, gym.strength, gym.training_coach, gym.conditioning_coach, gym.fight_promoter),
    ).lastrowid

# --- READ ---
def list_gyms(conn: sqlite3.Connection, today: date) -> list[dict]:
    """All gyms by name, each with the number of fighters under contract on `today`."""
    rows = conn.execute(_SELECT + " ORDER BY g.gym_name COLLATE NOCASE", {"today": today.isoformat()}).fetchall()
    return [dict(r) for r in rows]


def get_gym(conn: sqlite3.Connection, gym_id: int, today: date) -> dict | None:
    row = conn.execute(_SELECT + " WHERE g.gym_id = :gym_id", {"today": today.isoformat(), "gym_id": gym_id}).fetchone()
    return dict(row) if row else None

# --- UPDATE ---
def update_gym(conn: sqlite3.Connection, gym_id: int, gym: NewGym) -> None:
    gym = _validate(conn, gym, exclude_id=gym_id)
    cursor = conn.execute(
        "UPDATE gyms SET gym_name = ?, country = ?, strength = ?, training_coach = ?, "
        "conditioning_coach = ?, fight_promoter = ? WHERE gym_id = ?",
        (gym.gym_name, gym.country, gym.strength, gym.training_coach, gym.conditioning_coach,
         gym.fight_promoter, gym_id),
    )
    if cursor.rowcount == 0:
        raise ValueError("That gym no longer exists.")

# --- DELETE ---
def delete_gym(conn: sqlite3.Connection, gym_id: int) -> None:
    """Delete a gym that has never had a contract (contracts are kept as history)."""
    row = conn.execute(
        "SELECT g.gym_name, (SELECT COUNT(*) FROM contracts c WHERE c.gym_id = g.gym_id) AS n "
        "FROM gyms g WHERE g.gym_id = ?",
        (gym_id,),
    ).fetchone()
    if row is None:
        raise ValueError("That gym no longer exists.")
    if row["n"]:
        raise ValueError(f"'{row['gym_name']}' can't be deleted: {row['n']} contract(s) with it are on record.")
    conn.execute("DELETE FROM gyms WHERE gym_id = ?", (gym_id,))
