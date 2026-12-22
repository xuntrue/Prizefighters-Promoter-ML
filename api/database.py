from __future__ import annotations
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Iterator

import sqlite3

from .champions import BELT_EVENTS, VACATE_REASONS
from .attributes import ATTRIBUTE_FIELDS, ATTRIBUTE_STEP, MAX_ATTRIBUTE, MIN_ATTRIBUTE
from .results import AFTERMATH_TENDENCIES, CLOCK_SPEEDS, MAX_PRIZE_MONEY, PUNCH_FIELDS, ROUND_LENGTH_CS
from .career_statistics import CAREER_STAT_FIELDS
from .skills import (
    MAX_LEVEL, MAX_TRAIT_LEVEL, MAX_TRAIT_XP, MIN_LEVEL, MIN_TRAIT_LEVEL, MIN_TRAIT_XP, MIN_XP,
    SIGNATURE_TRAIT_GROUPS, SKILL_COLUMNS, XP_STEP, xp_bar_length,
)
from .tendencies import TENDENCY_FIELDS, TENDENCY_MAX, TENDENCY_MIN
from .game_calendar import snap_forward

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
DB_FILENAME = "prizefighters.db"

# Bump this and add a step to _migrate() whenever the schema changes.
#   1: fighters, countries, weight_classes, game_state
#   2: + records
#   3: + fighters.retired_in_game_date / retired_real_date
#   4: + champion, bouts
#   5: + career_statistics
#   6: career_statistics gains CHECK (punches_landed <= punches_thrown)
#   7: + rankings, ranking_entries, ranking_entry_belts
#   8: + p4p_rankings, p4p_ranking_entries, p4p_entry_belts
#   9: + arenas
#  10: + cards, card_bouts
#  11: + gyms, contracts
#  12: + tendencies
#  13: + skills
#  14: + attributes
#  15: + prefight_profiles
#  16: + bout_prefight (which pre-fight rows each bout used; back-filled from saved profiles)
#  17: + bout_results, bout_scorecards, bout_punch_stats, bout_aftermath
#  18: + bout_results.draw_type (a draw is a unanimous, split or majority decision)
#  19: + belt_history (every CROWNED / VACATED, with both dates; current champions back-filled as inferred)
#  20: + belt_history.bout_id (the title bout behind a change); title-bout winners crowned (results now crown;
#      before v20 they didn't, so earlier winners are crowned from the results: _crown_past_title_winners)
#  21: + bout_results.clock_speed (NORMAL / DOUBLE; NULL for SIMULATED); earlier SPECTATE/TOTAL results: DOUBLE
SCHEMA_VERSION = 21

# Added to fighters by migration 3. The same text is used when creating a fresh database, so both paths end up with an identical schema.
_RETIRED_IN_GAME_COLUMN = "retired_in_game_date TEXT"       # NULL while the fighter is active
_RETIRED_REAL_COLUMN = (
    "retired_real_date TEXT "
    "CHECK ((retired_in_game_date IS NULL) = (retired_real_date IS NULL))"  # set both or neither
)

_RECORDS_SQL = """
CREATE TABLE IF NOT EXISTS records (
    record_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    fighter_id INTEGER NOT NULL UNIQUE REFERENCES fighters (fighter_id) ON DELETE CASCADE,
    wins       INTEGER NOT NULL DEFAULT 0 CHECK (wins >= 0),
    ko_wins    INTEGER NOT NULL DEFAULT 0 CHECK (ko_wins >= 0),
    losses     INTEGER NOT NULL DEFAULT 0 CHECK (losses >= 0),
    draws      INTEGER NOT NULL DEFAULT 0 CHECK (draws >= 0),
    CHECK (ko_wins <= wins)
)
"""

# One belt per weight class; fighter_id NULL means vacant.
_CHAMPION_SQL = """
CREATE TABLE IF NOT EXISTS champion (
    weight_class_id INTEGER PRIMARY KEY REFERENCES weight_classes (weight_class_id) ON DELETE CASCADE,
    fighter_id      INTEGER REFERENCES fighters (fighter_id)     -- NULL = the belt is vacant
)
"""

def _quoted(values) -> str:
    return ", ".join(f"'{v}'" for v in values)

# Every change of a belt's holder. weight_class_name is copied (and weight_class_id set to NULL) so the
# history survives the division being deleted. inferred = 1: the date was worked out at the upgrade to v19.
_BELT_HISTORY_SQL = f"""
CREATE TABLE IF NOT EXISTS belt_history (
    belt_event_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    weight_class_id   INTEGER REFERENCES weight_classes (weight_class_id) ON DELETE SET NULL,
    weight_class_name TEXT NOT NULL,
    fighter_id        INTEGER NOT NULL REFERENCES fighters (fighter_id),
    event             TEXT NOT NULL CHECK (event IN ({_quoted(BELT_EVENTS)})),
    reason            TEXT CHECK ((event = 'CROWNED' AND reason IS NULL)
                                  OR (event = 'VACATED' AND reason IS NOT NULL
                                      AND reason IN ({_quoted(VACATE_REASONS)}))),
    in_game_date      TEXT NOT NULL,
    real_date         TEXT NOT NULL,
    inferred          INTEGER NOT NULL DEFAULT 0 CHECK (inferred IN (0, 1))
)
"""
_BELT_HISTORY_INDEX = "CREATE INDEX IF NOT EXISTS idx_belt_history_class ON belt_history (weight_class_id, belt_event_id)"
# Version 20 (added by ALTER TABLE in new databases too, so both schemas match): the title bout behind a change.
_BELT_BOUT_SQL = "ALTER TABLE belt_history ADD COLUMN bout_id INTEGER REFERENCES bouts (bout_id)"
# Version 21 (ALTER TABLE in new databases too): the game clock a bout was played at. Every result recorded
# before v21 was played at the game's default, DOUBLE; a SIMULATED bout isn't played, so it stays NULL.
_CLOCK_SPEED_SQL = ("ALTER TABLE bout_results ADD COLUMN clock_speed TEXT "
                    f"CHECK (clock_speed IS NULL OR clock_speed IN ({_quoted(CLOCK_SPEEDS)}))")
