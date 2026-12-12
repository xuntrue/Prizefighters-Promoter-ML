"""The pre-fight data of a bout: which exact rows were in force for each fighter.

Four sections (career statistics, tendencies, skills, attributes) are kept per FIGHTER and reused
from bout to bout while they are recent (amber), so on their own they don't say which bout they
belong to. `bout_prefight` closes that gap: one row per bout and fighter that points at the exact
row of each section used for that bout, whether it was just written (green) or reused (amber),
plus the bout's own profile row.

Saving a bout's pre-fight data (`save_bout_prefight`) is one transaction for both fighters:
1. every section of both fighters is evaluated with its own rules; any red stops the whole save;
2. green sections are written as new rows; amber ones reuse the fighter's newest row (amber means
   that row is from the last in-game year and unchanged);
3. the profile is written if it changed (always the first time for a bout);
4. the link row for (bout, fighter) is created, or updated if the bout is saved again: it always
   describes the latest save. The rows it pointed at before stay in their tables as history.

Everything is stamped with the in-game and the real date.
"""

from __future__ import annotations
from dataclasses import dataclass
from datetime import date

import sqlite3

from . import attributes, cards, career_statistics, profiles, skills, tendencies
from .attributes import Attributes
from .career_statistics import CareerStatistics
from .skills import Skills
from .tendencies import Tendencies

# The pre-fight statuses a bout can be in: on a card, or (later) with its pre-fight data done.
PREFIGHT_STATUSES = ("evented", "meta")


@dataclass(frozen=True)
class PrefightSheet:
    """Everything typed on the pre-fight tab for one fighter (the profile is read, not typed)."""

    career: CareerStatistics
    tendencies: Tendencies
    skills: Skills
    attributes: Attributes


# section name -> (module, table, id column, sheet attribute, add function). Order = save order.
_SECTIONS = {
    "attributes": (attributes, "attributes", "attribute_id", "attributes", attributes.add_attributes),
    "skills": (skills, "skills", "skill_id", "skills", skills.add_skills),
    "tendencies": (tendencies, "tendencies", "tendency_id", "tendencies", tendencies.add_tendencies),
    "career_statistics": (career_statistics, "career_statistics", "career_stat_id", "career", career_statistics.add_career_statistics),
}
LINK_COLUMNS = ("profile_id", "attribute_id", "skill_id", "tendency_id", "career_stat_id")


def _newest_id(conn: sqlite3.Connection, table: str, id_column: str, fighter_id: int) -> int | None:
    row = conn.execute(
        f"SELECT {id_column} FROM {table} WHERE fighter_id = ? ORDER BY {id_column} DESC LIMIT 1", (fighter_id,)
    ).fetchone()
    return row[0] if row else None


def _existing_link(conn: sqlite3.Connection, bout_id: int, fighter_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM bout_prefight WHERE bout_id = ? AND fighter_id = ?", (bout_id, fighter_id)
    ).fetchone()


