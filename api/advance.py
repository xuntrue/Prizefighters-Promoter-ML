"""Advancing the in-game date one step (Mon -> Fri -> Sat -> next Monday), but only when today's work is done.

Before leaving today, these must be complete (each unfinished one is a "blocker"):
* Rankings: on a Monday or Friday of a game month whose rankings are not recorded yet, every division
  that has at least one rankable fighter, and the pound-for-pound list (if anyone is active), must be
  recorded. (A division nobody can be ranked in can't be recorded, so it doesn't block.)
* Pre-fight data: on the Friday before a card, every bout on Saturday's card needs its pre-fight data
  saved for both fighters (a `bout_prefight` row each).
* Results: on the Saturday of a card, every bout on it needs a result.

The Settings tab can still set any valid date directly (big time skips), without these checks.
"""

from __future__ import annotations
from datetime import date

import sqlite3

from . import cards, game_calendar, p4p_rankings, rankings


def _bout_names(bouts: list[dict]) -> str:
    return "; ".join(f"{b['red_name']} vs {b['blue_name']}" for b in bouts)


def advance_blockers(conn: sqlite3.Connection, today: date) -> list[dict]:
    """What must be done before leaving `today`: a list of {tab, message} (empty = free to advance)."""
    blockers: list[dict] = []
    if not game_calendar.is_valid_game_date(today):
        return [{"tab": "Settings", "message": f"The saved in-game date ({today.isoformat()}) is not a valid "
                                               f"in-game date. Set a valid one in Settings first."}]

    # Rankings, on a recording day (Monday or Friday) of a month that isn't recorded yet.
    overview = rankings.recording_overview(conn, today)
    if overview["open"]:
        missing = [d["name"] for d in overview["divisions"]
                   if not d["recorded"] and rankings.eligible_fighters(conn, d["weight_class_id"])]
        if missing:
            blockers.append({"tab": "Rankings", "message": f"Record the {overview['month_label']} rankings for: "
                                                           f"{', '.join(missing)}."})
        anyone = conn.execute("SELECT 1 FROM fighters WHERE retired_in_game_date IS NULL LIMIT 1").fetchone()
        if anyone and not p4p_rankings.p4p_overview(conn, today)["recorded"]:
            blockers.append({"tab": "P4P Rankings", "message": f"Record the {overview['month_label']} "
                                                               f"pound-for-pound ranking."})

    # The Friday before a card: pre-fight data for every bout on it.
    tomorrow = game_calendar.next_game_date(today)
    if today.weekday() == 4 and game_calendar.is_bout_day(tomorrow):
        card = cards.get_card_for_date(conn, tomorrow)
        if card is not None:
            missing = [b for b in card["bouts"] if b["status"] != "completed" and conn.execute(
                "SELECT COUNT(*) FROM bout_prefight WHERE bout_id = ?", (b["bout_id"],)).fetchone()[0] < 2]
            if missing:
                blockers.append({"tab": "Pre-fight Data", "message": f"Save the pre-fight data of {len(missing)} "
                                 f"bout(s) on tomorrow's card: {_bout_names(missing)}."})

    # The Saturday of a card: a result for every bout on it.
    if game_calendar.is_bout_day(today):
        card = cards.get_card_for_date(conn, today)
        if card is not None:
            missing = [b for b in card["bouts"] if b["status"] != "completed"]
            if missing:
                blockers.append({"tab": "Results", "message": f"Record the result of {len(missing)} bout(s) "
                                 f"on today's card: {_bout_names(missing)}."})
    return blockers


def advance(conn: sqlite3.Connection, today: date) -> date:
    """Move to the next in-game date if nothing blocks it; returns the new date. Raises ValueError listing
    every blocker otherwise."""
    blockers = advance_blockers(conn, today)
    if blockers:
        raise ValueError("Before moving on:\n" + "\n".join(f"- {b['message']} ({b['tab']} tab)" for b in blockers))
    new_date = game_calendar.next_game_date(today)
    conn.execute("UPDATE game_state SET in_game_date = ? WHERE id = 1", (new_date.isoformat(),))
    return new_date
