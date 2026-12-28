from __future__ import annotations
from dataclasses import dataclass
from datetime import date, timedelta

import sqlite3

from . import champions, game_calendar
from .fighters import age_years_months

STATUSES = ("scheduled", "evented", "meta", "completed")
ROUND_OPTIONS = (3, 4, 6, 8, 10, 12)
CHAMPIONSHIP_ROUNDS = 12

# Medical suspension: a fighter whose last bout was a loss by KO or TKO (any recording mode) can't fight again
# until MEDICAL_SUSPENSION_DAYS after that bout; the new bout's DATE counts, not the day it is booked
# (stopped on Sat 12 Dec with 28 days: bookable any day, for a bout on Sat 9 Jan or later).
MEDICAL_SUSPENSION = True
MEDICAL_SUSPENSION_DAYS = 28
SUSPENDING_METHODS = ("KO", "TKO")

@dataclass(frozen=True)
class NewBout:
    weight_class_id: int
    red_fighter_id: int
    blue_fighter_id: int
    bout_date: date          # an in-game Saturday
    scheduled_rounds: int
    is_championship: bool = False

def scheduling_status(today: date) -> tuple[bool, str]:
    """Whether bouts can be scheduled on this in-game date (Monday or Friday only)."""
    if not game_calendar.is_valid_game_date(today):
        return False, (
            f"The in-game date ({today.isoformat()}) is not a valid in-game date. "
            "Set a valid one in Settings."
        )
    if not game_calendar.can_request_bout(today):
        return False, (
            f"Bouts can only be scheduled on a Monday or Friday. "
            f"The in-game date is {today.strftime('%A %d %B %Y')}."
        )
    return True, f"Scheduling is open ({today.strftime('%A %d %B %Y')})."

def eligible_fighters(conn: sqlite3.Connection, weight_class_id: int) -> list[dict]:
    """Active fighters in a division, with their record, for picking a corner. `booked_bout_date` is the date of
    a bout they already have that isn't completed (None = free to book: one bout at a time)."""
    rows = conn.execute(
        """
        SELECT f.fighter_id, f.first_name, f.last_name, f.nickname, f.nickname_placement, f.birthdate, f.country,
               f.weight_lbs,
               (SELECT MIN(b.bout_date) FROM bouts b WHERE b.status <> 'completed'
                  AND f.fighter_id IN (b.red_fighter_id, b.blue_fighter_id)) AS booked_bout_date,
               COALESCE(r.wins, 0) AS wins, COALESCE(r.ko_wins, 0) AS ko_wins,
               COALESCE(r.losses, 0) AS losses, COALESCE(r.draws, 0) AS draws
        FROM fighters f
        LEFT JOIN records r ON r.fighter_id = f.fighter_id
        WHERE f.weight_class_id = ? AND f.retired_in_game_date IS NULL
        ORDER BY f.last_name COLLATE NOCASE, f.first_name COLLATE NOCASE
        """,
        (weight_class_id,),
    ).fetchall()
    return [dict(r) for r in rows]

def comparison_stats(fighter: dict, today: date) -> dict:
    """
    Numbers for the side-by-side comparison of two fighters (from an eligible_fighters row)
    The age is as of `today` (the in-game date); the KO percentage is knockouts as a share of wins
    """
    born = date.fromisoformat(fighter["birthdate"])
    years, months = age_years_months(born, today) if born <= today else (0, 0)
    wins, ko_wins = fighter["wins"], fighter["ko_wins"]
    return {
        "age_years": years,
        "age_months": months,
        "wins": wins,
        "ko_wins": ko_wins,
        "ko_pct": int(100 * ko_wins / wins + 0.5) if wins else 0,
        "losses": fighter["losses"],
        "draws": fighter["draws"],
        "weight_lbs": fighter["weight_lbs"],       # the current weight (Edit fighters), not a pre-fight snapshot
    }

