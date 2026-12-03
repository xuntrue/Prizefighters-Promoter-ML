from __future__ import annotations

import sqlite3

_SELECT = """
    SELECT c.weight_class_id, wc.name AS weight_class, c.fighter_id,
           CASE WHEN f.fighter_id IS NULL THEN NULL
                ELSE f.first_name || ' ' || f.last_name END AS fighter_name
    FROM champion c
    JOIN weight_classes wc ON wc.weight_class_id = c.weight_class_id
    LEFT JOIN fighters f ON f.fighter_id = c.fighter_id
"""

# --- CREATE ---
def create_vacant_belt(conn: sqlite3.Connection, weight_class_id: int) -> None:
    conn.execute("INSERT OR IGNORE INTO champion (weight_class_id) VALUES (?)", (weight_class_id,))

# --- READ ---
def list_champions(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(_SELECT + " ORDER BY wc.max_weight_lbs IS NULL, wc.max_weight_lbs").fetchall()
    return [dict(r) for r in rows]

def get_champion(conn: sqlite3.Connection, weight_class_id: int) -> dict | None:
    row = conn.execute(_SELECT + " WHERE c.weight_class_id = ?", (weight_class_id,)).fetchone()
    return dict(row) if row else None

def get_belts_held(conn: sqlite3.Connection, fighter_id: int) -> list[dict]:
    rows = conn.execute(_SELECT + " WHERE c.fighter_id = ?", (fighter_id,)).fetchall()
    return [dict(r) for r in rows]

# --- UDPATE ---
def set_champion(conn: sqlite3.Connection, weight_class_id: int, fighter_id: int | None) -> None:
    """ Crown a fighter, or pass None to make the belt vacant """
    if fighter_id is not None and conn.execute(
        "SELECT 1 FROM fighters WHERE fighter_id = ?", (fighter_id,)
    ).fetchone() is None:
        raise ValueError(f"Fighter #{fighter_id} does not exist.")
    cursor = conn.execute(
        "UPDATE champion SET fighter_id = ? WHERE weight_class_id = ?", (fighter_id, weight_class_id)
    )
    if cursor.rowcount == 0:
        raise ValueError("That weight class has no championship record.")

def vacate_belt(conn: sqlite3.Connection, weight_class_id: int, fighter_id: int) -> None:
    """ Make one belt vacant, but only if this fighter really holds it right now """
    cursor = conn.execute(
        "UPDATE champion SET fighter_id = NULL WHERE weight_class_id = ? AND fighter_id = ?",
        (weight_class_id, fighter_id),
    )
    if cursor.rowcount == 0:
        raise ValueError("That fighter doesn't currently hold this belt.")

def vacate_belts_held_by(conn: sqlite3.Connection, fighter_id: int) -> int:
    """ Make every belt this fighter holds vacant; returns how many there were """
    return conn.execute(
        "UPDATE champion SET fighter_id = NULL WHERE fighter_id = ?", (fighter_id,)
    ).rowcount

# --- DELETE ---
def delete_belt(conn: sqlite3.Connection, weight_class_id: int) -> None:
    """ Remove a division's belt (used when the weight class is deleted); the champion loses it """
    conn.execute("DELETE FROM champion WHERE weight_class_id = ?", (weight_class_id,))