_CLOCK_SPEED_BACKFILL_SQL = ("UPDATE bout_results SET clock_speed = 'DOUBLE' "
                             "WHERE recording_mode IN ('SPECTATE', 'TOTAL') AND clock_speed IS NULL")

# Stages: scheduled -> evented -> meta -> completed. Later stages will add their own data.
_BOUTS_SQL = """
CREATE TABLE IF NOT EXISTS bouts (
    bout_id                INTEGER PRIMARY KEY AUTOINCREMENT,
    status                 TEXT NOT NULL DEFAULT 'scheduled'
                           CHECK (status IN ('scheduled', 'evented', 'meta', 'completed')),
    weight_class_id        INTEGER NOT NULL REFERENCES weight_classes (weight_class_id),
    red_fighter_id         INTEGER NOT NULL REFERENCES fighters (fighter_id),
    blue_fighter_id        INTEGER NOT NULL REFERENCES fighters (fighter_id),
    bout_date              TEXT NOT NULL,               -- in-game date (a Saturday), ISO 8601
    scheduled_rounds       INTEGER NOT NULL CHECK (scheduled_rounds IN (3, 4, 6, 8, 10, 12)),
    is_championship        INTEGER NOT NULL DEFAULT 0 CHECK (is_championship IN (0, 1)),
    scheduled_in_game_date TEXT NOT NULL,               -- in-game date the bout was scheduled on
    scheduled_real_date    TEXT NOT NULL,               -- real-life date the row was added
    CHECK (red_fighter_id <> blue_fighter_id),
    CHECK (is_championship = 0 OR scheduled_rounds = 12)
)
"""
_BOUTS_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_bouts_date ON bouts (bout_date)",
    "CREATE INDEX IF NOT EXISTS idx_bouts_red ON bouts (red_fighter_id)",
    "CREATE INDEX IF NOT EXISTS idx_bouts_blue ON bouts (blue_fighter_id)",
)
_BOUTS_INDEXES_SQL = ";\n".join(_BOUTS_INDEXES)

# Append-only history: a new row (full snapshot) each time any career number changes.
# The statistic columns come from CAREER_STAT_FIELDS, so there is one list to maintain.
_CAREER_STAT_COLUMNS = ",\n".join(
    f"    {name} INTEGER NOT NULL DEFAULT 0 CHECK ({name} >= 0)" for name in CAREER_STAT_FIELDS
)
_CAREER_STATS_SQL = f"""
CREATE TABLE IF NOT EXISTS career_statistics (
    career_stat_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    fighter_id            INTEGER NOT NULL REFERENCES fighters (fighter_id) ON DELETE CASCADE,
{_CAREER_STAT_COLUMNS},
    recorded_in_game_date TEXT NOT NULL,                 -- in-game date this snapshot was added
    recorded_real_date    TEXT NOT NULL,                 -- real-life date this snapshot was added
    CHECK (punches_landed <= punches_thrown)
)
"""
_CAREER_STATS_INDEX = (
    "CREATE INDEX IF NOT EXISTS idx_career_statistics_fighter "
    "ON career_statistics (fighter_id, career_stat_id)"
)

# Append-only history of fighting tendencies (pre-fight data): one full snapshot per save.
# Each value is 0-100 between two labels (0 = all A, 100 = all B); the columns come from
# TENDENCY_FIELDS. No DEFAULT on purpose: 50 is "unknown", so every value must be given.
_TENDENCY_COLUMNS = ",\n".join(
    f"    {name} INTEGER NOT NULL CHECK ({name} BETWEEN {TENDENCY_MIN} AND {TENDENCY_MAX})"
    for name in TENDENCY_FIELDS
)
_TENDENCIES_SQL = f"""
CREATE TABLE IF NOT EXISTS tendencies (
    tendency_id           INTEGER PRIMARY KEY AUTOINCREMENT,
    fighter_id            INTEGER NOT NULL REFERENCES fighters (fighter_id) ON DELETE CASCADE,
{_TENDENCY_COLUMNS},
    recorded_in_game_date TEXT NOT NULL,                 -- in-game date this snapshot was added
    recorded_real_date    TEXT NOT NULL                  -- real-life date this snapshot was added
)
"""
_TENDENCIES_INDEX = (
    "CREATE INDEX IF NOT EXISTS idx_tendencies_fighter ON tendencies (fighter_id, tendency_id)"
)

# Append-only history of skills (pre-fight data): experience level and XP, and up to four signature
# traits (one per group, no gaps) each with its own level and XP. NULL trait = none from that group.
# The rules are generated from the constants in api/skills.py. The trait names are in a CHECK, like
# stances and styles: if the game adds a trait, the table needs a rebuild migration (see version 6).
def _skills_trait_sql(n: int, names: tuple[str, ...]) -> tuple[str, str]:
    """(column definitions, table rules) for trait group n."""
    t = f"trait_{n}"
    quoted = ", ".join("'" + name.replace("'", "''") + "'" for name in names)
    columns = (
        f"    {t:<13} TEXT CHECK ({t} IN ({quoted})),\n"
        f"    {t}_level INTEGER CHECK ({t}_level BETWEEN {MIN_TRAIT_LEVEL} AND {MAX_TRAIT_LEVEL}),\n"
        f"    {t}_xp    INTEGER CHECK ({t}_xp BETWEEN {MIN_TRAIT_XP} AND {MAX_TRAIT_XP}),"
    )
    rules = [
        f"    CHECK (({t} IS NULL) = ({t}_level IS NULL) AND ({t} IS NULL) = ({t}_xp IS NULL))",
        f"    CHECK ({t}_level IS NULL OR {t}_level < {MAX_TRAIT_LEVEL} OR {t}_xp = {MAX_TRAIT_XP})",
    ]
    if n > 1:
        rules.append(f"    CHECK ({t} IS NULL OR trait_{n - 1} IS NOT NULL)")
    return columns, ",\n".join(rules)


