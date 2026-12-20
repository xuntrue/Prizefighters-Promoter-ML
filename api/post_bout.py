"""After a bout: new career statistics, tendencies and skills records from what happened in it.

When a result is saved in SPECTATE or TOTAL mode (SIMULATED records no fight data), each fighter gets:

* a new CAREER STATISTICS record = the record confirmed at the pre-fight save, plus:
  - punches thrown / landed: + head + body thrown / landed (every punch has exactly one target);
  - punches taken: + the opponent's head + body landed;
  - knockdowns: + the times the OPPONENT went down; times knocked down: + the times this fighter went down;
  - title bouts (the belt holder at the time of the bout): champion wins -> titles defended + 1; challenger
    wins -> titles won + 1; vacant belt -> the winner's titles won + 1; a draw changes neither;
  - total fans: the new total from the aftermath (it can go down as well as up);
* a new TENDENCIES record = the record confirmed at the pre-fight save, with the five whole-bout tendencies
  moved by the aftermath's changes (kept within 0-100); the half-specific ones carry over unchanged;
* a new SKILLS record = the record confirmed at the pre-fight save plus the aftermath's XP (skills.gain_xp):
  XP past the end of the level's bar levels the fighter up and carries over; traits are unchanged. No XP
  gained (or already at the top level) -> no new record.

Only when the starting point is known to be current: the bout's pre-fight data was saved on the FRIDAY
BEFORE the bout (its `bout_prefight` row is dated that Friday), and the row confirmed then (written that
day, or reused because it was unchanged) is still the fighter's newest. Otherwise that fighter's update is
skipped and the reason is reported; nothing is guessed from an older record.
"""

from __future__ import annotations
from dataclasses import astuple, fields, replace
from datetime import date, timedelta

import sqlite3

from . import career_statistics, skills, tendencies
from .career_statistics import CareerStatistics
from .tendencies import TENDENCY_MAX, TENDENCY_MIN, Tendencies

TARGETS = ("head", "body")


def _totals(punches, fighter_id: int) -> tuple[int, int, int]:
    """(landed, thrown, times knocked down) of one fighter over every punch row (rounds or totals)."""
    landed = thrown = down = 0
    for p in punches:
        if p.fighter_id == fighter_id:
            landed += sum(p.counts[t][0] for t in TARGETS)
            thrown += sum(p.counts[t][1] for t in TARGETS)
            down += p.knockdowns
    return landed, thrown, down


def _starting_point(conn: sqlite3.Connection, bout: sqlite3.Row, fighter_id: int, table: str, id_column: str) -> tuple[int | None, str]:
    """(row id, '') of the record confirmed at the Friday pre-fight save if it is still the newest, else (None, why)."""
    link = conn.execute(
        "SELECT * FROM bout_prefight WHERE bout_id = ? AND fighter_id = ?", (bout["bout_id"], fighter_id)
    ).fetchone()
    if link is None:
        return None, "no pre-fight data was saved for this bout"
    friday = (date.fromisoformat(bout["bout_date"]) - timedelta(days=1)).isoformat()
    if link["recorded_in_game_date"] != friday:
        return None, f"the pre-fight data was saved on {link['recorded_in_game_date']}, not the Friday before ({friday})"
    newest = conn.execute(
        f"SELECT MAX({id_column}) FROM {table} WHERE fighter_id = ?", (fighter_id,)
    ).fetchone()[0]
    if newest != link[id_column]:
        return None, "a newer record was added after the pre-fight save"
    return link[id_column], ""


def apply_post_bout_updates(conn: sqlite3.Connection, bout: sqlite3.Row, result, today: date) -> dict:
    """Write the new career statistics, tendencies and skills records (see the module docstring). Returns
    `{career_statistics: {fighter_id: new id or skip reason}, tendencies: {...}, skills: {...}}`
    (ids are ints, reasons str)."""
    red_id, blue_id = bout["red_fighter_id"], bout["blue_fighter_id"]
    summary: dict = {"career_statistics": {}, "tendencies": {}, "skills": {}}
    if result.mode == "SIMULATED":
        for fighter_id in (red_id, blue_id):
            for key in summary:
                summary[key][fighter_id] = "a simulated bout records no fight data"
        return summary

    belt_holder = None
    if bout["is_championship"]:
        row = conn.execute("SELECT fighter_id FROM champion WHERE weight_class_id = ?", (bout["weight_class_id"],)).fetchone()
        belt_holder = row["fighter_id"] if row else None
    aftermath = {a.fighter_id: a for a in result.aftermath}

    for fighter_id, opponent_id in ((red_id, blue_id), (blue_id, red_id)):
        # --- career statistics ---
        start_id, why = _starting_point(conn, bout, fighter_id, "career_statistics", "career_stat_id")
        if start_id is None:
            summary["career_statistics"][fighter_id] = why
        else:
            row = conn.execute("SELECT * FROM career_statistics WHERE career_stat_id = ?", (start_id,)).fetchone()
            start = CareerStatistics(**{f.name: row[f.name] for f in fields(CareerStatistics)})
            landed, thrown, went_down = _totals(result.punches, fighter_id)
            opponent_landed, _thrown, opponent_down = _totals(result.punches, opponent_id)
            defended = won = 0
            if bout["is_championship"] and result.winner_fighter_id == fighter_id:
                if belt_holder == fighter_id:
                    defended = 1                      # the champion kept the belt
                else:
                    won = 1                           # a challenger took it, or won the vacant belt
            new = replace(
                start,
                punches_thrown=start.punches_thrown + thrown,
                punches_landed=start.punches_landed + landed,
                punches_taken=start.punches_taken + opponent_landed,
                knockdowns=start.knockdowns + opponent_down,
                times_knocked_down=start.times_knocked_down + went_down,
                titles_won=start.titles_won + won,
                titles_defended=start.titles_defended + defended,
                total_fans=aftermath[fighter_id].fans,
            )
            summary["career_statistics"][fighter_id] = career_statistics.add_career_statistics(conn, fighter_id, new, today)

        # --- tendencies ---
        start_id, why = _starting_point(conn, bout, fighter_id, "tendencies", "tendency_id")
        if start_id is None:
            summary["tendencies"][fighter_id] = why
        else:
            row = conn.execute("SELECT * FROM tendencies WHERE tendency_id = ?", (start_id,)).fetchone()
            values = {f.name: row[f.name] for f in fields(Tendencies)}
            for name, change in aftermath[fighter_id].tendency_changes.items():
                values[name] = min(TENDENCY_MAX, max(TENDENCY_MIN, values[name] + change))
            new_t = Tendencies(**values)
            if astuple(new_t) == tuple(row[f.name] for f in fields(Tendencies)):
                summary["tendencies"][fighter_id] = "no tendency changed"
            else:
                summary["tendencies"][fighter_id] = tendencies.add_tendencies(conn, fighter_id, new_t, today)

        # --- skills: the bout's XP ---
        start_id, why = _starting_point(conn, bout, fighter_id, "skills", "skill_id")
        gained = aftermath[fighter_id].xp
        if start_id is None:
            summary["skills"][fighter_id] = why
        elif gained == 0:
            summary["skills"][fighter_id] = "no XP gained"
        else:
            row = conn.execute("SELECT * FROM skills WHERE skill_id = ?", (start_id,)).fetchone()
            start = skills.from_row(row)
            new_s = skills.gain_xp(start, gained)
            if new_s == start:
                summary["skills"][fighter_id] = f"already at level {skills.MAX_LEVEL}"
            else:
                summary["skills"][fighter_id] = skills.add_skills(conn, fighter_id, new_s, today)
    return summary
