from __future__ import annotations
from datetime import date

import sqlite3

# Belt history (belt_history table): every change of a belt's holder, stamped with both dates.
BELT_EVENTS = ("CROWNED", "VACATED")
# Why a belt became vacant (VACATED rows only):
#   VACATED          given up or stripped (the Vacate belt button, or set_champion(None))
#   RETIRED          the champion retired
#   REPLACED         set_champion crowned someone else while this fighter held it
#   DIVISION_DELETED the weight class was deleted
VACATE_REASONS = ("VACATED", "RETIRED", "REPLACED", "DIVISION_DELETED")
SATURDAY = 5   # date.weekday()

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

def vacate_status(today: date) -> tuple[bool, str]:
    """ (allowed?, message): a belt can be vacated on any day but a Saturday (fight night) """
    if today.weekday() == SATURDAY:
        return False, "Belts can't be vacated on a Saturday (fight night). Vacate it on another day."
    return True, "Belts can be vacated today."

def _refuse_on_saturday(today: date) -> None:
    allowed, message = vacate_status(today)
    if not allowed:
        raise ValueError(message)

def get_belt_history(conn: sqlite3.Connection, weight_class_id: int | None = None,
                     fighter_id: int | None = None) -> list[dict]:
    """ Belt changes, oldest first; optionally for one division and/or one fighter """
    where, params = [], []
    if weight_class_id is not None:
        where.append("h.weight_class_id = ?")
        params.append(weight_class_id)
    if fighter_id is not None:
        where.append("h.fighter_id = ?")
        params.append(fighter_id)
    rows = conn.execute(
        """
        SELECT h.belt_event_id, h.weight_class_id, h.weight_class_name, h.fighter_id,
               f.first_name || ' ' || f.last_name AS fighter_name, h.event, h.reason,
               h.in_game_date, h.real_date, h.inferred, h.bout_id
        FROM belt_history h JOIN fighters f ON f.fighter_id = h.fighter_id
        """ + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY h.belt_event_id",
        params,
    ).fetchall()
    return [dict(r) | {"inferred": bool(r["inferred"])} for r in rows]

def get_reigns(conn: sqlite3.Connection, today: date, weight_class_id: int | None = None,
               fighter_id: int | None = None) -> list[dict]:
    """ Each CROWNED paired with the VACATED that ended it (None = still champion), oldest first.
    `days` counts calendar days in-game up to the end, or up to `today` for a current reign. """
    open_reigns: dict[int | None, dict] = {}
    reigns = []
    for e in get_belt_history(conn, weight_class_id):
        key = e["weight_class_id"] if e["weight_class_id"] is not None else e["weight_class_name"]
        if e["event"] == "CROWNED":
            reign = {
                "weight_class_id": e["weight_class_id"], "weight_class_name": e["weight_class_name"],
                "fighter_id": e["fighter_id"], "fighter_name": e["fighter_name"],
                "started_in_game_date": e["in_game_date"], "started_real_date": e["real_date"],
                "start_inferred": e["inferred"], "ended_in_game_date": None, "ended_real_date": None,
                "end_reason": None,
            }
            open_reigns[key] = reign
            reigns.append(reign)
        else:
            reign = open_reigns.pop(key, None)
            if reign is not None and reign["fighter_id"] == e["fighter_id"]:
                reign.update(ended_in_game_date=e["in_game_date"], ended_real_date=e["real_date"], end_reason=e["reason"])
    for reign in reigns:
        end = date.fromisoformat(reign["ended_in_game_date"]) if reign["ended_in_game_date"] else today
        reign["days"] = (end - date.fromisoformat(reign["started_in_game_date"])).days
    if fighter_id is not None:
        reigns = [r for r in reigns if r["fighter_id"] == fighter_id]
    return reigns

def _log(conn: sqlite3.Connection, weight_class_id: int, fighter_id: int, event: str,
         reason: str | None, today: date, bout_id: int | None = None) -> None:
    """ One belt_history row; the division's name is copied so it survives the division being deleted.
    `bout_id`: the title bout that caused it (won or lost in the ring), None for a change made by hand """
    conn.execute(
        """
        INSERT INTO belt_history (weight_class_id, weight_class_name, fighter_id, event, reason, in_game_date,
                                  real_date, bout_id)
        SELECT weight_class_id, name, ?, ?, ?, ?, ?, ? FROM weight_classes WHERE weight_class_id = ?
        """,
        (fighter_id, event, reason, today.isoformat(), date.today().isoformat(), bout_id, weight_class_id),
    )