_SKILLS_TRAITS = [_skills_trait_sql(n, names) for n, names in enumerate(SIGNATURE_TRAIT_GROUPS.values(), start=1)]
_SKILLS_TRAIT_COLUMNS = "\n".join(columns for columns, _ in _SKILLS_TRAITS)
_SKILLS_TRAIT_RULES = ",\n".join(rules for _, rules in _SKILLS_TRAITS)
_SKILLS_SQL = f"""
CREATE TABLE IF NOT EXISTS skills (
    skill_id              INTEGER PRIMARY KEY AUTOINCREMENT,
    fighter_id            INTEGER NOT NULL REFERENCES fighters (fighter_id) ON DELETE CASCADE,
    level                 INTEGER NOT NULL CHECK (level BETWEEN {MIN_LEVEL} AND {MAX_LEVEL}),
    xp                    INTEGER NOT NULL CHECK (xp >= {MIN_XP}),
{_SKILLS_TRAIT_COLUMNS}
    recorded_in_game_date TEXT NOT NULL,                 -- in-game date this snapshot was added
    recorded_real_date    TEXT NOT NULL,                 -- real-life date this snapshot was added
    CHECK ((level < {MAX_LEVEL} AND xp <= {XP_STEP} * (level + 1)) OR (level = {MAX_LEVEL} AND xp = {xp_bar_length(MAX_LEVEL)})),
{_SKILLS_TRAIT_RULES}
)
"""
_SKILLS_INDEX = "CREATE INDEX IF NOT EXISTS idx_skills_fighter ON skills (fighter_id, skill_id)"

# Append-only history of physical and punch attributes (pre-fight data): 0.5 to 10.0 in steps of 0.5.
# REAL is exact for halves; the CHECK keeps every value on a half step. Columns come from ATTRIBUTE_FIELDS.
_ATTRIBUTE_COLUMNS = ",\n".join(
    f"    {name:<13} REAL NOT NULL CHECK ({name} BETWEEN {MIN_ATTRIBUTE} AND {MAX_ATTRIBUTE} "
    f"AND {name} / {ATTRIBUTE_STEP} = CAST({name} / {ATTRIBUTE_STEP} AS INTEGER))"
    for name in ATTRIBUTE_FIELDS
)
_ATTRIBUTES_SQL = f"""
CREATE TABLE IF NOT EXISTS attributes (
    attribute_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    fighter_id            INTEGER NOT NULL REFERENCES fighters (fighter_id) ON DELETE CASCADE,
{_ATTRIBUTE_COLUMNS},
    recorded_in_game_date TEXT NOT NULL,                 -- in-game date this snapshot was added
    recorded_real_date    TEXT NOT NULL                  -- real-life date this snapshot was added
)
"""
_ATTRIBUTES_INDEX = "CREATE INDEX IF NOT EXISTS idx_attributes_fighter ON attributes (fighter_id, attribute_id)"

# Pre-fight "tale of the tape" per bout and fighter: copied from the database when the pre-fight data is
# saved (record, weight, reach, age in months, rank in the bout division's latest ranking). Append-only.
# ranking_id has no foreign key on purpose: a ranking snapshot can be deleted to redo a month.
_PREFIGHT_PROFILES_SQL = """
CREATE TABLE IF NOT EXISTS prefight_profiles (
    profile_id            INTEGER PRIMARY KEY AUTOINCREMENT,
    bout_id               INTEGER NOT NULL REFERENCES bouts (bout_id) ON DELETE CASCADE,
    fighter_id            INTEGER NOT NULL REFERENCES fighters (fighter_id),
    wins                  INTEGER NOT NULL CHECK (wins >= 0),
    losses                INTEGER NOT NULL CHECK (losses >= 0),
    draws                 INTEGER NOT NULL CHECK (draws >= 0),
    ko_wins               INTEGER NOT NULL CHECK (ko_wins >= 0),
    weight_lbs            INTEGER NOT NULL,
    reach_in              INTEGER NOT NULL,
    age_months            INTEGER NOT NULL CHECK (age_months >= 0),   -- completed months at the in-game date
    rank                  INTEGER CHECK (rank BETWEEN 1 AND 10),       -- NULL = not ranked
    is_champion           INTEGER NOT NULL CHECK (is_champion IN (0, 1)),
    ranking_id            INTEGER,                                     -- the snapshot used; NULL = none existed
    recorded_in_game_date TEXT NOT NULL,
    recorded_real_date    TEXT NOT NULL,
    CHECK (ko_wins <= wins)
)
"""
_PREFIGHT_PROFILES_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_prefight_profiles_bout ON prefight_profiles (bout_id, fighter_id)",
    "CREATE INDEX IF NOT EXISTS idx_prefight_profiles_fighter ON prefight_profiles (fighter_id)",
)
_PREFIGHT_PROFILES_INDEXES_SQL = ";\n".join(_PREFIGHT_PROFILES_INDEXES)

# Which exact pre-fight rows a bout used, per fighter: the four per-fighter sections are reused from
# bout to bout while recent (amber), so this table is what ties a bout to its pre-fight data.
# One row per (bout, fighter); saving the bout again updates it. Deleting the bout deletes it.
_BOUT_PREFIGHT_SQL = """
CREATE TABLE IF NOT EXISTS bout_prefight (
    bout_prefight_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    bout_id               INTEGER NOT NULL REFERENCES bouts (bout_id) ON DELETE CASCADE,
    fighter_id            INTEGER NOT NULL REFERENCES fighters (fighter_id),
    profile_id            INTEGER NOT NULL REFERENCES prefight_profiles (profile_id),
    attribute_id          INTEGER NOT NULL REFERENCES attributes (attribute_id),
    skill_id              INTEGER NOT NULL REFERENCES skills (skill_id),
    tendency_id           INTEGER NOT NULL REFERENCES tendencies (tendency_id),
    career_stat_id        INTEGER NOT NULL REFERENCES career_statistics (career_stat_id),
    recorded_in_game_date TEXT NOT NULL,                 -- in-game date of the (latest) save
    recorded_real_date    TEXT NOT NULL,                 -- real-life date of the (latest) save
    UNIQUE (bout_id, fighter_id)
)
"""

