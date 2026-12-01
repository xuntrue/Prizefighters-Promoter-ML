from __future__ import annotations
from datetime import date

import sqlite3

from . import game_calendar

# --- CREATE ---

# --- READ ---
def get_in_game_date(conn: sqlite3.Connection) -> date:
    row = conn.execute("SELECT in_game_date FROM game_state WHERE id = 1").fetchone()
    return date.fromisoformat(row["in_game_date"])

# --- UPDATE ---
def set_in_game_date(conn: sqlite3.Connection, new_date: date) -> None:
    game_calendar.require_valid(new_date)
    conn.execute("UPDATE game_state SET in_game_date = ? WHERE id = 1", (new_date.isoformat(),))

def advance_in_game_date(conn: sqlite3.Connection) -> date:
    """ Move to the next in-game date (Mon -> Fri -> Sat -> next Monday) and return it """
    current = get_in_game_date(conn)
    if not game_calendar.is_valid_game_date(current):
        raise ValueError(
            f"The saved in-game date ({current.isoformat()}) is not a valid in-game date. "
            "Set a valid one in Settings first."
        )
    new_date = game_calendar.next_game_date(current)
    conn.execute("UPDATE game_state SET in_game_date = ? WHERE id = 1", (new_date.isoformat(),))
    return new_date

# --- DELETE ---
