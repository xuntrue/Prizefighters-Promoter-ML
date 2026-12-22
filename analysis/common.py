"""Shared helpers for the analysis scripts: a read-only connection, the common queries, and plain-text printing.

The analysis only ever reads. The database is opened read-only (SQLite refuses any write), so running an
analysis can never change your data. Printing lives in analysis/formatter.py.
"""

from __future__ import annotations
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import sqlite3
import statistics

from api import database
from api.PrizeFighterAPI import PUNCH_FIELDS, age_years_months

# --------------------------------------------------------------------------- #
# Connection
# --------------------------------------------------------------------------- #
def connect(db_path: Path | str | None = None) -> sqlite3.Connection:
    """Open the tracker's database read-only (default: data/prizefighters.db)."""
    path = Path(db_path) if db_path else database.DATA_DIR / database.DB_FILENAME
    if not path.exists():
        raise FileNotFoundError(f"No database at {path}. Run the tracker once to create it.")
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version != database.SCHEMA_VERSION:
        conn.close()
        raise RuntimeError(
            f"The database is at schema version {version}; the analysis expects {database.SCHEMA_VERSION}. "
            "Open the tracker once (it upgrades the database), then run the analysis again."
        )
    return conn


def counted(values, order: list | None = None) -> dict[str, int]:
    """Counts of values, ready for formatter.histogram: in `order` if given (then anything else), else most common first."""
    counts = Counter(values)
    if order is not None:
        return {k: counts[k] for k in order if counts[k]} | {k: n for k, n in counts.most_common() if k not in order}
    return dict(counts.most_common())


# --------------------------------------------------------------------------- #
# Numbers
# --------------------------------------------------------------------------- #
def pct(part: float, whole: float) -> str:
    return f"{100 * part / whole:.1f}%" if whole else "-"


def describe(values: list[float]) -> dict:
    """n, mean, median, sd, min, max (None for an empty list)."""
    if not values:
        return {"n": 0, "mean": None, "median": None, "sd": None, "min": None, "max": None}
    return {
        "n": len(values),
        "mean": statistics.fmean(values),
        "median": float(statistics.median(values)),
        "sd": statistics.stdev(values) if len(values) > 1 else 0.0,
        "min": min(values),
        "max": max(values),
    }


def describe_row(label: str, values: list[float]) -> list:
    d = describe(values)
    return [label, d["n"], d["mean"], d["median"], d["sd"], d["min"], d["max"]]


DESCRIBE_HEADERS = ["", "n", "mean", "median", "sd", "min", "max"]


def edge(pairs: list[tuple[float, float]]) -> tuple[int, int, int]:
    """For (winner's value, loser's value) pairs: how often the higher value won, the lower won, and ties."""
    higher = sum(1 for w, l in pairs if w > l)
    lower = sum(1 for w, l in pairs if w < l)
    return higher, lower, len(pairs) - higher - lower


def edge_row(label: str, pairs: list[tuple[float, float]]) -> list:
    """Table row: label, bouts, higher won, lower won, ties, higher-won rate (ties left out), mean winner-loser gap."""
    higher, lower, ties = edge(pairs)
    gap = statistics.fmean(w - l for w, l in pairs) if pairs else None
    return [label, len(pairs), higher, lower, ties, pct(higher, higher + lower), gap]


EDGE_HEADERS = ["", "bouts", "higher won", "lower won", "tied", "higher won %", "avg gap (W-L)"]


# --------------------------------------------------------------------------- #
# Common lookups
# --------------------------------------------------------------------------- #
def in_game_date(conn: sqlite3.Connection) -> date:
    return date.fromisoformat(conn.execute("SELECT in_game_date FROM game_state").fetchone()[0])


def fighter_names(conn: sqlite3.Connection) -> dict[int, str]:
    return {r["fighter_id"]: f"{r['first_name']} {r['last_name']}"
            for r in conn.execute("SELECT fighter_id, first_name, last_name FROM fighters")}


