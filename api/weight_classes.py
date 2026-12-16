"""Weight classes: lookup and management."""

from __future__ import annotations

import sqlite3

from . import champions, game_state

WEIGHT_FLOOR_LBS = 100       # the game's lightest possible weigh-in
MAX_CLASS_LIMIT_LBS = 999    # sanity cap for a class's upper limit

_LIST_SQL = """
    SELECT wc.weight_class_id, wc.name, wc.max_weight_lbs,
           (SELECT COUNT(*) FROM fighters f
             WHERE f.weight_class_id = wc.weight_class_id) AS fighter_count
    FROM weight_classes wc
    ORDER BY wc.max_weight_lbs IS NULL, wc.max_weight_lbs
"""

def _validate(
    conn: sqlite3.Connection,
    name: str,
    max_weight_lbs: int | None,
    exclude_id: int | None = None,
) -> tuple[str, int | None]:
    """Check uniqueness and range; `exclude_id` is the class being edited (if any)."""
    name = name.strip()
    errors: list[str] = []

    if not name:
        errors.append("Name is required.")
    elif conn.execute(
        "SELECT 1 FROM weight_classes WHERE lower(name) = lower(?) AND weight_class_id IS NOT ?",
        (name, exclude_id),
    ).fetchone():
        errors.append(f"A weight class named '{name}' already exists.")

    if max_weight_lbs is None:
        other = conn.execute(
            "SELECT name FROM weight_classes WHERE max_weight_lbs IS NULL AND weight_class_id IS NOT ?",
            (exclude_id,),
        ).fetchone()
        if other:
            errors.append(f"'{other['name']}' already has no upper limit; only one class can.")
    elif not WEIGHT_FLOOR_LBS <= max_weight_lbs <= MAX_CLASS_LIMIT_LBS:
        errors.append(f"Maximum must be between {WEIGHT_FLOOR_LBS} and {MAX_CLASS_LIMIT_LBS} lbs.")
    else:
        other = conn.execute(
            "SELECT name FROM weight_classes WHERE max_weight_lbs = ? AND weight_class_id IS NOT ?",
            (max_weight_lbs, exclude_id),
        ).fetchone()
        if other:
            errors.append(f"'{other['name']}' already has a maximum of {max_weight_lbs} lbs.")

    if errors:
        raise ValueError("\n".join(errors))
    return name, max_weight_lbs

# --- CREATE ---
def add_weight_class(conn: sqlite3.Connection, name: str, max_weight_lbs: int | None) -> int:
    name, max_weight_lbs = _validate(conn, name, max_weight_lbs)
    # Pick the id ourselves: SQLite would reuse the highest id after it was deleted, and a deleted
    # division's id lives on in the ranking history (as a division, a belt, or a fighter's division).
    new_id = conn.execute(
        "SELECT MAX("
        "COALESCE((SELECT MAX(weight_class_id) FROM weight_classes), 0), "
        "COALESCE((SELECT MAX(weight_class_id) FROM rankings), 0), "
        "COALESCE((SELECT MAX(belt_weight_class_id) FROM ranking_entry_belts), 0), "
        "COALESCE((SELECT MAX(weight_class_id) FROM p4p_ranking_entries), 0), "
        "COALESCE((SELECT MAX(belt_weight_class_id) FROM p4p_entry_belts), 0)"
        ") + 1"
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO weight_classes (weight_class_id, name, max_weight_lbs) VALUES (?, ?, ?)",
        (new_id, name, max_weight_lbs),
    )
    champions.create_vacant_belt(conn, new_id)  # every division starts with a vacant belt
    return new_id

# --- READ ---
def list_weight_classes(conn: sqlite3.Connection) -> list[dict]:
    """All classes, lightest first. `min_weight_lbs` is derived: one pound above the
    next lighter class's limit (or the game's floor for the lightest class)."""
    classes: list[dict] = []
    previous_max: int | None = None
    for row in conn.execute(_LIST_SQL).fetchall():
        wc = dict(row)
        wc["min_weight_lbs"] = WEIGHT_FLOOR_LBS if previous_max is None else previous_max + 1
        previous_max = wc["max_weight_lbs"]
        classes.append(wc)
    return classes

def class_for_weight(conn: sqlite3.Connection, weight_lbs: int) -> dict | None:
    """Lightest division whose (inclusive) limit covers this weight."""
    row = conn.execute(
        "SELECT weight_class_id, name, max_weight_lbs FROM weight_classes "
        "WHERE max_weight_lbs IS NULL OR max_weight_lbs >= ? "
        "ORDER BY max_weight_lbs IS NULL, max_weight_lbs LIMIT 1",
        (weight_lbs,),
    ).fetchone()
    return dict(row) if row else None

# --- UPDATE ---
def update_weight_class(
    conn: sqlite3.Connection, weight_class_id: int, name: str, max_weight_lbs: int | None
) -> None:
    name, max_weight_lbs = _validate(conn, name, max_weight_lbs, exclude_id=weight_class_id)
    cursor = conn.execute(
        "UPDATE weight_classes SET name = ?, max_weight_lbs = ? WHERE weight_class_id = ?",
        (name, max_weight_lbs, weight_class_id),
    )
    if cursor.rowcount == 0:
        raise ValueError("That weight class no longer exists.")

# --- DELETE ---
def delete_weight_class(conn: sqlite3.Connection, weight_class_id: int) -> None:
    row = conn.execute(
        "SELECT wc.name, (SELECT COUNT(*) FROM fighters f WHERE f.weight_class_id = wc.weight_class_id) AS n "
        "FROM weight_classes wc WHERE wc.weight_class_id = ?",
        (weight_class_id,),
    ).fetchone()
    if row is None:
        raise ValueError("That weight class no longer exists.")
    if row["n"]:
        raise ValueError(f"'{row['name']}' can't be deleted while {row['n']} fighter(s) are assigned to it.")
    bouts = conn.execute(
        "SELECT COUNT(*) FROM bouts WHERE weight_class_id = ?", (weight_class_id,)
    ).fetchone()[0]
    if bouts:
        raise ValueError(f"'{row['name']}' can't be deleted while {bouts} bout(s) belong to it.")
    champions.delete_belt(conn, weight_class_id, game_state.get_in_game_date(conn))  # relinquished (logged)
    conn.execute("DELETE FROM weight_classes WHERE weight_class_id = ?", (weight_class_id,))