"""Skills: a fighter's experience level and XP, and up to four signature traits with their own level and XP.

Experience: level 0 (a debut fighter) to 10. XP is the progress WITHIN the current level, from 0 up to
max_xp_for_level(level) = 100 x (level + 1): 100 at level 0, 1000 at level 9. Level 10 is the top, the
bar does not reset there: it reads 1000/1000, so at level 10 XP must be exactly 1000.

Signature traits: four groups, at most one trait from each. A group can only be used if the previous
group has a trait (no gaps: group 2 needs group 1, and so on). Each trait has its own level, 1 to 5,
and XP from 0 to 10 within that level; at level 5 the bar stays full (10/10).

Like career statistics and tendencies, skills are an APPEND-ONLY history of full snapshots, dated
in-game and in real life.

Pre-fight form rules (the Skills indicator), the same as for tendencies:
* the form starts from the fighter's newest snapshot if it is from the last in-game year, otherwise
  from the minimum values (level 0, 0 XP, no traits);
* red:   no snapshot from the last in-game year and nothing changed, or a value is not allowed;
         EXCEPT a debut fighter (0-0-0 record), whose real skills ARE the minimums: unchanged is green;
* amber: a snapshot from the last in-game year is loaded and unchanged (nothing to save);
* green: the values differ from what was loaded and are allowed (a new snapshot will be saved).
"""

from __future__ import annotations
from dataclasses import dataclass, field, replace
from datetime import date

import sqlite3

from . import game_calendar

MIN_LEVEL = 0
MAX_LEVEL = 10
MIN_XP = 0
XP_STEP = 100          # each level's bar is 100 XP longer than the one before


def max_xp_for_level(level: int) -> int:
    """The length of the XP bar at `level` (100 at level 0 ... 1000 at level 9)."""
    return XP_STEP * (level + 1)


def xp_bar_length(level: int) -> int:
    """The bar shown at `level`: at the top level it stays full at the previous level's length (1000)."""
    return max_xp_for_level(min(level, MAX_LEVEL - 1))


# Signature traits: at most one pick per group, in order (a group needs the previous one filled).
SIGNATURE_TRAIT_GROUPS: dict[str, tuple[str, ...]] = {
    "group_1": ("Agile", "Extra Padding", "Heart", "Invigorate", "Rage", "Recovery", "Thick Skin", "Warmed Up"),
    "group_2": ("Body Blows", "Combo Puncher", "Counter Puncher", "Evasive", "Hard Core", "Iron Jaw"),
    "group_3": ("Breathing", "Exhaust", "Fan Favorite", "Iron Fists", "Show Stopper", "Wolverine"),
    "group_4": ("Rapid Jabs", "Liver Shot", "Powerful Hooks", "Weaving Uppercut"),
}
TRAIT_GROUP_COUNT = len(SIGNATURE_TRAIT_GROUPS)

MIN_TRAIT_LEVEL = 1
MAX_TRAIT_LEVEL = 5
MIN_TRAIT_XP = 0
MAX_TRAIT_XP = 10      # the same bar length at every trait level

# The table's columns for one snapshot, in order: level, xp, then trait_1, trait_1_level, trait_1_xp, ...
SKILL_COLUMNS: tuple[str, ...] = ("level", "xp") + tuple(
    f"trait_{n}{suffix}" for n in range(1, TRAIT_GROUP_COUNT + 1) for suffix in ("", "_level", "_xp")
)


@dataclass(frozen=True)
class SignatureTrait:
    """One signature trait the fighter has: its name, its level (1-5) and XP within that level (0-10)."""

    name: str
    level: int = MIN_TRAIT_LEVEL
    xp: int = MIN_TRAIT_XP


def _no_traits() -> tuple[SignatureTrait | None, ...]:
    return (None,) * TRAIT_GROUP_COUNT


@dataclass(frozen=True)
class Skills:
    """One snapshot. `traits` has one slot per group (None = no trait from that group).
    The defaults are the minimums: a debut fighter at level 0 with 0 XP and no traits."""

    level: int = MIN_LEVEL
    xp: int = MIN_XP
    traits: tuple[SignatureTrait | None, ...] = field(default_factory=_no_traits)