def weight_classes(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Lightest first; the open-ended (no limit) class last."""
    return conn.execute(
        "SELECT * FROM weight_classes ORDER BY max_weight_lbs IS NULL, max_weight_lbs"
    ).fetchall()


def age_years(birthdate: str, on: date) -> float:
    years, months = age_years_months(date.fromisoformat(birthdate), on)
    return years + months / 12


def month_label(year: int, month: int) -> str:
    return date(year, month, 1).strftime("%b %Y")


def completed_bouts(conn: sqlite3.Connection) -> list[dict]:
    """Every bout with a recorded result, oldest first, with both fighters' fixed details.

    Keys: bout_id, bout_date, division, weight_class_id, rounds, title, mode, clock_speed (NORMAL / DOUBLE;
    None for SIMULATED), method, draw_type, end_round,
    stoppage_time_cs, tko_reason, winner, loser (None for a draw), red, blue, and per corner
    red_/blue_ + style, stance, reach, birthdate, country.
    """
    rows = conn.execute(
        """
        SELECT b.bout_id, b.bout_date, b.weight_class_id, w.name AS division, b.scheduled_rounds AS rounds,
               b.is_championship AS title, b.red_fighter_id AS red, b.blue_fighter_id AS blue,
               r.recording_mode AS mode, r.method, r.draw_type, r.end_round, r.stoppage_time_cs, r.tko_reason,
               r.clock_speed,
               r.winner_fighter_id AS winner,
               fr.style AS red_style, fr.stance AS red_stance, fr.reach_in AS red_reach,
               fr.birthdate AS red_birthdate, fr.country AS red_country,
               fb.style AS blue_style, fb.stance AS blue_stance, fb.reach_in AS blue_reach,
               fb.birthdate AS blue_birthdate, fb.country AS blue_country
        FROM bout_results r
        JOIN bouts b ON b.bout_id = r.bout_id
        JOIN weight_classes w ON w.weight_class_id = b.weight_class_id
        JOIN fighters fr ON fr.fighter_id = b.red_fighter_id
        JOIN fighters fb ON fb.fighter_id = b.blue_fighter_id
        ORDER BY b.bout_date, b.bout_id
        """
    ).fetchall()
    out = []
    for row in rows:
        bout = dict(row)
        bout["title"] = bool(bout["title"])
        winner = bout["winner"]
        bout["loser"] = None if winner is None else (bout["blue"] if winner == bout["red"] else bout["red"])
        out.append(bout)
    return out


def side(bout: dict, fighter_id: int) -> str:
    """'red' or 'blue' for a fighter in a bout dict."""
    return "red" if fighter_id == bout["red"] else "blue"


def punch_totals(conn: sqlite3.Connection) -> dict[tuple[int, int], dict]:
    """(bout_id, fighter_id) -> whole-bout punch counts and knockdowns.

    TOTAL mode stores one totals row (round NULL); SPECTATE stores one row per round, summed here.
    Keys: '<field>_landed', '<field>_thrown' for every punch field, 'knockdowns', 'rounds' (rows summed; 0 = totals).
    """
    columns = [f"{name}_{kind}" for name in PUNCH_FIELDS for kind in ("landed", "thrown")] + ["knockdowns"]
    totals: dict[tuple[int, int], dict] = {}
    by_round: dict[tuple[int, int], dict] = defaultdict(lambda: dict.fromkeys(columns, 0) | {"rounds": 0})
    for row in conn.execute(f"SELECT bout_id, fighter_id, round, {', '.join(columns)} FROM bout_punch_stats"):
        key = (row["bout_id"], row["fighter_id"])
        if row["round"] is None:
            totals[key] = {c: row[c] for c in columns} | {"rounds": 0}
        else:
            acc = by_round[key]
            for c in columns:
                acc[c] += row[c]
            acc["rounds"] += 1
    for key, acc in by_round.items():
        totals.setdefault(key, acc)
    return totals


def prefight_sides(conn: sqlite3.Connection) -> dict[tuple[int, int], dict]:
    """(bout_id, fighter_id) -> the pre-fight sheet linked to that bout: profile, attributes, skills,
    tendencies and career statistics, flattened into one dict (column names are unique across them)."""
    rows = conn.execute(
        """
        SELECT bp.bout_id, bp.fighter_id,
               p.wins, p.losses, p.draws, p.ko_wins, p.weight_lbs, p.reach_in, p.age_months, p.rank, p.is_champion,
               a.strength, a.speed, a.stamina, a.endurance, a.chin, a.jab, a.cross, a.lead_hook, a.rear_hook,
               a.lead_uppercut, a.rear_uppercut,
               s.level, s.xp, s.trait_1, s.trait_1_level, s.trait_2, s.trait_2_level,
               s.trait_3, s.trait_3_level, s.trait_4, s.trait_4_level,
               t.body_head, t.single_combinations, t.speed_power, t.inside_outside, t.block_dodge,
               t.counter_aggressive_first_half, t.cautious_reckless_first_half,
               t.counter_aggressive_second_half, t.cautious_reckless_second_half,
               c.punches_thrown, c.punches_landed, c.punches_taken, c.knockdowns AS career_knockdowns,
               c.times_knocked_down, c.titles_won, c.titles_defended, c.total_fans
        FROM bout_prefight bp
        JOIN prefight_profiles p ON p.profile_id = bp.profile_id
        JOIN attributes a ON a.attribute_id = bp.attribute_id
        JOIN skills s ON s.skill_id = bp.skill_id
        JOIN tendencies t ON t.tendency_id = bp.tendency_id
        JOIN career_statistics c ON c.career_stat_id = bp.career_stat_id
        """
    ).fetchall()
    return {(r["bout_id"], r["fighter_id"]): dict(r) for r in rows}


def winner_loser_pairs(bouts: list[dict], value) -> list[tuple[float, float]]:
    """(winner's value, loser's value) for every decided bout where `value(bout, fighter_id)` is not None."""
    pairs = []
    for bout in bouts:
        if bout["winner"] is None:
            continue
        w, l = value(bout, bout["winner"]), value(bout, bout["loser"])
        if w is not None and l is not None:
            pairs.append((w, l))
    return pairs