# Migration only: link pre-fight data saved before version 16. For each (bout, fighter) with a saved
# profile, take the newest profile and, from each section, the newest row of that fighter recorded on or
# before that profile's in-game date (the rows in force when it was saved). Skipped if a section has none.
_BOUT_PREFIGHT_BACKFILL_SQL = """
INSERT INTO bout_prefight (bout_id, fighter_id, profile_id, attribute_id, skill_id, tendency_id, career_stat_id,
                           recorded_in_game_date, recorded_real_date)
SELECT * FROM (
    SELECT p.bout_id, p.fighter_id, p.profile_id,
           (SELECT MAX(attribute_id) FROM attributes x WHERE x.fighter_id = p.fighter_id AND x.recorded_in_game_date <= p.recorded_in_game_date) AS a,
           (SELECT MAX(skill_id) FROM skills x WHERE x.fighter_id = p.fighter_id AND x.recorded_in_game_date <= p.recorded_in_game_date) AS s,
           (SELECT MAX(tendency_id) FROM tendencies x WHERE x.fighter_id = p.fighter_id AND x.recorded_in_game_date <= p.recorded_in_game_date) AS t,
           (SELECT MAX(career_stat_id) FROM career_statistics x WHERE x.fighter_id = p.fighter_id AND x.recorded_in_game_date <= p.recorded_in_game_date) AS c,
           p.recorded_in_game_date, p.recorded_real_date
    FROM prefight_profiles p
    WHERE p.profile_id = (SELECT MAX(profile_id) FROM prefight_profiles q WHERE q.bout_id = p.bout_id AND q.fighter_id = p.fighter_id)
)
WHERE a IS NOT NULL AND s IS NOT NULL AND t IS NOT NULL AND c IS NOT NULL
"""

# Bout results (the `completed` stage). One result per bout; the other three tables hold whatever the
# recording mode captured: SPECTATE = per round, TOTAL = round NULL (totals), SIMULATED = nothing.
# All cascade with the bout. The rules are in api/results.py; the CHECKs repeat the simple ones.
_BOUT_RESULTS_SQL = f"""
CREATE TABLE IF NOT EXISTS bout_results (
    bout_id               INTEGER PRIMARY KEY REFERENCES bouts (bout_id) ON DELETE CASCADE,
    recording_mode        TEXT NOT NULL CHECK (recording_mode IN ('SPECTATE', 'TOTAL', 'SIMULATED')),
    winner_fighter_id     INTEGER REFERENCES fighters (fighter_id),          -- NULL = draw
    method                TEXT NOT NULL CHECK (method IN ('UD', 'SD', 'MD', 'KO', 'TKO', 'DRAW')),
    end_round             INTEGER NOT NULL CHECK (end_round >= 1),           -- last round fought
    stoppage_time_cs      INTEGER CHECK (stoppage_time_cs BETWEEN 0 AND {ROUND_LENGTH_CS}),  -- hundredths
    tko_reason            TEXT CHECK (tko_reason IN ('3 knockdown rule', 'referee stoppage', 'doctor stoppage')),
    recorded_in_game_date TEXT NOT NULL,
    recorded_real_date    TEXT NOT NULL,
    CHECK ((method = 'DRAW') = (winner_fighter_id IS NULL)),
    CHECK (stoppage_time_cs IS NULL OR method IN ('KO', 'TKO')),
    CHECK (tko_reason IS NULL OR method = 'TKO')
)
"""
_BOUT_SCORECARDS_SQL = """
CREATE TABLE IF NOT EXISTS bout_scorecards (
    scorecard_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    bout_id               INTEGER NOT NULL REFERENCES bout_results (bout_id) ON DELETE CASCADE,
    judge                 INTEGER NOT NULL CHECK (judge IN (1, 2, 3)),
    round                 INTEGER CHECK (round >= 1),                         -- NULL = the judge's totals
    red_score             INTEGER NOT NULL CHECK (red_score >= 0),
    blue_score            INTEGER NOT NULL CHECK (blue_score >= 0),
    CHECK (round IS NULL OR (red_score <= 10 AND blue_score <= 10))
)
"""
_PUNCH_COLUMNS = ",\n".join(
    f"    {name}_{kind:<6} INTEGER NOT NULL CHECK ({name}_{kind} >= 0)"
    for name in PUNCH_FIELDS for kind in ("landed", "thrown")
)
_PUNCH_RULES = ",\n".join(f"    CHECK ({name}_landed <= {name}_thrown)" for name in PUNCH_FIELDS)
_BOUT_PUNCH_STATS_SQL = f"""
CREATE TABLE IF NOT EXISTS bout_punch_stats (
    punch_stat_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    bout_id               INTEGER NOT NULL REFERENCES bout_results (bout_id) ON DELETE CASCADE,
    fighter_id            INTEGER NOT NULL REFERENCES fighters (fighter_id),
    round                 INTEGER CHECK (round >= 1),                         -- NULL = totals
{_PUNCH_COLUMNS},
    knockdowns            INTEGER NOT NULL CHECK (knockdowns >= 0),           -- times THIS fighter went down
{_PUNCH_RULES}
)
"""
_AFTERMATH_COLUMNS = ",\n".join(f"    {name}_change INTEGER NOT NULL" for name in AFTERMATH_TENDENCIES)
_BOUT_AFTERMATH_SQL = f"""
CREATE TABLE IF NOT EXISTS bout_aftermath (
    aftermath_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    bout_id               INTEGER NOT NULL REFERENCES bout_results (bout_id) ON DELETE CASCADE,
    fighter_id            INTEGER NOT NULL REFERENCES fighters (fighter_id),
    prize_money           INTEGER NOT NULL CHECK (prize_money BETWEEN 0 AND {MAX_PRIZE_MONEY}),
    fans                  INTEGER NOT NULL CHECK (fans >= 0),
    xp                    INTEGER NOT NULL CHECK (xp >= 0),
{_AFTERMATH_COLUMNS},
    UNIQUE (bout_id, fighter_id)
)
"""
_RESULT_INDEXES = (
    # one row per judge and round, and one totals row per judge (a NULL round escapes a plain UNIQUE)
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_scorecards_round ON bout_scorecards (bout_id, judge, round) WHERE round IS NOT NULL",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_scorecards_total ON bout_scorecards (bout_id, judge) WHERE round IS NULL",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_punch_stats_round ON bout_punch_stats (bout_id, fighter_id, round) WHERE round IS NOT NULL",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_punch_stats_total ON bout_punch_stats (bout_id, fighter_id) WHERE round IS NULL",
    "CREATE INDEX IF NOT EXISTS idx_bout_results_winner ON bout_results (winner_fighter_id)",
)
_RESULT_TABLES = (_BOUT_RESULTS_SQL, _BOUT_SCORECARDS_SQL, _BOUT_PUNCH_STATS_SQL, _BOUT_AFTERMATH_SQL)
_RESULTS_SQL = ";\n".join((*_RESULT_TABLES, *_RESULT_INDEXES))