def gain_xp(skills: Skills, gained: int) -> Skills:
    """`skills` after `gained` XP; signature traits are untouched.

    The bar at a level holds 0..max_xp_for_level(level) XP (a full bar is allowed). XP that goes PAST the end of
    the bar levels the fighter up by one and carries the rest over (repeating for big gains): at level 0
    (bar 100) with 80 XP, +50 -> 130 -> level 1 with 30 XP. Reaching MAX_LEVEL leaves the bar full (any extra
    is lost); a fighter already at MAX_LEVEL is unchanged.
    """
    if gained < 0:
        raise ValueError("XP gained can't be negative.")
    level, xp = skills.level, skills.xp
    if level >= MAX_LEVEL:
        return skills
    xp += gained
    while level < MAX_LEVEL and xp > max_xp_for_level(level):
        xp -= max_xp_for_level(level)
        level += 1
    if level == MAX_LEVEL:
        xp = xp_bar_length(MAX_LEVEL)
    return replace(skills, level=level, xp=xp)


def _whole(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def skills_errors(skills: Skills) -> list[str]:
    """Every rule broken by a snapshot, as user-ready messages (empty = allowed)."""
    errors: list[str] = []
    if not _whole(skills.level) or not MIN_LEVEL <= skills.level <= MAX_LEVEL:
        errors.append(f"Level must be a whole number from {MIN_LEVEL} to {MAX_LEVEL}.")
    elif not _whole(skills.xp):
        errors.append("XP must be a whole number.")
    elif skills.level == MAX_LEVEL and skills.xp != xp_bar_length(MAX_LEVEL):
        errors.append(f"At level {MAX_LEVEL} the XP bar stays full: XP must be {xp_bar_length(MAX_LEVEL)}.")
    elif not MIN_XP <= skills.xp <= max_xp_for_level(skills.level):
        errors.append(f"At level {skills.level} XP must be from {MIN_XP} to {max_xp_for_level(skills.level)}.")

    if len(skills.traits) != TRAIT_GROUP_COUNT:
        return errors + [f"There must be exactly {TRAIT_GROUP_COUNT} trait slots."]
    for n, (group, trait) in enumerate(zip(SIGNATURE_TRAIT_GROUPS.values(), skills.traits), start=1):
        if trait is None:
            continue
        if n > 1 and skills.traits[n - 2] is None:
            errors.append(f"Trait {n} needs a trait in group {n - 1} first.")
        if trait.name not in group:
            errors.append(f"{trait.name!r} is not a group {n} trait (choose from {', '.join(group)}).")
        if not _whole(trait.level) or not MIN_TRAIT_LEVEL <= trait.level <= MAX_TRAIT_LEVEL:
            errors.append(f"{trait.name}: level must be from {MIN_TRAIT_LEVEL} to {MAX_TRAIT_LEVEL}.")
        elif not _whole(trait.xp) or not MIN_TRAIT_XP <= trait.xp <= MAX_TRAIT_XP:
            errors.append(f"{trait.name}: XP must be from {MIN_TRAIT_XP} to {MAX_TRAIT_XP}.")
        elif trait.level == MAX_TRAIT_LEVEL and trait.xp != MAX_TRAIT_XP:
            errors.append(f"{trait.name}: at level {MAX_TRAIT_LEVEL} the XP bar stays full: XP must be {MAX_TRAIT_XP}.")
    return errors


def _to_row(skills: Skills) -> tuple:
    values: list = [skills.level, skills.xp]
    for trait in skills.traits:
        values += [None, None, None] if trait is None else [trait.name, trait.level, trait.xp]
    return tuple(values)


def from_row(row: sqlite3.Row) -> Skills:
    traits = tuple(
        None if row[f"trait_{n}"] is None
        else SignatureTrait(row[f"trait_{n}"], row[f"trait_{n}_level"], row[f"trait_{n}_xp"])
        for n in range(1, TRAIT_GROUP_COUNT + 1)
    )
    return Skills(row["level"], row["xp"], traits)


# --- CREATE ---
def add_skills(conn: sqlite3.Connection, fighter_id: int, skills: Skills, recorded_on: date) -> int:
    """Append a snapshot; returns the new skill_id. `recorded_on` is the in-game date (real date added)."""
    errors = skills_errors(skills)
    if errors:
        raise ValueError("\n".join(errors))
    columns = ", ".join(SKILL_COLUMNS)                   # names are our own constants
    placeholders = ", ".join("?" for _ in SKILL_COLUMNS)
    try:
        cursor = conn.execute(
            f"INSERT INTO skills (fighter_id, {columns}, recorded_in_game_date, recorded_real_date) "
            f"VALUES (?, {placeholders}, ?, ?)",
            (fighter_id, *_to_row(skills), recorded_on.isoformat(), date.today().isoformat()),
        )
    except sqlite3.IntegrityError as exc:
        if "FOREIGN KEY" in str(exc):
            raise ValueError(f"Fighter #{fighter_id} does not exist.") from exc
        raise
    return cursor.lastrowid


# --- READ ---
def _newest_row(conn: sqlite3.Connection, fighter_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM skills WHERE fighter_id = ? ORDER BY skill_id DESC LIMIT 1", (fighter_id,)
    ).fetchone()


def get_latest(conn: sqlite3.Connection, fighter_id: int) -> Skills | None:
    """The fighter's newest snapshot, or None if none was ever recorded."""
    row = _newest_row(conn, fighter_id)
    return from_row(row) if row else None


def get_history(conn: sqlite3.Connection, fighter_id: int) -> list[dict]:
    """Every snapshot of one fighter, oldest first, as flat rows (trait_1, trait_1_level, ...)."""
    rows = conn.execute("SELECT * FROM skills WHERE fighter_id = ? ORDER BY skill_id", (fighter_id,)).fetchall()
    return [dict(r) for r in rows]


# --------------------------------------------------------------------------- #
# Pre-fight data
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class SkillsBaseline:
    """What the pre-fight Skills form starts from for one fighter."""

    loaded: Skills                  # the snapshot from the last in-game year, else the minimums
    has_recent_record: bool
    latest_recorded_on: str | None  # in-game date of the newest snapshot of any age, if any
    is_debut: bool = False          # no professional fights yet (0-0-0): the minimums are the real values


def _is_debut(conn: sqlite3.Connection, fighter_id: int) -> bool:
    row = conn.execute("SELECT wins, losses, draws FROM records WHERE fighter_id = ?", (fighter_id,)).fetchone()
    return row is not None and row["wins"] == row["losses"] == row["draws"] == 0


def prefight_baseline(conn: sqlite3.Connection, fighter_id: int, today: date) -> SkillsBaseline:
    row = _newest_row(conn, fighter_id)
    debut = _is_debut(conn, fighter_id)
    if row is None:
        return SkillsBaseline(Skills(), False, None, debut)
    recent = row["recorded_in_game_date"] >= game_calendar.one_year_before(today).isoformat()
    return SkillsBaseline(from_row(row) if recent else Skills(), recent, row["recorded_in_game_date"], debut)


def evaluate_update(baseline: SkillsBaseline, current: Skills) -> dict:
    """The indicator for the Skills section: {'state': 'red'|'amber'|'green', 'reason': ...} (rules above)."""
    errors = skills_errors(current)
    if errors:
        return {"state": "red", "reason": " ".join(errors)}
    if current == baseline.loaded:
        if baseline.has_recent_record:
            return {"state": "amber", "reason": f"Loaded from the record of {baseline.latest_recorded_on}; unchanged, so nothing will be saved."}
        if baseline.is_debut:
            return {"state": "green", "reason": "Debut fighter: level 0, 0 XP and no traits will be saved."}
        return {"state": "red", "reason": "No skills from the last in-game year: enter the fighter's level, XP and traits."}
    return {"state": "green", "reason": "Changed: a new skills record will be saved."}


def save_prefight_updates(conn: sqlite3.Connection, updates: list[tuple[int, Skills]], today: date) -> list[int]:
    """Save a new snapshot for each (fighter_id, skills) pair; each must evaluate to green."""
    new_ids: list[int] = []
    for fighter_id, current in updates:
        verdict = evaluate_update(prefight_baseline(conn, fighter_id, today), current)
        if verdict["state"] != "green":
            raise ValueError(f"Fighter #{fighter_id} skills: {verdict['reason']}")
        new_ids.append(add_skills(conn, fighter_id, current, today))
    return new_ids
