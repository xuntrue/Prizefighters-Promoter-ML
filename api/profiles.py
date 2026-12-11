"""Pre-fight profile: the "tale of the tape" of one fighter for one bout.

Nothing here is typed in: every value is read from the database at the moment the pre-fight data is
saved, and stored so the dataset says what was true before THAT bout (records, weight and ranks change):

* the professional record (wins, losses, draws, KO wins);
* weight (lbs) and reach (in);
* age in completed months at the current in-game date (display it with format_age);
* the rank in the bout's division, from that division's LATEST monthly ranking snapshot
  (rank 1-10, or None if not ranked), and whether the fighter is that snapshot's champion.
  Belts change hands at most once a month, so the latest snapshot is trusted to be current.

Profiles are kept per bout and per fighter as an append-only history.

Indicator (the same idea as the other sections, but there is nothing to fill in):
* red:   the fighter has no professional record row, or isn't in this bout;
* amber: a profile for this bout was already saved and nothing has changed since;
* green: anything else (a profile will be saved).
"""

from __future__ import annotations
from dataclasses import astuple, dataclass, fields
from datetime import date

import sqlite3

from .fighters import age_years_months


@dataclass(frozen=True)
class FighterProfile:
    """What the tale of the tape shows for one fighter before one bout."""

    wins: int
    losses: int
    draws: int
    ko_wins: int
    weight_lbs: int
    reach_in: int
    age_months: int
    rank: int | None            # 1-10 in the bout division's latest ranking; None = not ranked
    is_champion: bool           # the champion in that ranking snapshot
    ranking_id: int | None      # which snapshot the rank came from (None = the division has none)

    @property
    def is_debut(self) -> bool:
        """No professional fights yet (0-0, 0 KO)."""
        return self.wins == self.losses == self.draws == 0


PROFILE_FIELDS = tuple(f.name for f in fields(FighterProfile))


def format_age(age_months: int) -> str:
    """27 years, 3 months."""
    years, months = divmod(age_months, 12)
    return f"{years} year{'s' if years != 1 else ''}, {months} month{'s' if months != 1 else ''}"


def _bout(conn: sqlite3.Connection, bout_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT bout_id, weight_class_id, red_fighter_id, blue_fighter_id FROM bouts WHERE bout_id = ?", (bout_id,)
    ).fetchone()


def current_profile(conn: sqlite3.Connection, bout_id: int, fighter_id: int, today: date) -> tuple[FighterProfile | None, list[str]]:
    """Read the profile as it stands now: (profile, problems). The profile is None if it can't be built."""
    bout = _bout(conn, bout_id)
    if bout is None:
        return None, [f"Bout #{bout_id} does not exist."]
    if fighter_id not in (bout["red_fighter_id"], bout["blue_fighter_id"]):
        return None, [f"Fighter #{fighter_id} is not in bout #{bout_id}."]
    fighter = conn.execute(
        """
        SELECT f.birthdate, f.weight_lbs, f.reach_in, r.wins, r.losses, r.draws, r.ko_wins
        FROM fighters f LEFT JOIN records r ON r.fighter_id = f.fighter_id
        WHERE f.fighter_id = ?
        """,
        (fighter_id,),
    ).fetchone()
    if fighter is None:
        return None, [f"Fighter #{fighter_id} does not exist."]
    if fighter["wins"] is None:
        return None, ["This fighter has no professional record. Add one in Edit Fighters."]

    years, months = age_years_months(date.fromisoformat(fighter["birthdate"]), today)
    ranking = conn.execute(
        "SELECT ranking_id, champion_fighter_id FROM rankings WHERE weight_class_id = ? "
        "ORDER BY game_year DESC, game_month DESC LIMIT 1",
        (bout["weight_class_id"],),
    ).fetchone()
    rank = None
    if ranking is not None:
        entry = conn.execute(
            "SELECT rank FROM ranking_entries WHERE ranking_id = ? AND fighter_id = ?",
            (ranking["ranking_id"], fighter_id),
        ).fetchone()
        rank = entry["rank"] if entry else None
    profile = FighterProfile(
        wins=fighter["wins"], losses=fighter["losses"], draws=fighter["draws"], ko_wins=fighter["ko_wins"],
        weight_lbs=fighter["weight_lbs"], reach_in=fighter["reach_in"], age_months=years * 12 + months,
        rank=rank,
        is_champion=ranking is not None and ranking["champion_fighter_id"] == fighter_id,
        ranking_id=ranking["ranking_id"] if ranking else None,
    )
    return profile, []