# Version 18: draws are decisions too. Added with ALTER TABLE in BOTH a new database and the upgrade, so the
# stored table text is identical either way. NULL for wins, and for a draw saved before version 18 whose
# kind can't be worked out (a simulated draw has no scorecards).
_DRAW_TYPE_SQL = (
    "ALTER TABLE bout_results ADD COLUMN draw_type TEXT "
    "CHECK (draw_type IS NULL OR (method = 'DRAW' AND draw_type IN ('UD', 'SD', 'MD')))"
)
# Migration only: work out the kind of each earlier draw from its judges' totals (one card per judge):
# all three even = UD, one card each way + one even = SD, two even + one card = MD.
_DRAW_TYPE_BACKFILL_SQL = """
UPDATE bout_results SET draw_type = (
    SELECT CASE SUM(CASE WHEN t.red = t.blue THEN 1 ELSE 0 END) WHEN 3 THEN 'UD' WHEN 2 THEN 'MD' WHEN 1 THEN 'SD' END
    FROM (SELECT judge, SUM(red_score) AS red, SUM(blue_score) AS blue
          FROM bout_scorecards s WHERE s.bout_id = bout_results.bout_id GROUP BY judge) t
    HAVING COUNT(*) = 3
)
WHERE method = 'DRAW'
"""

# Monthly top-10 snapshots. weight_class_id is deliberately NOT a foreign key (and the name is
# copied): history must survive the division being deleted. add_weight_class never reuses an id
# that appears in any ranking table, so a deleted division's history can't be mistaken for a new one.
_RANKINGS_SQL = """
CREATE TABLE IF NOT EXISTS rankings (
    ranking_id            INTEGER PRIMARY KEY AUTOINCREMENT,
    weight_class_id       INTEGER NOT NULL,
    weight_class_name     TEXT NOT NULL,                -- the division's name when recorded
    game_year             INTEGER NOT NULL,
    game_month            INTEGER NOT NULL CHECK (game_month BETWEEN 1 AND 12),
    recorded_in_game_date TEXT NOT NULL,                -- the Monday/Friday it was recorded on
    recorded_real_date    TEXT NOT NULL,
    champion_fighter_id   INTEGER REFERENCES fighters (fighter_id),  -- division's belt holder then; NULL = vacant
    UNIQUE (weight_class_id, game_year, game_month)
)
"""
_RANKING_ENTRIES_SQL = """
CREATE TABLE IF NOT EXISTS ranking_entries (
    ranking_id INTEGER NOT NULL REFERENCES rankings (ranking_id) ON DELETE CASCADE,
    rank       INTEGER NOT NULL CHECK (rank BETWEEN 1 AND 10),
    fighter_id INTEGER NOT NULL REFERENCES fighters (fighter_id),
    wins       INTEGER NOT NULL CHECK (wins >= 0),      -- professional record when recorded
    ko_wins    INTEGER NOT NULL CHECK (ko_wins >= 0),
    losses     INTEGER NOT NULL CHECK (losses >= 0),
    draws      INTEGER NOT NULL CHECK (draws >= 0),
    PRIMARY KEY (ranking_id, rank),
    UNIQUE (ranking_id, fighter_id),
    CHECK (ko_wins <= wins)
)
"""
_RANKING_BELTS_SQL = """
CREATE TABLE IF NOT EXISTS ranking_entry_belts (
    ranking_id             INTEGER NOT NULL,
    fighter_id             INTEGER NOT NULL,
    belt_weight_class_id   INTEGER NOT NULL,            -- which division's belt (may differ from the ranking's)
    belt_weight_class_name TEXT NOT NULL,
    PRIMARY KEY (ranking_id, fighter_id, belt_weight_class_id),
    FOREIGN KEY (ranking_id, fighter_id) REFERENCES ranking_entries (ranking_id, fighter_id) ON DELETE CASCADE
)
"""
_RANKINGS_INDEX = (
    "CREATE INDEX IF NOT EXISTS idx_ranking_entries_fighter ON ranking_entries (fighter_id)"
)

# Pound-for-pound: one top-15 snapshot per game month, across all divisions. Each entry keeps the
# division the fighter was in at the time (id + name, no foreign key, so history survives deletion).
_P4P_SQL = """
CREATE TABLE IF NOT EXISTS p4p_rankings (
    p4p_ranking_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    game_year             INTEGER NOT NULL,
    game_month            INTEGER NOT NULL CHECK (game_month BETWEEN 1 AND 12),
    recorded_in_game_date TEXT NOT NULL,
    recorded_real_date    TEXT NOT NULL,
    UNIQUE (game_year, game_month)
)
"""
_P4P_ENTRIES_SQL = """
CREATE TABLE IF NOT EXISTS p4p_ranking_entries (
    p4p_ranking_id    INTEGER NOT NULL REFERENCES p4p_rankings (p4p_ranking_id) ON DELETE CASCADE,
    rank              INTEGER NOT NULL CHECK (rank BETWEEN 1 AND 15),
    fighter_id        INTEGER NOT NULL REFERENCES fighters (fighter_id),
    weight_class_id   INTEGER NOT NULL,                 -- the fighter's division when recorded
    weight_class_name TEXT NOT NULL,
    wins              INTEGER NOT NULL CHECK (wins >= 0),   -- professional record when recorded
    ko_wins           INTEGER NOT NULL CHECK (ko_wins >= 0),
    losses            INTEGER NOT NULL CHECK (losses >= 0),
    draws             INTEGER NOT NULL CHECK (draws >= 0),
    PRIMARY KEY (p4p_ranking_id, rank),
    UNIQUE (p4p_ranking_id, fighter_id),
    CHECK (ko_wins <= wins)
)
"""
_P4P_BELTS_SQL = """
CREATE TABLE IF NOT EXISTS p4p_entry_belts (
    p4p_ranking_id         INTEGER NOT NULL,
    fighter_id             INTEGER NOT NULL,
    belt_weight_class_id   INTEGER NOT NULL,
    belt_weight_class_name TEXT NOT NULL,
    PRIMARY KEY (p4p_ranking_id, fighter_id, belt_weight_class_id),
    FOREIGN KEY (p4p_ranking_id, fighter_id)
        REFERENCES p4p_ranking_entries (p4p_ranking_id, fighter_id) ON DELETE CASCADE
)
"""
_P4P_INDEX = "CREATE INDEX IF NOT EXISTS idx_p4p_entries_fighter ON p4p_ranking_entries (fighter_id)"

