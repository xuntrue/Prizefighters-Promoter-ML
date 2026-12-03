from __future__ import annotations
from datetime import date

import sqlite3

from . import champions
from .rankings import month_label, recording_period

MAX_P4P = 15

def _with_label(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["month_label"] = month_label(d["game_year"], d["game_month"])
    return d

def p4p_overview(conn: sqlite3.Connection, today: date) -> dict:
    """ Can the P4P ranking be recorded today (Monday or Friday), and is this month done yet? """
    period = recording_period(today)
    recorded = False
    if period["year"] is not None:
        recorded = conn.execute(
            "SELECT 1 FROM p4p_rankings WHERE game_year = ? AND game_month = ?",
            (period["year"], period["month"]),
        ).fetchone() is not None
    return {**period, "recorded": recorded}

# --- CREATE ---
def record_p4p(conn: sqlite3.Connection, fighter_ids: list[int], today: date) -> int:
    """Save the P4P ranking (best first) for the current game month; returns p4p_ranking_id.

    Each fighter's division, record and belts are read now and stored with the snapshot.
    """
    overview = p4p_overview(conn, today)
    if not overview["open"]:
        raise ValueError(overview["message"])
    if overview["recorded"]:
        raise ValueError(f"The pound-for-pound ranking for {overview['month_label']} has already been recorded.")

    errors: list[str] = []
    if not fighter_ids:
        errors.append("Add at least one fighter to the ranking.")
    if len(fighter_ids) > MAX_P4P:
        errors.append(f"Only the top {MAX_P4P} are tracked ({len(fighter_ids)} given).")
    if len(set(fighter_ids)) != len(fighter_ids):
        errors.append("A fighter can only appear once in a ranking.")
    divisions: dict[int, sqlite3.Row] = {}
    for fighter_id in dict.fromkeys(fighter_ids):
        row = conn.execute(
            """
            SELECT f.first_name, f.last_name, f.retired_in_game_date, f.weight_class_id,
                   wc.name AS weight_class_name
            FROM fighters f JOIN weight_classes wc ON wc.weight_class_id = f.weight_class_id
            WHERE f.fighter_id = ?
            """,
            (fighter_id,),
        ).fetchone()
        if row is None:
            errors.append(f"Fighter #{fighter_id} does not exist.")
        elif row["retired_in_game_date"]:
            errors.append(f"{row['first_name']} {row['last_name']} (#{fighter_id}) is retired.")
        else:
            divisions[fighter_id] = row
    if errors:
        raise ValueError("\n".join(errors))

    cursor = conn.execute(
        "INSERT INTO p4p_rankings (game_year, game_month, recorded_in_game_date, recorded_real_date) "
        "VALUES (?, ?, ?, ?)",
        (overview["year"], overview["month"], today.isoformat(), date.today().isoformat()),
    )
    ranking_id = cursor.lastrowid
    for rank, fighter_id in enumerate(fighter_ids, start=1):
        record = conn.execute(
            "SELECT wins, ko_wins, losses, draws FROM records WHERE fighter_id = ?", (fighter_id,)
        ).fetchone()
        wins, ko_wins, losses, draws = tuple(record) if record else (0, 0, 0, 0)
        division = divisions[fighter_id]
        conn.execute(
            """
            INSERT INTO p4p_ranking_entries (p4p_ranking_id, rank, fighter_id, weight_class_id,
                                             weight_class_name, wins, ko_wins, losses, draws)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (ranking_id, rank, fighter_id, division["weight_class_id"], division["weight_class_name"],
             wins, ko_wins, losses, draws),
        )
        for held in champions.get_belts_held(conn, fighter_id):
            conn.execute(
                "INSERT INTO p4p_entry_belts (p4p_ranking_id, fighter_id, belt_weight_class_id, belt_weight_class_name) "
                "VALUES (?, ?, ?, ?)",
                (ranking_id, fighter_id, held["weight_class_id"], held["weight_class"]),
            )
    return ranking_id

# --- READ ---
def get_previous_p4p(conn: sqlite3.Connection) -> dict | None:
    """ The most recent P4P snapshot (to copy forward), with each fighter's current status """
    header = conn.execute(
        "SELECT p4p_ranking_id, game_year, game_month FROM p4p_rankings "
        "ORDER BY game_year DESC, game_month DESC LIMIT 1"
    ).fetchone()
    if header is None:
        return None
    entries = conn.execute(
        """
        SELECT e.rank, e.fighter_id, (f.retired_in_game_date IS NULL) AS is_active,
               f.first_name || ' ' || f.last_name AS fighter_name
        FROM p4p_ranking_entries e JOIN fighters f ON f.fighter_id = e.fighter_id
        WHERE e.p4p_ranking_id = ? ORDER BY e.rank
        """,
        (header["p4p_ranking_id"],),
    ).fetchall()
    return {
        "p4p_ranking_id": header["p4p_ranking_id"],
        "month_label": month_label(header["game_year"], header["game_month"]),
        "entries": [{**dict(e), "is_active": bool(e["is_active"])} for e in entries],
    }

def list_p4p(conn: sqlite3.Connection) -> list[dict]:
    """Snapshot headers, newest month first."""
    rows = conn.execute(
        "SELECT p4p_ranking_id, game_year, game_month, recorded_in_game_date, recorded_real_date "
        "FROM p4p_rankings ORDER BY game_year DESC, game_month DESC"
    ).fetchall()
    return [_with_label(r) for r in rows]

def get_p4p(conn: sqlite3.Connection, p4p_ranking_id: int) -> dict | None:
    """One snapshot with its entries (rank, fighter, division then, record then, belts then)."""
    header = conn.execute(
        "SELECT p4p_ranking_id, game_year, game_month, recorded_in_game_date, recorded_real_date "
        "FROM p4p_rankings WHERE p4p_ranking_id = ?",
        (p4p_ranking_id,),
    ).fetchone()
    if header is None:
        return None
    result = _with_label(header)
    entries = [
        dict(e) for e in conn.execute(
            """
            SELECT e.rank, e.fighter_id, f.first_name || ' ' || f.last_name AS fighter_name,
                   e.weight_class_id, e.weight_class_name, e.wins, e.ko_wins, e.losses, e.draws
            FROM p4p_ranking_entries e JOIN fighters f ON f.fighter_id = e.fighter_id
            WHERE e.p4p_ranking_id = ? ORDER BY e.rank
            """,
            (p4p_ranking_id,),
        ).fetchall()
    ]
    belts: dict[int, list[str]] = {}
    for b in conn.execute(
        "SELECT fighter_id, belt_weight_class_name FROM p4p_entry_belts WHERE p4p_ranking_id = ? "
        "ORDER BY belt_weight_class_id",
        (p4p_ranking_id,),
    ).fetchall():
        belts.setdefault(b["fighter_id"], []).append(b["belt_weight_class_name"])
    for entry in entries:
        entry["belts"] = belts.get(entry["fighter_id"], [])
    result["entries"] = entries
    return result

# --- UPDATE ---

# --- DELETE ---
def delete_p4p(conn: sqlite3.Connection, p4p_ranking_id: int) -> None:
    """Remove a whole snapshot (entries and belts go with it), e.g. to record that month again."""
    cursor = conn.execute("DELETE FROM p4p_rankings WHERE p4p_ranking_id = ?", (p4p_ranking_id,))
    if cursor.rowcount == 0:
        raise ValueError(f"Pound-for-pound ranking #{p4p_ranking_id} does not exist.")
