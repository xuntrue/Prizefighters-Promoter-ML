from __future__ import annotations

import sqlite3
from datetime import date

# --- CREATE ---

# --- READ ---
def get_in_game_date(conn: sqlite3.Connection) -> date:
    row = conn.execute("SELECT in_game_date FROM game_state WHERE id = 1").fetchone()
    return date.fromisoformat(row["in_game_date"])

# --- UPDATE ---
def set_in_game_date(conn: sqlite3.Connection, new_date: date) -> None:
    conn.execute("UPDATE game_state SET in_game_date = ? WHERE id = 1", (new_date.isoformat(),))

# --- DELETE ---