# Venues for boxing cards. Filled from data/arenas.csv at startup (see api/arenas.py); arena_id is
# the id used in that file, not an autoincrement, so cards can refer to it reliably.
_ARENAS_SQL = """
CREATE TABLE IF NOT EXISTS arenas (
    arena_id   INTEGER PRIMARY KEY,
    arena_name TEXT NOT NULL,
    country    TEXT NOT NULL REFERENCES countries (a2),
    city       TEXT NOT NULL,
    capacity   INTEGER NOT NULL CHECK (capacity > 0),
    founded    INTEGER NOT NULL CHECK (founded BETWEEN 1000 AND 2100)    -- year
)
"""
_ARENAS_INDEX = "CREATE INDEX IF NOT EXISTS idx_arenas_country ON arenas (country)"

# A boxing card: one event per in-game Saturday, at one arena. Its bouts are 'evented'.
_CARDS_SQL = """
CREATE TABLE IF NOT EXISTS cards (
    card_id              INTEGER PRIMARY KEY AUTOINCREMENT,
    card_date            TEXT NOT NULL UNIQUE,          -- the in-game Saturday
    headline             TEXT NOT NULL,                 -- e.g. 'Smith vs Jones 2', made from the main event
    slogan               TEXT,                          -- optional billing, e.g. 'Rumble in the Jungle'
    arena_id             INTEGER NOT NULL REFERENCES arenas (arena_id),
    created_in_game_date TEXT NOT NULL,
    created_real_date    TEXT NOT NULL
)
"""
_CARD_BOUTS_SQL = """
CREATE TABLE IF NOT EXISTS card_bouts (
    card_id       INTEGER NOT NULL REFERENCES cards (card_id) ON DELETE CASCADE,
    bout_id       INTEGER NOT NULL UNIQUE REFERENCES bouts (bout_id),   -- a bout is on at most one card
    category      TEXT NOT NULL CHECK (category IN ('MAIN', 'COMAIN', 'UNDERCARD', 'PRELIMINARY')),
    card_position INTEGER NOT NULL CHECK (card_position >= 1),          -- running order, 1 = main event
    PRIMARY KEY (card_id, bout_id),
    UNIQUE (card_id, card_position)
)
"""
_CARD_INDEXES = (
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_card_one_main ON card_bouts (card_id) WHERE category = 'MAIN'",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_card_one_comain ON card_bouts (card_id) WHERE category = 'COMAIN'",
)
_CARD_INDEXES_SQL = ";\n".join(_CARD_INDEXES)

# Gyms train and promote fighters; each of the three ratings runs 0-10 (how good the gym is at it).
_GYMS_SQL = """
CREATE TABLE IF NOT EXISTS gyms (
    gym_id             INTEGER PRIMARY KEY AUTOINCREMENT,
    gym_name           TEXT NOT NULL UNIQUE,
    country            TEXT NOT NULL REFERENCES countries (a2),
    strength           TEXT NOT NULL CHECK (strength IN
                       ('Jab', 'Cross', 'Lead Hook', 'Rear Hook', 'Lead Uppercut', 'Rear Uppercut')),
    training_coach     INTEGER NOT NULL CHECK (training_coach BETWEEN 0 AND 10),
    conditioning_coach INTEGER NOT NULL CHECK (conditioning_coach BETWEEN 0 AND 10),
    fight_promoter     INTEGER NOT NULL CHECK (fight_promoter BETWEEN 0 AND 10)
)
"""
# A fighter's contract with a gym, separate from signing with the promotion. Kept as history:
# ending one early only fills in the terminated_* columns. 'Active' is worked out from the dates.
_CONTRACTS_SQL = """
CREATE TABLE IF NOT EXISTS contracts (
    contract_id             INTEGER PRIMARY KEY AUTOINCREMENT,
    fighter_id              INTEGER NOT NULL REFERENCES fighters (fighter_id),
    gym_id                  INTEGER NOT NULL REFERENCES gyms (gym_id),
    signed_in_game_date     TEXT NOT NULL,
    signed_real_date        TEXT NOT NULL,
    expires_in_game_date    TEXT NOT NULL,
    terminated_in_game_date TEXT,                    -- set when the fighter ends it early
    terminated_real_date    TEXT,
    CHECK (expires_in_game_date > signed_in_game_date),
    CHECK ((terminated_in_game_date IS NULL) = (terminated_real_date IS NULL)),
    CHECK (terminated_in_game_date IS NULL OR
           (terminated_in_game_date >= signed_in_game_date AND terminated_in_game_date <= expires_in_game_date))
)
"""
_CONTRACT_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_contracts_fighter ON contracts (fighter_id)",
    "CREATE INDEX IF NOT EXISTS idx_contracts_gym ON contracts (gym_id)",
)
_CONTRACT_INDEXES_SQL = ";\n".join(_CONTRACT_INDEXES)

# Full, current schema: used only for brand-new databases.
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
    {_RETIRED_IN_GAME_COLUMN},
    {_RETIRED_REAL_COLUMN},
    CHECK ((nickname IS NULL) = (nickname_placement IS NULL)),
    UNIQUE (first_name, last_name, birthdate)
);

-- One professional record per fighter (UNIQUE makes it one-to-one).
{_RECORDS_SQL};

{_CHAMPION_SQL};

{_BOUTS_SQL};

{_BOUTS_INDEXES_SQL};

{_CAREER_STATS_SQL};

{_CAREER_STATS_INDEX};

{_RANKINGS_SQL};

{_RANKING_ENTRIES_SQL};

{_RANKING_BELTS_SQL};

{_RANKINGS_INDEX};

{_P4P_SQL};

{_P4P_ENTRIES_SQL};

{_P4P_BELTS_SQL};

{_P4P_INDEX};

{_ARENAS_SQL};

{_ARENAS_INDEX};