def _row_to_profile(row: sqlite3.Row) -> FighterProfile:
    return FighterProfile(**{name: row[name] for name in PROFILE_FIELDS} | {"is_champion": bool(row["is_champion"])})


def _saved_row(conn: sqlite3.Connection, bout_id: int, fighter_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM prefight_profiles WHERE bout_id = ? AND fighter_id = ? ORDER BY profile_id DESC LIMIT 1",
        (bout_id, fighter_id),
    ).fetchone()


# --------------------------------------------------------------------------- #
# Pre-fight data
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ProfileBaseline:
    """The profile as read now, and what (if anything) was already saved for this bout."""

    bout_id: int
    fighter_id: int
    current: FighterProfile | None      # None if it can't be built (see problems)
    problems: tuple[str, ...]
    saved: FighterProfile | None        # the newest profile saved for this bout and fighter, if any
    saved_on: str | None                # its in-game date
    division_label: str                 # where the rank comes from, e.g. "Welterweight, January 1990"


def prefight_baseline(conn: sqlite3.Connection, bout_id: int, fighter_id: int, today: date) -> ProfileBaseline:
    current, problems = current_profile(conn, bout_id, fighter_id, today)
    row = _saved_row(conn, bout_id, fighter_id)
    label = ""
    if current is not None and current.ranking_id is not None:
        r = conn.execute(
            "SELECT weight_class_name, game_year, game_month FROM rankings WHERE ranking_id = ?", (current.ranking_id,)
        ).fetchone()
        label = f"{r['weight_class_name']} rankings, {date(r['game_year'], r['game_month'], 1).strftime('%B %Y')}"
    elif current is not None:
        label = "No rankings recorded for this division yet"
    return ProfileBaseline(
        bout_id, fighter_id, current, tuple(problems),
        _row_to_profile(row) if row else None, row["recorded_in_game_date"] if row else None, label,
    )


def evaluate_update(baseline: ProfileBaseline) -> dict:
    """The indicator for the Profile section: {'state': 'red'|'amber'|'green', 'reason': ...} (rules above)."""
    if baseline.current is None:
        return {"state": "red", "reason": " ".join(baseline.problems)}
    if baseline.saved == baseline.current:
        return {"state": "amber", "reason": f"Already saved for this bout on {baseline.saved_on}; unchanged, so nothing will be saved."}
    return {"state": "green", "reason": "Read from the database: this profile will be saved with the bout's pre-fight data."}


def save_prefight_updates(conn: sqlite3.Connection, updates: list[tuple[int, int]], today: date) -> list[int]:
    """Save the profile of each (bout_id, fighter_id), read fresh inside this transaction; each must be green."""
    new_ids: list[int] = []
    columns = ", ".join(PROFILE_FIELDS)
    placeholders = ", ".join("?" for _ in PROFILE_FIELDS)
    for bout_id, fighter_id in updates:
        baseline = prefight_baseline(conn, bout_id, fighter_id, today)
        verdict = evaluate_update(baseline)
        if verdict["state"] != "green":
            raise ValueError(f"Fighter #{fighter_id} profile: {verdict['reason']}")
        values = list(astuple(baseline.current))
        values[PROFILE_FIELDS.index("is_champion")] = int(baseline.current.is_champion)
        cursor = conn.execute(
            f"INSERT INTO prefight_profiles (bout_id, fighter_id, {columns}, recorded_in_game_date, recorded_real_date) "
            f"VALUES (?, ?, {placeholders}, ?, ?)",
            (bout_id, fighter_id, *values, today.isoformat(), date.today().isoformat()),
        )
        new_ids.append(cursor.lastrowid)
    return new_ids


def get_bout_profiles(conn: sqlite3.Connection, bout_id: int) -> list[dict]:
    """Every profile saved for a bout, oldest first."""
    rows = conn.execute("SELECT * FROM prefight_profiles WHERE bout_id = ? ORDER BY profile_id", (bout_id,)).fetchall()
    return [dict(r) for r in rows]


def get_fighter_profiles(conn: sqlite3.Connection, fighter_id: int) -> list[dict]:
    """Every profile saved for a fighter (one or more per bout), oldest first."""
    rows = conn.execute("SELECT * FROM prefight_profiles WHERE fighter_id = ? ORDER BY profile_id", (fighter_id,)).fetchall()
    return [dict(r) for r in rows]
