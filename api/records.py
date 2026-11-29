from __future__ import annotations
from dataclasses import dataclass

import sqlite3

@dataclass(frozen=True)
class FighterRecord:
    wins: int = 0
    ko_wins: int = 0   # knockout wins; a subset of `wins`
    losses: int = 0
    draws: int = 0

def record_errors(record: FighterRecord) -> list[str]:
    """ Every rule a record must satisfy; empty list means valid """
    errors: list[str] = []
    fields = {"Wins": record.wins, "KO wins": record.ko_wins, "Losses": record.losses, "Draws": record.draws}
    for label, value in fields.items():
        if not isinstance(value, int) or isinstance(value, bool):
            errors.append(f"{label} must be a whole number.")
        elif value < 0:
            errors.append(f"{label} can't be negative.")
    if not errors and record.ko_wins > record.wins:
        errors.append("KO wins can't exceed wins.")
    return errors

def _check(record: FighterRecord) -> None:
    errors = record_errors(record)
    if errors:
        raise ValueError("\n".join(errors))

# --- CREATE ---
def create_record(conn: sqlite3.Connection, fighter_id: int, record: FighterRecord | None = None) -> int:
    """Create the record row for a fighter; returns the new record_id."""
    record = record or FighterRecord()
    _check(record)
    try:
        cursor = conn.execute(
            "INSERT INTO records (fighter_id, wins, ko_wins, losses, draws) VALUES (?, ?, ?, ?, ?)",
            (fighter_id, record.wins, record.ko_wins, record.losses, record.draws),
        )
    except sqlite3.IntegrityError as exc:
        if "UNIQUE" in str(exc):
            raise ValueError(f"Fighter #{fighter_id} already has a record.") from exc
        if "FOREIGN KEY" in str(exc):
            raise ValueError(f"Fighter #{fighter_id} does not exist.") from exc
        raise
    return cursor.lastrowid

# --- READ ---
def get_record(conn: sqlite3.Connection, record_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM records WHERE record_id = ?", (record_id,)).fetchone()
    return dict(row) if row else None

def get_record_for_fighter(conn: sqlite3.Connection, fighter_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM records WHERE fighter_id = ?", (fighter_id,)).fetchone()
    return dict(row) if row else None

def list_records(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM records ORDER BY record_id").fetchall()]

# --- UPDATE ---
def update_record(conn: sqlite3.Connection, record_id: int, record: FighterRecord) -> None:
    """ Replace all four numbers of an existing record """
    _check(record)
    cursor = conn.execute(
        "UPDATE records SET wins = ?, ko_wins = ?, losses = ?, draws = ? WHERE record_id = ?",
        (record.wins, record.ko_wins, record.losses, record.draws, record_id),
    )
    if cursor.rowcount == 0:
        raise ValueError(f"Record #{record_id} does not exist.")

# --- DELETE ---
def delete_record(conn: sqlite3.Connection, record_id: int) -> None:
    cursor = conn.execute("DELETE FROM records WHERE record_id = ?", (record_id,))
    if cursor.rowcount == 0:
        raise ValueError(f"Record #{record_id} does not exist.")