{_CARDS_SQL};

{_CARD_BOUTS_SQL};

{_CARD_INDEXES_SQL};

{_GYMS_SQL};

{_CONTRACTS_SQL};

{_CONTRACT_INDEXES_SQL};

{_TENDENCIES_SQL};

{_TENDENCIES_INDEX};

{_SKILLS_SQL};

{_SKILLS_INDEX};

{_ATTRIBUTES_SQL};

{_ATTRIBUTES_INDEX};

{_PREFIGHT_PROFILES_SQL};

{_PREFIGHT_PROFILES_INDEXES_SQL};

{_BOUT_PREFIGHT_SQL};

{_RESULTS_SQL};

{_DRAW_TYPE_SQL};

{_BELT_HISTORY_SQL};

{_BELT_HISTORY_INDEX};

{_BELT_BOUT_SQL};

{_CLOCK_SPEED_SQL};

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
    """Open a connection; commit on success, roll back on error, always close."""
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


def _add_punches_check(conn: sqlite3.Connection) -> None:
    """SQLite can't add a table-level CHECK in place, so rebuild career_statistics with it."""
    bad = conn.execute(
        "SELECT COUNT(*) FROM career_statistics WHERE punches_landed > punches_thrown"
    ).fetchone()[0]
    if bad:
        raise RuntimeError(
            f"{bad} career_statistics row(s) have punches_landed > punches_thrown. "
            "Correct them before this upgrade can add the rule."
        )
    columns = ", ".join(("career_stat_id", "fighter_id", *CAREER_STAT_FIELDS,
                         "recorded_in_game_date", "recorded_real_date"))
    conn.execute("ALTER TABLE career_statistics RENAME TO career_statistics_old")
    conn.execute(_CAREER_STATS_SQL)
    conn.execute(f"INSERT INTO career_statistics ({columns}) SELECT {columns} FROM career_statistics_old")
    conn.execute("DROP TABLE career_statistics_old")  # also drops its index
    conn.execute(_CAREER_STATS_INDEX)


def _migrate(conn: sqlite3.Connection, version: int) -> None:
    """Upgrade an existing database, one version step at a time, in one transaction."""
    conn.execute("BEGIN")  # all steps commit together or not at all
    if version < 2:
        conn.execute(_RECORDS_SQL)
        # Fighters signed before records existed get an all-zero record.
        conn.execute("INSERT INTO records (fighter_id) SELECT fighter_id FROM fighters")
    if version < 3:
        # Existing fighters get NULL in both columns, i.e. they are all active.
        conn.execute(f"ALTER TABLE fighters ADD COLUMN {_RETIRED_IN_GAME_COLUMN}")
        conn.execute(f"ALTER TABLE fighters ADD COLUMN {_RETIRED_REAL_COLUMN}")
    if version < 4:
        conn.execute(_CHAMPION_SQL)
        conn.execute(_BOUTS_SQL)
        for statement in _BOUTS_INDEXES:
            conn.execute(statement)
    if version < 5:
        # Deliberately no backfill: fighters signed before this table existed have no rows,
        # and get their first snapshot the first time their statistics are recorded.
        conn.execute(_CAREER_STATS_SQL)
        conn.execute(_CAREER_STATS_INDEX)
    if version == 5:
        _add_punches_check(conn)  # (older versions just created the table with the rule above)
    if version < 7:
        conn.execute(_RANKINGS_SQL)
        conn.execute(_RANKING_ENTRIES_SQL)
        conn.execute(_RANKING_BELTS_SQL)
        conn.execute(_RANKINGS_INDEX)
    if version < 8:
        conn.execute(_P4P_SQL)
        conn.execute(_P4P_ENTRIES_SQL)
        conn.execute(_P4P_BELTS_SQL)
        conn.execute(_P4P_INDEX)
    if version < 9:
        conn.execute(_ARENAS_SQL)   # filled from arenas.csv right after startup
        conn.execute(_ARENAS_INDEX)
    if version < 10:
        conn.execute(_CARDS_SQL)
        conn.execute(_CARD_BOUTS_SQL)
        for statement in _CARD_INDEXES:
            conn.execute(statement)
    if version < 11:
        conn.execute(_GYMS_SQL)
        conn.execute(_CONTRACTS_SQL)
        for statement in _CONTRACT_INDEXES:
            conn.execute(statement)
    if version < 12:
        # No backfill: a fighter's first tendencies snapshot is entered on the pre-fight tab.
        conn.execute(_TENDENCIES_SQL)
        conn.execute(_TENDENCIES_INDEX)
    if version < 13:
        # No backfill: a fighter's first skills snapshot is entered on the pre-fight tab.
        conn.execute(_SKILLS_SQL)
        conn.execute(_SKILLS_INDEX)
    if version < 14:
        # No backfill: a fighter's first attributes snapshot is entered on the pre-fight tab.
        conn.execute(_ATTRIBUTES_SQL)
        conn.execute(_ATTRIBUTES_INDEX)
    if version < 15:
        # No backfill: profiles are written when a bout's pre-fight data is saved.
        conn.execute(_PREFIGHT_PROFILES_SQL)
        for statement in _PREFIGHT_PROFILES_INDEXES:
            conn.execute(statement)
    if version < 16:
        conn.execute(_BOUT_PREFIGHT_SQL)
        conn.execute(_BOUT_PREFIGHT_BACKFILL_SQL)   # pre-fight data saved with version 15, if any
    if version < 17:
        # No backfill: results start with this version (no bout has been completed before).
        for statement in (*_RESULT_TABLES, *_RESULT_INDEXES):
            conn.execute(statement)
    if version < 18:
        conn.execute(_DRAW_TYPE_SQL)
        conn.execute(_DRAW_TYPE_BACKFILL_SQL)    # earlier draws: their kind from the cards, if they have cards
    if version < 19:
        conn.execute(_BELT_HISTORY_SQL)
        conn.execute(_BELT_HISTORY_INDEX)
        _backfill_belt_history(conn)
    if version < 20:
        if "bout_id" not in {row[1] for row in conn.execute("PRAGMA table_info(belt_history)")}:
            conn.execute(_BELT_BOUT_SQL)          # (skipped only when a test fakes an older version number)
        _crown_past_title_winners(conn)
    if version < 21:
        if "clock_speed" not in {row[1] for row in conn.execute("PRAGMA table_info(bout_results)")}:
            conn.execute(_CLOCK_SPEED_SQL)        # (skipped only when a test fakes an older version number)
        conn.execute(_CLOCK_SPEED_BACKFILL_SQL)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def _backfill_belt_history(conn: sqlite3.Connection) -> None:
    """Version 19: one inferred CROWNED row per current champion. Their reign is taken to start at the first
    of the newest unbroken run of monthly ranking snapshots naming them champion (that snapshot's dates);
    with no such snapshot, at the in-game date of the upgrade. Nothing earlier is known, so nothing else is added."""
    holders = conn.execute(
        "SELECT c.weight_class_id, c.fighter_id, w.name FROM champion c "
        "JOIN weight_classes w ON w.weight_class_id = c.weight_class_id WHERE c.fighter_id IS NOT NULL"
    ).fetchall()
    game_row = conn.execute("SELECT in_game_date FROM game_state").fetchone()
    fallback = (game_row[0] if game_row else date.today().isoformat(), date.today().isoformat())
    for weight_class_id, fighter_id, name in holders:
        start = None
        for snapshot in conn.execute(
            "SELECT champion_fighter_id, recorded_in_game_date, recorded_real_date FROM rankings "
            "WHERE weight_class_id = ? ORDER BY game_year DESC, game_month DESC", (weight_class_id,)
        ):
            if snapshot[0] != fighter_id:
                break
            start = (snapshot[1], snapshot[2])
        in_game, real = start or fallback
        conn.execute(
            "INSERT INTO belt_history (weight_class_id, weight_class_name, fighter_id, event, reason, "
            "in_game_date, real_date, inferred) VALUES (?, ?, ?, 'CROWNED', NULL, ?, ?, 1)",
            (weight_class_id, name, fighter_id, in_game, real),
        )