def save_bout_prefight(conn: sqlite3.Connection, bout_id: int, sheets: dict[int, PrefightSheet], today: date) -> dict:
    """Save a bout's pre-fight data for BOTH fighters (see the module docstring). Returns
    `{changed, fighters: {fighter_id: {written: [sections], reused: [sections], bout_prefight_id}}}`;
    `changed` is False when every section was amber and the bout was already linked to those rows."""
    bout = conn.execute(
        "SELECT bout_id, status, red_fighter_id, blue_fighter_id FROM bouts WHERE bout_id = ?", (bout_id,)
    ).fetchone()
    if bout is None:
        raise ValueError(f"Bout #{bout_id} does not exist.")
    if bout["status"] not in PREFIGHT_STATUSES:
        raise ValueError(f"Bout #{bout_id} is {bout['status']}: pre-fight data is only collected for bouts on a card.")
    corners = {bout["red_fighter_id"]: "Red corner", bout["blue_fighter_id"]: "Blue corner"}
    if set(sheets) != set(corners):
        raise ValueError(f"Pre-fight data must be given for both fighters of bout #{bout_id}, and only them.")

    # 1. Evaluate everything first: one red anywhere means nothing is saved.
    plan: dict[int, dict[str, str]] = {}
    errors: list[str] = []
    for fighter_id, sheet in sheets.items():
        plan[fighter_id] = {}
        profile_verdict = profiles.evaluate_update(profiles.prefight_baseline(conn, bout_id, fighter_id, today))
        checks = {"profile": profile_verdict}
        for name, (module, _table, _col, attr, _add) in _SECTIONS.items():
            checks[name] = module.evaluate_update(module.prefight_baseline(conn, fighter_id, today), getattr(sheet, attr))
        for name, verdict in checks.items():
            plan[fighter_id][name] = verdict["state"]
            if verdict["state"] == "red":
                errors.append(f"{corners[fighter_id]} {name.replace('_', ' ')}: {verdict['reason']}")
    if errors:
        raise ValueError("\n".join(errors))

    # 2-4. Write the green sections, reuse the amber ones, then link them to the bout.
    result: dict = {"changed": False, "fighters": {}}
    for fighter_id, sheet in sheets.items():
        ids: dict[str, int] = {}
        written, reused = [], []
        if plan[fighter_id]["profile"] == "green":
            ids["profile_id"] = profiles.save_prefight_updates(conn, [(bout_id, fighter_id)], today)[0]
            written.append("profile")
        else:
            ids["profile_id"] = conn.execute(
                "SELECT MAX(profile_id) FROM prefight_profiles WHERE bout_id = ? AND fighter_id = ?", (bout_id, fighter_id)
            ).fetchone()[0]
            reused.append("profile")
        for name, (_module, table, column, attr, add) in _SECTIONS.items():
            if plan[fighter_id][name] == "green":
                ids[column] = add(conn, fighter_id, getattr(sheet, attr), today)
                written.append(name)
            else:                                    # amber: the newest row is the recent one that was loaded
                ids[column] = _newest_id(conn, table, column, fighter_id)
                reused.append(name)

        link = _existing_link(conn, bout_id, fighter_id)
        if link is not None and all(link[c] == ids[c] for c in LINK_COLUMNS):
            link_id = link["bout_prefight_id"]       # nothing new for this fighter
        else:
            values = [ids[c] for c in LINK_COLUMNS]
            conn.execute(
                f"INSERT INTO bout_prefight (bout_id, fighter_id, {', '.join(LINK_COLUMNS)}, "
                f"recorded_in_game_date, recorded_real_date) VALUES (?, ?, {', '.join('?' for _ in LINK_COLUMNS)}, ?, ?) "
                f"ON CONFLICT (bout_id, fighter_id) DO UPDATE SET "
                + ", ".join(f"{c} = excluded.{c}" for c in (*LINK_COLUMNS, "recorded_in_game_date", "recorded_real_date")),
                (bout_id, fighter_id, *values, today.isoformat(), date.today().isoformat()),
            )
            link_id = _existing_link(conn, bout_id, fighter_id)["bout_prefight_id"]
            result["changed"] = True
        result["fighters"][fighter_id] = {"written": written, "reused": reused, "bout_prefight_id": link_id}
    return result


def get_bout_prefight(conn: sqlite3.Connection, bout_id: int) -> list[dict]:
    """The pre-fight data used for a bout: one dict per fighter (red corner first) with the link row's
    columns plus the linked rows themselves under 'profile', 'attributes', 'skills', 'tendencies' and
    'career_statistics'. Empty if the bout's pre-fight data was never saved."""
    links = conn.execute(
        """
        SELECT bp.*, CASE WHEN bp.fighter_id = b.red_fighter_id THEN 'red' ELSE 'blue' END AS corner
        FROM bout_prefight bp JOIN bouts b ON b.bout_id = bp.bout_id
        WHERE bp.bout_id = ?
        ORDER BY corner = 'blue'
        """,
        (bout_id,),
    ).fetchall()
    tables = {"profile": ("prefight_profiles", "profile_id")} | {
        name: (table, column) for name, (_m, table, column, _a, _add) in _SECTIONS.items()
    }
    result = []
    for link in links:
        entry = dict(link)
        for name, (table, column) in tables.items():
            row = conn.execute(f"SELECT * FROM {table} WHERE {column} = ?", (link[column],)).fetchone()
            entry[name] = dict(row) if row else None
        result.append(entry)
    return result


def prefight_bouts(conn: sqlite3.Connection) -> list[dict]:
    """The bouts waiting for pre-fight data (status `evented`), card by card (soonest first) and in each
    card's running order (main event first). Same keys as `get_card_for_date`'s bouts (incl. `category`)."""
    dates = conn.execute(
        "SELECT DISTINCT c.card_date FROM cards c JOIN card_bouts cb ON cb.card_id = c.card_id "
        "JOIN bouts b ON b.bout_id = cb.bout_id WHERE b.status = 'evented' ORDER BY c.card_date"
    ).fetchall()
    result: list[dict] = []
    for (card_date,) in dates:
        card = cards.get_card_for_date(conn, date.fromisoformat(card_date))
        result += [b for b in card["bouts"] if b["status"] == "evented"]
    return result
