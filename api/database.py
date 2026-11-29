from __future__ import annotations
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Iterator

import sqlite3

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
DB_FILENAME = "prizefighters.db"

# Bump this and add a migration step in initialize() whenever the schema changes
SCHEMA_VERSION = 2

SCHEMA = f"""
-- One row only (id is pinned to 1): the simulation's own calendar.
CREATE TABLE IF NOT EXISTS game_state (
    id           INTEGER PRIMARY KEY CHECK (id = 1),
    in_game_date TEXT NOT NULL                      -- ISO 8601, YYYY-MM-DD
);

-- Mirrors data/countries.csv (the CSV stays the source of truth; synced on startup).
CREATE TABLE IF NOT EXISTS countries (
    a2   TEXT PRIMARY KEY CHECK (length(a2) = 2),
    name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS weight_classes (
    weight_class_id INTEGER PRIMARY KEY,
    name            TEXT NOT NULL UNIQUE,
    max_weight_lbs  INTEGER UNIQUE                  -- upper limit, inclusive; NULL = no limit
);

CREATE TABLE IF NOT EXISTS fighters (
    fighter_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    first_name          TEXT NOT NULL,
    last_name           TEXT NOT NULL,
    nickname            TEXT,
    nickname_placement  TEXT CHECK (nickname_placement IN ('Prefix', 'Middle', 'Suffix')),
    hometown            TEXT NOT NULL,
    country             TEXT NOT NULL REFERENCES countries (a2),
    birthdate           TEXT NOT NULL,              -- ISO 8601
    weight_lbs          INTEGER NOT NULL,
    weight_class_id     INTEGER NOT NULL REFERENCES weight_classes (weight_class_id),
    reach_in            INTEGER NOT NULL,
    stance              TEXT NOT NULL CHECK (stance IN ('Orthodox', 'Southpaw')),
    style               TEXT NOT NULL CHECK (style IN ('In Fighter', 'Out Boxer', 'Brawler', 'Boxer Puncher')),
    signed_in_game_date TEXT NOT NULL,              -- game_state.in_game_date at signing
    created_real_date   TEXT NOT NULL,              -- real-life date the row was added
    CHECK ((nickname IS NULL) = (nickname_placement IS NULL)),
    UNIQUE (first_name, last_name, birthdate)
);

-- One professional record per fighter (UNIQUE makes it one-to-one).
CREATE TABLE IF NOT EXISTS records (
    record_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    fighter_id INTEGER NOT NULL UNIQUE REFERENCES fighters (fighter_id) ON DELETE CASCADE,
    wins       INTEGER NOT NULL DEFAULT 0 CHECK (wins >= 0),
    ko_wins    INTEGER NOT NULL DEFAULT 0 CHECK (ko_wins >= 0),
    losses     INTEGER NOT NULL DEFAULT 0 CHECK (losses >= 0),
    draws      INTEGER NOT NULL DEFAULT 0 CHECK (draws >= 0),
    CHECK (ko_wins <= wins)
);

PRAGMA user_version = {SCHEMA_VERSION};
"""

# Standard professional divisions. Edit to match the game's own list.
DEFAULT_WEIGHT_CLASSES: list[tuple[str, int | None]] = [
    ("Minimumweight", 105),
    ("Light Flyweight", 108),
    ("Flyweight", 112),
    ("Super Flyweight", 115),
    ("Bantamweight", 118),
    ("Super Bantamweight", 122),
    ("Featherweight", 126),
    ("Super Featherweight", 130),
    ("Lightweight", 135),
    ("Super Lightweight", 140),
    ("Welterweight", 147),
    ("Super Welterweight", 154),
    ("Middleweight", 160),
    ("Super Middleweight", 168),
    ("Light Heavyweight", 175),
    ("Cruiserweight", 200),
    ("Heavyweight", None),
]

@contextmanager
def connection(db_path: Path) -> Iterator[sqlite3.Connection]:
    """ Open a connection; commit on success, roll back on error, always close """
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")  # off by default in SQLite
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def initialize(db_path: Path) -> None:
    """ Create the .db file, schema and seed rows if they do not exist yet """
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with connection(db_path) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError(
                f"{db_path.name} has schema version {version}, newer than this "
                f"code understands ({SCHEMA_VERSION})."
            )
        if version < SCHEMA_VERSION:
            # Every statement is CREATE ... IF NOT EXISTS, so this builds a fresh
            # database and also upgrades an older one by adding what is missing
            conn.executescript(SCHEMA)
            if version == 1:
                # v1 -> v2: fighters signed before records existed get an all-zero record
                conn.execute("INSERT INTO records (fighter_id) SELECT fighter_id FROM fighters")

        if conn.execute("SELECT COUNT(*) FROM weight_classes").fetchone()[0] == 0:
            conn.executemany(
                "INSERT INTO weight_classes (name, max_weight_lbs) VALUES (?, ?)",
                DEFAULT_WEIGHT_CLASSES,
            )
        # Placeholder until the user sets the real in-game date in the UI
        conn.execute(
            "INSERT OR IGNORE INTO game_state (id, in_game_date) VALUES (1, ?)",
            (date.today().isoformat(),),
        )