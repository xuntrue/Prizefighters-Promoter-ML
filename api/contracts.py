from __future__ import annotations
from datetime import date

import sqlite3

from . import game_calendar

_SELECT = """
    SELECT k.contract_id, k.fighter_id, k.gym_id, g.gym_name, g.country AS gym_country,
           f.first_name || ' ' || f.last_name AS fighter_name,
           k.signed_in_game_date, k.signed_real_date, k.expires_in_game_date,
           k.terminated_in_game_date, k.terminated_real_date,
           CASE WHEN k.terminated_in_game_date IS NOT NULL THEN 'terminated'
                WHEN k.expires_in_game_date <= :today THEN 'expired'
                ELSE 'active' END AS status
    FROM contracts k
    JOIN gyms g ON g.gym_id = k.gym_id
    JOIN fighters f ON f.fighter_id = k.fighter_id
"""

# --- CREATE ---
def sign_contract(conn: sqlite3.Connection, fighter_id: int, gym_id: int, expires_on: date, today: date) -> int:
    """Sign a fighter with a gym as of the current in-game date; returns the contract_id."""
    errors: list[str] = []
    fighter = conn.execute(
        "SELECT first_name, last_name, retired_in_game_date FROM fighters WHERE fighter_id = ?", (fighter_id,)
    ).fetchone()
    if fighter is None:
        errors.append(f"Fighter #{fighter_id} does not exist.")
    elif fighter["retired_in_game_date"]:
        errors.append(f"{fighter['first_name']} {fighter['last_name']} (#{fighter_id}) is retired.")
    if conn.execute("SELECT 1 FROM gyms WHERE gym_id = ?", (gym_id,)).fetchone() is None:
        errors.append("That gym no longer exists.")
    if not game_calendar.is_valid_game_date(expires_on):
        errors.append("The expiration date must be a valid in-game date (a Monday, Friday or Saturday).")
    elif expires_on <= today:
        errors.append("The expiration date must be after the current in-game date.")
    if not errors:
        clash = conn.execute(
            "SELECT k.contract_id, g.gym_name, COALESCE(k.terminated_in_game_date, k.expires_in_game_date) AS ends "
            "FROM contracts k JOIN gyms g ON g.gym_id = k.gym_id "
            "WHERE k.fighter_id = ? AND k.signed_in_game_date < ? AND COALESCE(k.terminated_in_game_date, k.expires_in_game_date) > ?",
            (fighter_id, expires_on.isoformat(), today.isoformat()),
        ).fetchone()
        if clash:
            errors.append(
                f"{fighter['first_name']} {fighter['last_name']} is already under contract with {clash['gym_name']} "
                f"(contract #{clash['contract_id']}, until {clash['ends']}). Terminate it first."
            )
    if errors:
        raise ValueError("\n".join(errors))
    return conn.execute(
        "INSERT INTO contracts (fighter_id, gym_id, signed_in_game_date, signed_real_date, expires_in_game_date) "
        "VALUES (?, ?, ?, ?, ?)",
        (fighter_id, gym_id, today.isoformat(), date.today().isoformat(), expires_on.isoformat()),
    ).lastrowid

# --- READ ---
def list_contracts(
    conn: sqlite3.Connection, today: date, gym_id: int | None = None, fighter_id: int | None = None,
    include_past: bool = True,
) -> list[dict]:
    """Contracts, newest first, each with its status as of `today` (active, expired or terminated)."""
    rows = conn.execute(
        _SELECT + " WHERE (:gym_id IS NULL OR k.gym_id = :gym_id) AND (:fighter_id IS NULL OR k.fighter_id = :fighter_id) "
        "ORDER BY k.contract_id DESC",
        {"today": today.isoformat(), "gym_id": gym_id, "fighter_id": fighter_id},
    ).fetchall()
    contracts = [dict(r) for r in rows]
    return contracts if include_past else [c for c in contracts if c["status"] == "active"]

def get_active_contract(conn: sqlite3.Connection, fighter_id: int, today: date) -> dict | None:
    active = list_contracts(conn, today, fighter_id=fighter_id, include_past=False)
    return active[0] if active else None

def contractable_fighters(conn: sqlite3.Connection, today: date) -> list[dict]:
    """Active fighters who are not under contract with any gym on `today`."""
    rows = conn.execute(
        """
        SELECT f.fighter_id, f.first_name, f.last_name, f.nickname, f.nickname_placement, wc.name AS weight_class
        FROM fighters f JOIN weight_classes wc ON wc.weight_class_id = f.weight_class_id
        WHERE f.retired_in_game_date IS NULL AND NOT EXISTS (
            SELECT 1 FROM contracts k WHERE k.fighter_id = f.fighter_id
              AND k.terminated_in_game_date IS NULL AND k.expires_in_game_date > ?)
        ORDER BY f.last_name COLLATE NOCASE, f.first_name COLLATE NOCASE
        """,
        (today.isoformat(),),
    ).fetchall()
    return [dict(r) for r in rows]

# --- UPDATE ---
def terminate_contract(conn: sqlite3.Connection, contract_id: int, today: date) -> None:
    """The fighter ends an active contract early, as of the current in-game date."""
    row = conn.execute(_SELECT + " WHERE k.contract_id = :contract_id", {"today": today.isoformat(), "contract_id": contract_id}).fetchone()
    if row is None:
        raise ValueError(f"Contract #{contract_id} does not exist.")
    if row["status"] != "active":
        raise ValueError(f"Contract #{contract_id} is already {row['status']}, so it can't be terminated.")
    if today.isoformat() < row["signed_in_game_date"]:
        raise ValueError(f"Contract #{contract_id} can't be terminated before it was signed ({row['signed_in_game_date']}).")
    conn.execute(
        "UPDATE contracts SET terminated_in_game_date = ?, terminated_real_date = ? WHERE contract_id = ?",
        (today.isoformat(), date.today().isoformat(), contract_id),
    )

def end_contracts_on_retirement(conn: sqlite3.Connection, fighter_id: int, retired_on: date) -> int:
    """A retiring fighter's active contract ends with their retirement; returns how many ended."""
    return conn.execute(
        "UPDATE contracts SET terminated_in_game_date = ?, terminated_real_date = ? "
        "WHERE fighter_id = ? AND terminated_in_game_date IS NULL AND expires_in_game_date > ? "
        "AND signed_in_game_date <= ?",
        (retired_on.isoformat(), date.today().isoformat(), fighter_id, retired_on.isoformat(), retired_on.isoformat()),
    ).rowcount

# --- DELETE ---