def championship_status(
    conn: sqlite3.Connection, weight_class_id: int, red_id: int | None, blue_id: int | None,
    exclude_bout_id: int | None = None,
) -> dict:
    """Can a bout between these fighters be for the title? Returns allowed, reason, champion info.
    `exclude_bout_id`: the bout being edited, which doesn't count as 'another' pending title bout."""
    champion = champions.get_champion(conn, weight_class_id)
    if champion is None:
        return {"allowed": False, "reason": "That weight class has no championship record.",
                "champion_id": None, "champion_name": None}
    info = {"champion_id": champion["fighter_id"], "champion_name": champion["fighter_name"]}

    if red_id is None or blue_id is None:
        return {"allowed": False, "reason": "Select both fighters first.", **info}

    pending = conn.execute(
        "SELECT bout_date FROM bouts WHERE weight_class_id = ? AND is_championship = 1 "
        "AND status <> 'completed' AND bout_id IS NOT ? ORDER BY bout_date LIMIT 1",
        (weight_class_id, exclude_bout_id),
    ).fetchone()
    if pending:
        return {"allowed": False, "reason": (
            f"A championship bout for this division is already scheduled for {pending['bout_date']}."
        ), **info}

    if champion["fighter_id"] is None:
        return {"allowed": True, "reason": "The title is vacant: any two fighters can contest it.", **info}
    if champion["fighter_id"] in (red_id, blue_id):
        return {"allowed": True, "reason": f"{champion['fighter_name']} is the champion and would be defending.", **info}
    return {"allowed": False, "reason": (
        f"The title is held by {champion['fighter_name']}, who is not in this bout."
    ), **info}


def _fighter_row(conn: sqlite3.Connection, fighter_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT first_name, last_name, weight_class_id, retired_in_game_date FROM fighters WHERE fighter_id = ?",
        (fighter_id,),
    ).fetchone()

def head_to_head(conn: sqlite3.Connection, fighter_a: int, fighter_b: int,
                 exclude_bout_id: int | None = None) -> list[dict]:
    """Every bout between the two fighters, oldest first, recorded or still on the books (a cancelled bout is
    deleted, so it doesn't count): `bout_id, bout_date, status, scheduled_rounds, winner_fighter_id` (None: no
    winner or no result yet), `method, draw_type, end_round` (None until recorded). `exclude_bout_id`: leave out
    the bout being edited."""
    rows = conn.execute(
        """
        SELECT b.bout_id, b.bout_date, b.status, b.scheduled_rounds,
               r.winner_fighter_id, r.method, r.draw_type, r.end_round
        FROM bouts b
        LEFT JOIN bout_results r ON r.bout_id = b.bout_id
        WHERE ((b.red_fighter_id = ? AND b.blue_fighter_id = ?) OR (b.red_fighter_id = ? AND b.blue_fighter_id = ?))
          AND b.bout_id IS NOT ?
        ORDER BY b.bout_date, b.bout_id
        """,
        (fighter_a, fighter_b, fighter_b, fighter_a, exclude_bout_id),
    ).fetchall()
    return [dict(row) for row in rows]


def medical_suspension(conn: sqlite3.Connection, fighter_id: int) -> dict | None:
    """The suspension from the fighter's LAST recorded bout, or None (not stopped, rule off, no bouts):
    `{bout_id, bout_date, method, cleared_on}`; cleared_on = the first date they may fight again."""
    if not MEDICAL_SUSPENSION:
        return None
    last = conn.execute(
        "SELECT b.bout_id, b.bout_date, r.method, r.winner_fighter_id FROM bouts b "
        "JOIN bout_results r ON r.bout_id = b.bout_id "
        "WHERE b.red_fighter_id = ? OR b.blue_fighter_id = ? ORDER BY b.bout_date DESC, b.bout_id DESC LIMIT 1",
        (fighter_id, fighter_id),
    ).fetchone()
    if (last is None or last["method"] not in SUSPENDING_METHODS
            or last["winner_fighter_id"] in (None, fighter_id)):
        return None
    stopped_on = date.fromisoformat(last["bout_date"])
    return {"bout_id": last["bout_id"], "bout_date": last["bout_date"], "method": last["method"],
            "cleared_on": (stopped_on + timedelta(days=MEDICAL_SUSPENSION_DAYS)).isoformat()}