def _crown_past_title_winners(conn: sqlite3.Connection) -> None:
    """Version 20: before v20 a title bout's result didn't crown its winner, so a belt won in the ring could still
    be vacant. For each division whose belt is VACANT and which has NO belt history yet (so nothing set by hand is
    overridden), replay its completed title bouts in date order: each winner other than the holder is CROWNED
    (the holder they beat VACATED, REPLACED), linked to the bout and dated the bout day (real date: when the result
    was saved); a draw changes nothing. The last winner becomes champion, unless they have retired since: then
    their reign ends VACATED (RETIRED) on their retirement date and the belt stays vacant. Only adds rows."""
    divisions = conn.execute(
        "SELECT c.weight_class_id, w.name FROM champion c JOIN weight_classes w ON w.weight_class_id = c.weight_class_id "
        "WHERE c.fighter_id IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM belt_history h WHERE h.weight_class_id = c.weight_class_id)"
    ).fetchall()

    def log(weight_class_id, name, fighter_id, event, reason, in_game, real, bout_id):
        conn.execute(
            "INSERT INTO belt_history (weight_class_id, weight_class_name, fighter_id, event, reason, in_game_date, "
            "real_date, inferred, bout_id) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)",
            (weight_class_id, name, fighter_id, event, reason, in_game, real, bout_id),
        )

    for weight_class_id, name in divisions:
        holder = None
        for bout_id, bout_date, winner, real in conn.execute(
            "SELECT b.bout_id, b.bout_date, r.winner_fighter_id, r.recorded_real_date FROM bouts b "
            "JOIN bout_results r ON r.bout_id = b.bout_id WHERE b.weight_class_id = ? AND b.is_championship = 1 "
            "ORDER BY b.bout_date, b.bout_id", (weight_class_id,)
        ).fetchall():
            if winner is None or winner == holder:
                continue                                    # a draw, or a defence: no change
            if holder is not None:
                log(weight_class_id, name, holder, "VACATED", "REPLACED", bout_date, real, bout_id)
            log(weight_class_id, name, winner, "CROWNED", None, bout_date, real, bout_id)
            holder = winner
        if holder is None:
            continue
        retired = conn.execute(
            "SELECT retired_in_game_date, retired_real_date FROM fighters WHERE fighter_id = ?", (holder,)
        ).fetchone()
        if retired[0] is not None:
            log(weight_class_id, name, holder, "VACATED", "RETIRED", retired[0], retired[1], None)
        else:
            conn.execute("UPDATE champion SET fighter_id = ? WHERE weight_class_id = ?", (holder, weight_class_id))


def _check_columns(conn: sqlite3.Connection) -> None:
    """Fail loudly if a pre-fight field list gained a field that its table does not have yet."""
    for table, wanted in (
        ("career_statistics", CAREER_STAT_FIELDS),
        ("tendencies", TENDENCY_FIELDS),
        ("skills", SKILL_COLUMNS),
        ("attributes", ATTRIBUTE_FIELDS),
    ):
        existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        missing = [name for name in wanted if name not in existing]
        if missing:
            raise RuntimeError(
                f"{table} is missing column(s) {', '.join(missing)}. "
                "A new field needs a migration step in api/database.py."
            )


def initialize(db_path: Path) -> None:
    """Create the .db file, schema and seed rows if they do not exist yet."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with connection(db_path) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError(
                f"{db_path.name} has schema version {version}, newer than this "
                f"code understands ({SCHEMA_VERSION})."
            )
        if version == 0:
            conn.executescript(SCHEMA)  # brand-new database
        elif version < SCHEMA_VERSION:
            _migrate(conn, version)

        _check_columns(conn)

        if conn.execute("SELECT COUNT(*) FROM weight_classes").fetchone()[0] == 0:
            conn.executemany(
                "INSERT INTO weight_classes (name, max_weight_lbs) VALUES (?, ?)",
                DEFAULT_WEIGHT_CLASSES,
            )
        # Every weight class has a belt; new ones start vacant (also repairs any that are missing).
        conn.execute("INSERT OR IGNORE INTO champion (weight_class_id) SELECT weight_class_id FROM weight_classes")
        # Placeholder (a valid in-game date near today) until the user sets the real one in Settings.
        conn.execute(
            "INSERT OR IGNORE INTO game_state (id, in_game_date) VALUES (1, ?)",
            (snap_forward(date.today()).isoformat(),),
        )
