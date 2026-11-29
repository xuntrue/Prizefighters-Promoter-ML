from __future__ import annotations
from pathlib import Path

import csv
import re
import sqlite3

COUNTRIES_FILE = "countries.csv"
FLAGS_DIR = "country_flags"

# --- CREATE ---
def load_countries_csv(csv_path: Path) -> list[tuple[str, str]]:
    """ Read (A-2 code, country name) pairs; the first row is a header """
    if not csv_path.exists():
        raise FileNotFoundError(f"Country list not found: {csv_path}")

    countries: dict[str, str] = {}
    with csv_path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        next(reader, None)  # header
        for line_no, row in enumerate(reader, start=2):
            if not row or not row[0].strip():
                continue
            code = row[0].strip().upper()
            if len(row) < 2 or len(code) != 2:
                raise ValueError(f"{csv_path.name} line {line_no}: expected 'A-2 code,Country name'.")
            countries[code] = row[1].strip()
    return list(countries.items())


def sync_countries(conn: sqlite3.Connection, csv_path: Path) -> int:
    """ Upsert the CSV into the countries table so fighters can reference it """
    rows = load_countries_csv(csv_path)
    conn.executemany(
        "INSERT INTO countries (a2, name) VALUES (?, ?) "
        "ON CONFLICT(a2) DO UPDATE SET name = excluded.name",
        rows,
    )
    return len(rows)

# --- READ ---
def list_countries(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute("SELECT a2, name FROM countries ORDER BY name").fetchall()
    return [dict(r) for r in rows]

def flag_path(flags_dir: Path, code: str) -> Path | None:
    """Path to <A2>.png, or None if the file is missing."""
    path = flags_dir / f"{code.upper()}.png"
    return path if path.is_file() else None

def missing_flags(flags_dir: Path, codes: list[str]) -> list[str]:
    return [code for code in codes if flag_path(flags_dir, code) is None]

# --- UPDATE ---

# --- DELETE ---