def _bout_errors(conn: sqlite3.Connection, bout: NewBout, today: date, exclude_bout_id: int | None = None) -> list[str]:
    """Every scheduling rule for `bout`; `exclude_bout_id` is the bout being edited (its own fighters and its own
    title slot don't count as clashes)."""
    errors: list[str] = []

    is_open, why_closed = scheduling_status(today)
    if not is_open:
        errors.append(why_closed)

    weight_class = conn.execute(
        "SELECT name FROM weight_classes WHERE weight_class_id = ?", (bout.weight_class_id,)
    ).fetchone()
    if weight_class is None:
        errors.append("Unknown weight class.")

    if bout.red_fighter_id == bout.blue_fighter_id:
        errors.append("A fighter can't fight themselves.")
    labels: dict[str, str] = {}
    for corner, fighter_id in (("Red", bout.red_fighter_id), ("Blue", bout.blue_fighter_id)):
        row = _fighter_row(conn, fighter_id)
        if row is None:
            errors.append(f"{corner} corner: fighter #{fighter_id} does not exist.")
            continue
        labels[corner] = f"{corner} corner ({row['first_name']} {row['last_name']}, #{fighter_id})"
        if row["retired_in_game_date"]:
            errors.append(f"{labels[corner]} is retired.")
        elif weight_class and row["weight_class_id"] != bout.weight_class_id:
            errors.append(f"{labels[corner]} is not in the {weight_class['name']} division.")

    if not game_calendar.is_bout_day(bout.bout_date):
        errors.append("Bouts can only take place on a Saturday (of a week the game doesn't skip).")
    elif bout.bout_date <= today:
        errors.append("The bout date must be after the current in-game date.")

    if bout.scheduled_rounds not in ROUND_OPTIONS:
        errors.append(f"Scheduled rounds must be one of: {', '.join(map(str, ROUND_OPTIONS))}.")
    if bout.is_championship:
        if bout.scheduled_rounds != CHAMPIONSHIP_ROUNDS:
            errors.append(f"Championship bouts must be {CHAMPIONSHIP_ROUNDS} rounds.")
        title = championship_status(conn, bout.weight_class_id, bout.red_fighter_id, bout.blue_fighter_id,
                                    exclude_bout_id)
        if not title["allowed"]:
            errors.append(f"This can't be a championship bout: {title['reason']}")

    for corner, fighter_id in (("Red", bout.red_fighter_id), ("Blue", bout.blue_fighter_id)):
        suspension = medical_suspension(conn, fighter_id) if corner in labels else None
        if suspension and bout.bout_date.isoformat() < suspension["cleared_on"]:
            errors.append(
                f"{labels[corner]} is on a {MEDICAL_SUSPENSION_DAYS}-day medical suspension after losing by "
                f"{suspension['method']} on {suspension['bout_date']}: their next bout can't be before "
                f"{suspension['cleared_on']}."
            )

    if not errors:  # one bout at a time: a fighter with a bout not yet completed can't be booked again
        for corner, fighter_id in (("Red", bout.red_fighter_id), ("Blue", bout.blue_fighter_id)):
            clash = conn.execute(
                "SELECT bout_id, bout_date FROM bouts WHERE status <> 'completed' AND bout_id IS NOT ? "
                "AND (red_fighter_id = ? OR blue_fighter_id = ?) ORDER BY bout_date LIMIT 1",
                (exclude_bout_id, fighter_id, fighter_id),
            ).fetchone()
            if clash:
                errors.append(f"{labels[corner]} is already booked: bout #{clash['bout_id']} on {clash['bout_date']} "
                              f"must be completed (or cancelled) before another bout can be scheduled.")
    return errors