def _holder(conn: sqlite3.Connection, weight_class_id: int) -> int | None:
    row = conn.execute("SELECT fighter_id FROM champion WHERE weight_class_id = ?", (weight_class_id,)).fetchone()
    if row is None:
        raise ValueError("That weight class has no championship record.")
    return row["fighter_id"]

# --- UDPATE ---
def set_champion(conn: sqlite3.Connection, weight_class_id: int, fighter_id: int | None, today: date,
                 bout_id: int | None = None) -> None:
    """ Crown a fighter, or pass None to make the belt vacant (not on a Saturday). Logged in belt_history:
    the old holder VACATED (REPLACED, or VACATED for None), the new one CROWNED; `bout_id` when a title bout did it. """
    if fighter_id is not None and conn.execute(
        "SELECT 1 FROM fighters WHERE fighter_id = ?", (fighter_id,)
    ).fetchone() is None:
        raise ValueError(f"Fighter #{fighter_id} does not exist.")
    current = _holder(conn, weight_class_id)
    if current == fighter_id:
        return                                            # no change, nothing to log
    if fighter_id is None:
        _refuse_on_saturday(today)
    if current is not None:
        _log(conn, weight_class_id, current, "VACATED", "VACATED" if fighter_id is None else "REPLACED", today, bout_id)
    if fighter_id is not None:
        _log(conn, weight_class_id, fighter_id, "CROWNED", None, today, bout_id)
    conn.execute("UPDATE champion SET fighter_id = ? WHERE weight_class_id = ?", (fighter_id, weight_class_id))

def crown_title_winner(conn: sqlite3.Connection, bout: sqlite3.Row, winner_id: int | None, today: date) -> str | None:
    """ After a title bout's result (any mode): the winner holds the belt. A champion who wins keeps it (a defence),
    a challenger who wins or the winner of a vacant belt is crowned (logged with the bout), a draw changes
    nothing. Returns a sentence for the save message, or None for a non-title bout. """
    if not bout["is_championship"]:
        return None
    weight_class_id = bout["weight_class_id"]
    division = conn.execute("SELECT name FROM weight_classes WHERE weight_class_id = ?", (weight_class_id,)).fetchone()
    holder = _holder(conn, weight_class_id)

    def name(fighter_id: int) -> str:
        row = conn.execute("SELECT first_name, last_name FROM fighters WHERE fighter_id = ?", (fighter_id,)).fetchone()
        return f"{row['first_name']} {row['last_name']}"

    if winner_id is None:
        return (f"Draw: {name(holder)} keeps the {division['name']} title." if holder
                else f"Draw: the {division['name']} title stays vacant.")
    if winner_id == holder:
        return f"{name(winner_id)} defends the {division['name']} title."
    set_champion(conn, weight_class_id, winner_id, today, bout["bout_id"])
    return f"{name(winner_id)} is the new {division['name']} champion."

def vacate_belt(conn: sqlite3.Connection, weight_class_id: int, fighter_id: int, today: date) -> None:
    """ Make one belt vacant, but only if this fighter really holds it right now (and not on a Saturday) """
    _refuse_on_saturday(today)
    cursor = conn.execute(
        "UPDATE champion SET fighter_id = NULL WHERE weight_class_id = ? AND fighter_id = ?",
        (weight_class_id, fighter_id),
    )
    if cursor.rowcount == 0:
        raise ValueError("That fighter doesn't currently hold this belt.")
    _log(conn, weight_class_id, fighter_id, "VACATED", "VACATED", today)

def vacate_belts_held_by(conn: sqlite3.Connection, fighter_id: int, today: date, reason: str = "RETIRED") -> int:
    """ Make every belt this fighter holds vacant (not on a Saturday); returns how many there were """
    belts = get_belts_held(conn, fighter_id)
    if belts:
        _refuse_on_saturday(today)
    for belt in belts:
        _log(conn, belt["weight_class_id"], fighter_id, "VACATED", reason, today)
    conn.execute("UPDATE champion SET fighter_id = NULL WHERE fighter_id = ?", (fighter_id,))
    return len(belts)

# --- DELETE ---
def delete_belt(conn: sqlite3.Connection, weight_class_id: int, today: date) -> None:
    """ Remove a division's belt (used when the weight class is deleted); the champion loses it.
    Allowed on any day: it is a settings change, not a vacated title, but it is logged. """
    holder = conn.execute("SELECT fighter_id FROM champion WHERE weight_class_id = ?", (weight_class_id,)).fetchone()
    if holder is not None and holder["fighter_id"] is not None:
        _log(conn, weight_class_id, holder["fighter_id"], "VACATED", "DIVISION_DELETED", today)
    conn.execute("DELETE FROM champion WHERE weight_class_id = ?", (weight_class_id,))
