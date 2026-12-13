from __future__ import annotations
from datetime import date

import calendar
import sqlite3

from . import champions, game_calendar, weight_classes

MAX_RANKED = 10

_HEADER_SQL = """
    SELECT r.ranking_id, r.weight_class_id, r.weight_class_name, r.game_year, r.game_month,
           r.recorded_in_game_date, r.recorded_real_date, r.champion_fighter_id,
           CASE WHEN f.fighter_id IS NULL THEN NULL
                ELSE f.first_name || ' ' || f.last_name END AS champion_name
    FROM rankings r LEFT JOIN fighters f ON f.fighter_id = r.champion_fighter_id
"""

def month_label(year: int, month: int) -> str:
    return f"{calendar.month_name[month]} {year}"

def recording_period(today: date) -> dict:
    """ Which game month is it, and can rankings be recorded today (a Monday or Friday)? """
    if not game_calendar.is_valid_game_date(today):
        return {
            "open": False, "year": None, "month": None, "month_label": "",
            "message": f"The in-game date ({today.isoformat()}) is not a valid in-game date. Set a valid one in Settings.",
        }
    year, month, _, _ = game_calendar.game_date_parts(today)
    is_open = today.weekday() in (game_calendar.MONDAY, game_calendar.FRIDAY)
    if is_open:
        message = f"Recording rankings for {month_label(year, month)} (in-game date: {today.strftime('%A %d %B %Y')})."
    else:
        message = (
            f"Rankings can only be recorded on a Monday or Friday. "
            f"The in-game date is {today.strftime('%A %d %B %Y')}."
        )
    return {"open": is_open, "year": year, "month": month, "month_label": month_label(year, month), "message": message}

def recording_overview(conn: sqlite3.Connection, today: date) -> dict:
    """Can rankings be recorded today, for which game month, and which divisions are done?

    Rankings are recorded on a Monday or Friday, once per division per game month.
    """
    period = recording_period(today)
    if period["year"] is None:
        return {**period, "divisions": []}
    rows = conn.execute(
        """
        SELECT wc.weight_class_id, wc.name,
               EXISTS (SELECT 1 FROM rankings r WHERE r.weight_class_id = wc.weight_class_id
                         AND r.game_year = ? AND r.game_month = ?) AS recorded
        FROM weight_classes wc
        ORDER BY wc.max_weight_lbs IS NULL, wc.max_weight_lbs
        """,
        (period["year"], period["month"]),
    ).fetchall()
    return {**period, "divisions": [{**dict(r), "recorded": bool(r["recorded"])} for r in rows]}

def division_limits(conn: sqlite3.Connection, weight_class_id: int) -> tuple[int, int | None] | None:
    """(lowest, highest) weight in lbs for a division; highest is None for the open-ended one."""
    for wc in weight_classes.list_weight_classes(conn):
        if wc["weight_class_id"] == weight_class_id:
            return wc["min_weight_lbs"], wc["max_weight_lbs"]
    return None


def _within(weight_lbs: int, limits: tuple[int, int | None]) -> bool:
    low, high = limits
    return weight_lbs >= low and (high is None or weight_lbs <= high)


def _span(limits: tuple[int, int | None]) -> str:
    low, high = limits
    return f"{low}+ lbs" if high is None else f"{low}-{high} lbs"