# --- CREATE ---
def schedule_bout(conn: sqlite3.Connection, bout: NewBout, today: date) -> int:
    """Validate every rule and insert a 'scheduled' bout; returns the new bout_id."""
    errors = _bout_errors(conn, bout, today)
    if errors:
        raise ValueError("\n".join(errors))

    cursor = conn.execute(
        """
        INSERT INTO bouts (
            status, weight_class_id, red_fighter_id, blue_fighter_id, bout_date,
            scheduled_rounds, is_championship, scheduled_in_game_date, scheduled_real_date
        ) VALUES ('scheduled', ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            bout.weight_class_id, bout.red_fighter_id, bout.blue_fighter_id,
            bout.bout_date.isoformat(), bout.scheduled_rounds, int(bout.is_championship),
            today.isoformat(), date.today().isoformat(),
        ),
    )
    return cursor.lastrowid

# --- READ ---
def list_pending_bouts(conn: sqlite3.Connection) -> list[dict]:
    """Every bout that has not been completed yet, soonest first."""
    rows = conn.execute(
        """
        SELECT b.bout_id, b.status, b.bout_date, b.scheduled_rounds, b.is_championship,
               b.weight_class_id, wc.name AS weight_class, b.red_fighter_id, b.blue_fighter_id,
               rf.first_name || ' ' || rf.last_name AS red_name,
               bf.first_name || ' ' || bf.last_name AS blue_name
        FROM bouts b
        JOIN weight_classes wc ON wc.weight_class_id = b.weight_class_id
        JOIN fighters rf ON rf.fighter_id = b.red_fighter_id
        JOIN fighters bf ON bf.fighter_id = b.blue_fighter_id
        WHERE b.status <> 'completed'
        ORDER BY b.bout_date, b.bout_id
        """
    ).fetchall()
    return [dict(r) for r in rows]

# --- UPDATE ---
def update_bout(conn: sqlite3.Connection, bout_id: int, bout: NewBout, today: date) -> None:
    """Change a bout that is still only 'scheduled' (on a Monday or Friday): its date, rounds, title flag and
    either corner. The division stays. Every scheduling rule applies, ignoring the bout itself. Overwrites
    the row (scheduled bouts keep no history); the scheduled-on dates are kept."""
    row = conn.execute("SELECT status, weight_class_id FROM bouts WHERE bout_id = ?", (bout_id,)).fetchone()
    if row is None:
        raise ValueError(f"Bout #{bout_id} does not exist.")
    if row["status"] != "scheduled":
        raise ValueError(
            f"Bout #{bout_id} is '{row['status']}'. Only bouts that are still 'scheduled' can be "
            "changed; take it off its card first."
        )
    errors = []
    if bout.weight_class_id != row["weight_class_id"]:
        errors.append("A bout's division can't be changed: cancel it and schedule a new bout instead.")
    errors += _bout_errors(conn, bout, today, exclude_bout_id=bout_id)
    if errors:
        raise ValueError("\n".join(errors))
    conn.execute(
        "UPDATE bouts SET red_fighter_id = ?, blue_fighter_id = ?, bout_date = ?, scheduled_rounds = ?, "
        "is_championship = ? WHERE bout_id = ?",
        (bout.red_fighter_id, bout.blue_fighter_id, bout.bout_date.isoformat(), bout.scheduled_rounds,
         int(bout.is_championship), bout_id),
    )

# --- DELETE ---
def cancel_bout(conn: sqlite3.Connection, bout_id: int) -> None:
    """Delete a bout that is still only 'scheduled'."""
    row = conn.execute("SELECT status FROM bouts WHERE bout_id = ?", (bout_id,)).fetchone()
    if row is None:
        raise ValueError(f"Bout #{bout_id} does not exist.")
    if row["status"] != "scheduled":
        raise ValueError(
            f"Bout #{bout_id} is '{row['status']}'. Only bouts that are still 'scheduled' can be "
            "cancelled; take it off its card first."
        )
    conn.execute("DELETE FROM bouts WHERE bout_id = ?", (bout_id,))