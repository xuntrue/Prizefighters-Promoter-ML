from __future__ import annotations
from pathlib import Path

import csv
import logging
import sqlite3

logger = logging.getLogger(__name__)

ARENAS_FILE = "arenas.csv"
COLUMNS = ("arena_id", "arena_name", "country", "city", "capacity", "founded")
MIN_FOUNDED, MAX_FOUNDED = 1000, 2100

MAX_REPORTED_PROBLEMS = 15

_SELECT = """
    SELECT a.arena_id, a.arena_name, a.country, c.name AS country_name, a.city, a.capacity, a.founded
    FROM arenas a JOIN countries c ON c.a2 = a.country
"""

def _whole_number(text: str, name: str, problems: list[str]) -> int | None:
    try:
        return int(text)
    except ValueError:
        problems.append(f"{name} must be a whole number (got '{text}')")
        return None

def _parse_row(values: dict[str, str], valid_countries: set[str]) -> tuple[dict | None, list[str]]:
    """Validate one CSV row; returns the cleaned row (or None) and a list of problems."""
    problems: list[str] = []
    arena_id = _whole_number(values["arena_id"], "arena_id", problems)
    if arena_id is not None and arena_id < 1:
        problems.append("arena_id must be 1 or more")
    if not values["arena_name"]:
        problems.append("arena_name is empty")
    if not values["city"]:
        problems.append("city is empty")
    country = values["country"].upper()
    if country not in valid_countries:
        problems.append(f"country '{values['country']}' is not an A-2 code from countries.csv")
    capacity = _whole_number(values["capacity"], "capacity", problems)
    if capacity is not None and capacity < 1:
        problems.append("capacity must be 1 or more")
    founded = _whole_number(values["founded"], "founded", problems)
    if founded is not None and not MIN_FOUNDED <= founded <= MAX_FOUNDED:
        problems.append(f"founded must be a year between {MIN_FOUNDED} and {MAX_FOUNDED}")
    if problems:
        return None, problems
    return {
        "arena_id": arena_id, "arena_name": values["arena_name"], "country": country,
        "city": values["city"], "capacity": capacity, "founded": founded,
    }, []

def load_arenas_csv(csv_path: Path, valid_countries: set[str]) -> list[dict]:
    """Read and validate arenas.csv. Every problem is reported at once, with its line number."""
    if not csv_path.exists():
        raise FileNotFoundError(f"Arena list not found: {csv_path}")

    rows: list[dict] = []
    problems: list[str] = []
    first_line: dict[int, int] = {}
    with csv_path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            raise ValueError(f"{csv_path.name} is empty.")
        header = {name.strip().lower(): name for name in reader.fieldnames if name}
        missing = [c for c in COLUMNS if c not in header]
        if missing:
            raise ValueError(
                f"{csv_path.name} is missing column(s): {', '.join(missing)}. "
                f"Expected: {', '.join(COLUMNS)}."
            )
        for line_no, raw in enumerate(reader, start=2):
            values = {c: (raw.get(header[c]) or "").strip() for c in COLUMNS}
            if not any(values.values()):
                continue  # blank line
            row, row_problems = _parse_row(values, valid_countries)
            duplicate = False
            if values["arena_id"].lstrip("-").isdigit():   # check ids even on rows with other problems
                arena_id = int(values["arena_id"])
                if arena_id in first_line:
                    row_problems.append(f"arena_id {arena_id} is already used on line {first_line[arena_id]}")
                    duplicate = True
                else:
                    first_line[arena_id] = line_no
            if row is not None and not duplicate:
                rows.append(row)
            if row_problems:
                problems.append(f"line {line_no}: " + "; ".join(row_problems))

    if problems:
        shown = problems[:MAX_REPORTED_PROBLEMS]
        extra = len(problems) - len(shown)
        more = f"\n...and {extra} more." if extra else ""
        raise ValueError(f"{csv_path.name} has {len(problems)} problem row(s):\n" + "\n".join(shown) + more)
    return rows

def sync_arenas(conn: sqlite3.Connection, csv_path: Path) -> int:
    """Upsert the CSV into the arenas table (countries must be synced first); returns the row count."""
    valid_countries = {row["a2"] for row in conn.execute("SELECT a2 FROM countries")}
    rows = load_arenas_csv(csv_path, valid_countries)
    conn.executemany(
        """
        INSERT INTO arenas (arena_id, arena_name, country, city, capacity, founded)
        VALUES (:arena_id, :arena_name, :country, :city, :capacity, :founded)
        ON CONFLICT(arena_id) DO UPDATE SET
            arena_name = excluded.arena_name, country = excluded.country, city = excluded.city,
            capacity = excluded.capacity, founded = excluded.founded
        """,
        rows,
    )
    in_csv = {r["arena_id"] for r in rows}
    gone = [
        f"#{row['arena_id']} {row['arena_name']}"
        for row in conn.execute("SELECT arena_id, arena_name FROM arenas ORDER BY arena_id")
        if row["arena_id"] not in in_csv
    ]
    if gone:
        logger.warning(
            "%d arena(s) in the database are no longer in %s (kept, in case cards use them): %s",
            len(gone), csv_path.name, ", ".join(gone),
        )
    return len(rows)

# --- CREATE ---

# --- READ ---
def list_arenas(conn: sqlite3.Connection, country: str | None = None) -> list[dict]:
    """All arenas by name, or only those in one country (A-2 code)."""
    if country is None:
        rows = conn.execute(_SELECT + " ORDER BY a.arena_name COLLATE NOCASE").fetchall()
    else:
        rows = conn.execute(
            _SELECT + " WHERE a.country = ? ORDER BY a.arena_name COLLATE NOCASE", (country.upper(),)
        ).fetchall()
    return [dict(r) for r in rows]


def get_arena(conn: sqlite3.Connection, arena_id: int) -> dict | None:
    row = conn.execute(_SELECT + " WHERE a.arena_id = ?", (arena_id,)).fetchone()
    return dict(row) if row else None
import pandas as pd

# --- UPDATE ---

# --- DELETE ---