def _with_label(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["month_label"] = month_label(d["game_year"], d["game_month"])
    return d

def eligible_fighters(conn: sqlite3.Connection, weight_class_id: int) -> list[dict]:
    """Active fighters whose CURRENT weight is within the division's limits (who can be ranked there)."""
    limits = division_limits(conn, weight_class_id)
    if limits is None:
        return []
    low, high = limits
    rows = conn.execute(
        """
        SELECT f.fighter_id, f.first_name, f.last_name, f.nickname, f.nickname_placement, f.weight_lbs,
               wc.name AS weight_class,
               COALESCE(r.wins, 0) AS wins, COALESCE(r.ko_wins, 0) AS ko_wins,
               COALESCE(r.losses, 0) AS losses, COALESCE(r.draws, 0) AS draws
        FROM fighters f
        JOIN weight_classes wc ON wc.weight_class_id = f.weight_class_id
        LEFT JOIN records r ON r.fighter_id = f.fighter_id
        WHERE f.retired_in_game_date IS NULL AND f.weight_lbs >= ? AND (? IS NULL OR f.weight_lbs <= ?)
        ORDER BY f.last_name COLLATE NOCASE, f.first_name COLLATE NOCASE
        """,
        (low, high, high),
    ).fetchall()
    return [dict(r) for r in rows]

# --- CREATE ---
def record_ranking(conn: sqlite3.Connection, weight_class_id: int, fighter_ids: list[int], today: date) -> int:
    """Save a division's ranking (best fighter first) for the current game month; returns ranking_id.

    The record and belts of every fighter, and the division's champion, are read from the
    database now and stored with the snapshot.
    """
    overview = recording_overview(conn, today)
    if not overview["open"]:
        raise ValueError(overview["message"])
    division = conn.execute(
        "SELECT name FROM weight_classes WHERE weight_class_id = ?", (weight_class_id,)
    ).fetchone()
    if division is None:
        raise ValueError("That weight class no longer exists.")
    year, month, label = overview["year"], overview["month"], overview["month_label"]
    if conn.execute(
        "SELECT 1 FROM rankings WHERE weight_class_id = ? AND game_year = ? AND game_month = ?",
        (weight_class_id, year, month),
    ).fetchone():
        raise ValueError(f"The {division['name']} rankings for {label} have already been recorded.")

    errors: list[str] = []
    if not fighter_ids:
        errors.append("Add at least one fighter to the ranking.")
    if len(fighter_ids) > MAX_RANKED:
        errors.append(f"Only the top {MAX_RANKED} are tracked ({len(fighter_ids)} given).")
    if len(set(fighter_ids)) != len(fighter_ids):
        errors.append("A fighter can only appear once in a ranking.")
    limits = division_limits(conn, weight_class_id)
    for fighter_id in dict.fromkeys(fighter_ids):
        row = conn.execute(
            "SELECT first_name, last_name, retired_in_game_date, weight_lbs FROM fighters WHERE fighter_id = ?",
            (fighter_id,),
        ).fetchone()
        if row is None:
            errors.append(f"Fighter #{fighter_id} does not exist.")
        elif row["retired_in_game_date"]:
            errors.append(f"{row['first_name']} {row['last_name']} (#{fighter_id}) is retired.")
        elif limits is not None and not _within(row["weight_lbs"], limits):
            errors.append(
                f"{row['first_name']} {row['last_name']} (#{fighter_id}) weighs {row['weight_lbs']} lbs, "
                f"outside the {division['name']} limits ({_span(limits)})."
            )
    if errors:
        raise ValueError("\n".join(errors))

    belt = champions.get_champion(conn, weight_class_id)
    cursor = conn.execute(
        """
        INSERT INTO rankings (weight_class_id, weight_class_name, game_year, game_month,
                              recorded_in_game_date, recorded_real_date, champion_fighter_id)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (weight_class_id, division["name"], year, month, today.isoformat(), date.today().isoformat(),
         belt["fighter_id"] if belt else None),
    )
    ranking_id = cursor.lastrowid
    for rank, fighter_id in enumerate(fighter_ids, start=1):
        record = conn.execute(
            "SELECT wins, ko_wins, losses, draws FROM records WHERE fighter_id = ?", (fighter_id,)
        ).fetchone()
        wins, ko_wins, losses, draws = tuple(record) if record else (0, 0, 0, 0)
        conn.execute(
            "INSERT INTO ranking_entries (ranking_id, rank, fighter_id, wins, ko_wins, losses, draws) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (ranking_id, rank, fighter_id, wins, ko_wins, losses, draws),
        )
        for held in champions.get_belts_held(conn, fighter_id):  # may be another division's belt
            conn.execute(
                "INSERT INTO ranking_entry_belts (ranking_id, fighter_id, belt_weight_class_id, belt_weight_class_name) "
                "VALUES (?, ?, ?, ?)",
                (ranking_id, fighter_id, held["weight_class_id"], held["weight_class"]),
            )
    return ranking_id

# --- READ ---
def get_previous_ranking(conn: sqlite3.Connection, weight_class_id: int) -> dict | None:
    """ The division's most recent snapshot (to copy forward), with each fighter's current status """
    header = conn.execute(
        "SELECT ranking_id, game_year, game_month FROM rankings WHERE weight_class_id = ? "
        "ORDER BY game_year DESC, game_month DESC LIMIT 1",
        (weight_class_id,),
    ).fetchone()
    if header is None:
        return None
    entries = conn.execute(
        """
        SELECT e.rank, e.fighter_id, (f.retired_in_game_date IS NULL) AS is_active, f.weight_lbs,
               f.first_name || ' ' || f.last_name AS fighter_name
        FROM ranking_entries e JOIN fighters f ON f.fighter_id = e.fighter_id
        WHERE e.ranking_id = ? ORDER BY e.rank
        """,
        (header["ranking_id"],),
    ).fetchall()
    limits = division_limits(conn, weight_class_id)
    return {
        "ranking_id": header["ranking_id"],
        "month_label": month_label(header["game_year"], header["game_month"]),
        "entries": [
            {**dict(e), "is_active": bool(e["is_active"]),
             "in_division": limits is None or _within(e["weight_lbs"], limits)}   # weight still in range?
            for e in entries
        ],
    }

def list_rankings(conn: sqlite3.Connection, weight_class_id: int | None = None) -> list[dict]:
    """Snapshot headers, newest month first (optionally for one division)."""
    where, params = ("", ()) if weight_class_id is None else (" WHERE r.weight_class_id = ?", (weight_class_id,))
    rows = conn.execute(
        _HEADER_SQL + where + " ORDER BY r.game_year DESC, r.game_month DESC, r.weight_class_id", params
    ).fetchall()
    return [_with_label(r) for r in rows]

def get_ranking(conn: sqlite3.Connection, ranking_id: int) -> dict | None:
    """One snapshot with its entries (rank, fighter, record then, belts then)."""
    header = conn.execute(_HEADER_SQL + " WHERE r.ranking_id = ?", (ranking_id,)).fetchone()
    if header is None:
        return None
    result = _with_label(header)
    entries = [
        dict(e) for e in conn.execute(
            """
            SELECT e.rank, e.fighter_id, f.first_name || ' ' || f.last_name AS fighter_name,
                   e.wins, e.ko_wins, e.losses, e.draws
            FROM ranking_entries e JOIN fighters f ON f.fighter_id = e.fighter_id
            WHERE e.ranking_id = ? ORDER BY e.rank
            """,
            (ranking_id,),
        ).fetchall()
    ]
    belts: dict[int, list[str]] = {}
    for b in conn.execute(
        "SELECT fighter_id, belt_weight_class_name FROM ranking_entry_belts WHERE ranking_id = ? "
        "ORDER BY belt_weight_class_id",
        (ranking_id,),
    ).fetchall():
        belts.setdefault(b["fighter_id"], []).append(b["belt_weight_class_name"])
    for entry in entries:
        entry["belts"] = belts.get(entry["fighter_id"], [])
    result["entries"] = entries
    return result

def get_ranking_divisions(conn: sqlite3.Connection) -> list[dict]:
    """Every division that appears in the history (including deleted ones), under its latest name."""
    rows = conn.execute(
        "SELECT weight_class_id, weight_class_name FROM rankings "
        "WHERE ranking_id IN (SELECT MAX(ranking_id) FROM rankings GROUP BY weight_class_id) "
        "ORDER BY weight_class_id"
    ).fetchall()
    return [dict(r) for r in rows]

# --- UPDATE ---

# --- DELETE ---
def delete_ranking(conn: sqlite3.Connection, ranking_id: int) -> None:
    """Remove a whole snapshot (entries and belts go with it), e.g. to record that month again."""
    cursor = conn.execute("DELETE FROM rankings WHERE ranking_id = ?", (ranking_id,))
    if cursor.rowcount == 0:
        raise ValueError(f"Ranking #{ranking_id} does not exist.")


def division_standing(conn: sqlite3.Connection, weight_class_id: int, fighter_id: int) -> dict:
    """Where a fighter stands in a division's LATEST ranking snapshot (the same rule as the pre-fight
    profile): `{rank (1-10 or None), is_champion, ranking_id (None = no ranking yet), month_label}`."""
    header = conn.execute(
        "SELECT ranking_id, champion_fighter_id, game_year, game_month FROM rankings WHERE weight_class_id = ? "
        "ORDER BY game_year DESC, game_month DESC LIMIT 1",
        (weight_class_id,),
    ).fetchone()
    if header is None:
        return {"rank": None, "is_champion": False, "ranking_id": None, "month_label": ""}
    entry = conn.execute(
        "SELECT rank FROM ranking_entries WHERE ranking_id = ? AND fighter_id = ?", (header["ranking_id"], fighter_id)
    ).fetchone()
    return {
        "rank": entry["rank"] if entry else None,
        "is_champion": header["champion_fighter_id"] == fighter_id,
        "ranking_id": header["ranking_id"],
        "month_label": date(header["game_year"], header["game_month"], 1).strftime("%B %Y"),
    }
