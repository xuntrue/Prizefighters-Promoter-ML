"""Tests for skills: level, XP and signature traits (api/skills.py, schema version 13).

Covers the XP rules per level (and the full bar at level 10), the trait rules (groups in order, names,
trait levels and the full bar at trait level 5), the red / amber / green indicator, saving, the
one-year window, the database CHECKs and the two upgrade paths (from version 12 and from version 1).
No PySide6 needed; never touches your data/ folder.

    python tests/test_skills.py            (add --quiet, or -k name)
"""

from __future__ import annotations
from dataclasses import replace
from datetime import date
from pathlib import Path

import argparse
import sqlite3
import sys
import tempfile
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # so `api` can be imported from anywhere

from api import database                                            # noqa: E402
from api.PrizeFighterAPI import (                                   # noqa: E402
    FighterRecord, NewFighter, PrizefighterAPI, SignatureTrait, Skills, Tendencies, gain_xp, max_xp_for_level,
    xp_bar_length,
)
from tests.helpers import World                                     # noqa: E402

VERBOSE = True
NONE4 = (None, None, None, None)
VETERAN = Skills(6, 420, (SignatureTrait("Heart", 3, 6), SignatureTrait("Iron Jaw", 5, 10), None, None))


def say(text: str) -> None:
    if VERBOSE:
        print(f"  {text}")


def errors(w: World, skills: Skills) -> list[str]:
    found = w.api.skills_errors(skills)
    say(f"{'OK   ' if not found else 'ERROR'} {describe(skills)}" + (f"  -> {' | '.join(found)}" if found else ""))
    return found


def describe(s: Skills) -> str:
    traits = ", ".join(f"{t.name} Lv{t.level} {t.xp}/10" if t else "-" for t in s.traits)
    return f"level {s.level}, {s.xp} XP; traits: {traits}"


def verdict(w: World, fighter_id: int, values: Skills) -> str:
    v = w.api.evaluate_skills_update(w.api.get_prefight_skills_baseline(fighter_id), values)
    say(f"{v['state']:<5}  {v['reason']}")
    return v["state"]


def expect_value_error(call, label: str) -> str:
    try:
        call()
    except ValueError as exc:
        say(f"{label} -> ValueError: {exc}")
        return str(exc)
    raise AssertionError(f"{label} was accepted")


def veteran(w: World, record: FighterRecord = FighterRecord(5, 3, 2, 1)) -> int:
    """A fighter who has already fought (World.fighter signs debut fighters, 0-0-0)."""
    w._count += 1
    return w.api.sign_fighter(NewFighter(
        "Vet", f"Eran{w._count:02d}", "Somewhere", "US", date(1990, 1, 1 + w._count), 147, 66, "Orthodox", "Brawler",
        record=record,
    ))


def count(w: World) -> int:
    with sqlite3.connect(w.api._db_path) as conn:   # test-only peek at the database
        return conn.execute("SELECT COUNT(*) FROM skills").fetchone()[0]


# --------------------------------------------------------------------------- #
# The rules
# --------------------------------------------------------------------------- #
def test_xp_bar_lengths():
    """The bar is 100 x (level + 1) long; at level 10 it stays at 1000."""
    lengths = [xp_bar_length(level) for level in range(11)]
    say(f"bar length by level 0-10: {lengths}")
    assert [max_xp_for_level(level) for level in range(10)] == lengths[:10] == [100 * (n + 1) for n in range(10)]
    assert lengths[10] == 1000


def test_gain_xp():
    """XP past the end of the bar levels up and carries over (several levels at once if needed); a full bar
    is allowed; level 10 keeps a full bar (extra is lost); traits are untouched."""
    traits = (SignatureTrait("Heart", 2, 3), None, None, None)
    cases = [
        ((0, 80), 20, (0, 100)),        # exactly full: no level-up (the bar may be full)
        ((0, 80), 50, (1, 30)),         # 130 > 100: level 1 with 30
        ((2, 50), 300, (3, 50)),        # 350 > 300: level 3 with 50
        ((0, 0), 450, (2, 150)),        # 450 - 100 = 350 > 200 -> 150 at level 2 (two level-ups)
        ((9, 900), 150, (10, 1000)),    # reaching level 10: bar full, the extra 50 lost
        ((10, 1000), 500, (10, 1000)),  # already at the top: unchanged
        ((4, 10), 0, (4, 10)),
    ]
    for (level, xp), gained, expected in cases:
        after = gain_xp(Skills(level, xp, traits), gained)
        say(f"level {level} {xp} XP + {gained} -> level {after.level} {after.xp} XP")
        assert (after.level, after.xp) == expected and after.traits == traits
    try:
        gain_xp(Skills(1, 0), -5)
    except ValueError:
        pass
    else:
        raise AssertionError("negative XP accepted")


def test_experience_rules():
    """XP from 0 to the bar's length (inclusive); at level 10 exactly 1000; levels 0-10 only."""
    w = World()
    try:
        assert not errors(w, Skills(0, 0, NONE4))            # a debut fighter
        assert not errors(w, Skills(0, 100, NONE4))          # a full bar not yet levelled up
        assert errors(w, Skills(0, 101, NONE4))
        assert not errors(w, Skills(9, 1000, NONE4))
        assert not errors(w, Skills(10, 1000, NONE4))
        assert errors(w, Skills(10, 999, NONE4))             # the top level's bar stays full
        assert errors(w, Skills(11, 1000, NONE4)) and errors(w, Skills(-1, 0, NONE4)) and errors(w, Skills(3, -5, NONE4))
    finally:
        w.close()


def test_trait_rules():
    """Groups in order, names from the right group, levels 1-5, XP 0-10, and 10/10 at level 5."""
    w = World()
    try:
        heart = SignatureTrait("Heart", 1, 0)
        assert not errors(w, Skills(2, 0, (heart, SignatureTrait("Evasive", 2, 9), SignatureTrait("Exhaust"), SignatureTrait("Liver Shot"))))
        assert errors(w, Skills(2, 0, (None, SignatureTrait("Evasive"), None, None)))           # gap: group 1 empty
        assert errors(w, Skills(2, 0, (heart, None, SignatureTrait("Exhaust"), None)))           # gap: group 2 empty
        assert errors(w, Skills(2, 0, (SignatureTrait("Evasive"), None, None, None)))           # a group 2 trait in group 1
        assert errors(w, Skills(2, 0, (SignatureTrait("Heart", 0, 0), None, None, None)))       # trait level 0
        assert errors(w, Skills(2, 0, (SignatureTrait("Heart", 6, 10), None, None, None)))      # trait level 6
        assert errors(w, Skills(2, 0, (SignatureTrait("Heart", 2, 11), None, None, None)))      # trait XP 11
        assert errors(w, Skills(2, 0, (SignatureTrait("Heart", 5, 9), None, None, None)))       # level 5 must be 10/10
        assert not errors(w, Skills(2, 0, (SignatureTrait("Heart", 5, 10), None, None, None)))
        assert errors(w, Skills(2, 0, (heart, None, None)))                                      # three slots, not four
    finally:
        w.close()


# --------------------------------------------------------------------------- #
# Indicator and saving
# --------------------------------------------------------------------------- #
def test_new_fighter_starts_at_the_minimums_and_is_red_until_changed():
    """No record: level 0, 0 XP, no traits, red. Any allowed change is green; a broken rule is red."""
    w = World()
    try:
        f = veteran(w)
        base = w.api.get_prefight_skills_baseline(f)
        assert base.loaded == Skills() == Skills(0, 0, NONE4) and not base.has_recent_record
        assert w.api.get_skills(f) is None
        assert verdict(w, f, Skills()) == "red"
        assert verdict(w, f, Skills(0, 40, NONE4)) == "green"
        assert verdict(w, f, Skills(0, 400, NONE4)) == "red"
    finally:
        w.close()


def test_saved_record_round_trips_and_loads_as_amber():
    """Traits come back exactly as saved; unchanged is amber; changing one trait's XP is green."""
    w = World()
    try:
        f = w.fighter("US")
        w.api.save_prefight_data(skill_updates=[(f, VETERAN)])
        assert w.api.get_skills(f) == VETERAN
        row = w.api.get_skills_history(f)[0]
        say(f"stored row: level {row['level']}, xp {row['xp']}, trait_1 {row['trait_1']} Lv{row['trait_1_level']} "
            f"{row['trait_1_xp']}, trait_2 {row['trait_2']}, trait_3 {row['trait_3']} / {row['trait_3_level']}")
        assert row["trait_3"] is None and row["trait_3_level"] is None and row["trait_3_xp"] is None
        assert verdict(w, f, VETERAN) == "amber"
        changed = replace(VETERAN, traits=(SignatureTrait("Heart", 3, 7),) + VETERAN.traits[1:])
        assert verdict(w, f, changed) == "green"
        w.api.save_prefight_data(skill_updates=[(f, changed)])
        assert [r["trait_1_xp"] for r in w.api.get_skills_history(f)] == [6, 7]   # history kept, oldest first
    finally:
        w.close()


def test_record_older_than_a_year_is_ignored():
    """A record older than an in-game year: the form starts at the minimums (red), its date still known."""
    w = World()
    try:
        f = veteran(w)
        w.api.add_skills(f, VETERAN)
        w.api.set_in_game_date(date(2027, 12, 6))
        assert w.api.get_prefight_skills_baseline(f).has_recent_record        # exactly a year: still recent
        w.api.set_in_game_date(date(2027, 12, 10))
        base = w.api.get_prefight_skills_baseline(f)
        assert base.loaded == Skills() and not base.has_recent_record and base.latest_recorded_on == "2026-12-07"
        assert verdict(w, f, Skills()) == "red" and verdict(w, f, VETERAN) == "green"
    finally:
        w.close()


def test_unchanged_or_invalid_saves_are_refused_and_saves_are_atomic():
    """Saving an unchanged record is refused; one bad section stops tendencies being saved too."""
    w = World()
    try:
        f = veteran(w)
        expect_value_error(lambda: w.api.save_prefight_data(skill_updates=[(f, Skills())]), "unchanged minimums")
        expect_value_error(lambda: w.api.save_prefight_data(
            tendency_updates=[(f, replace(Tendencies(), body_head=10))],
            skill_updates=[(f, Skills(10, 999, NONE4))]), "good tendencies + bad skills")
        assert count(w) == 0 and w.api.get_tendencies(f) is None
        expect_value_error(lambda: w.api.add_skills(9999, VETERAN), "unknown fighter")
    finally:
        w.close()


def test_database_checks_back_up_the_rules():
    """Bypassing the API, SQLite still refuses: a trait gap, level 10 below 1000 XP, an unknown trait, level 5 below 10/10."""
    w = World()
    try:
        f = w.fighter("US")
        cases = {
            "gap (trait 2 without trait 1)": "level, xp, trait_2, trait_2_level, trait_2_xp) VALUES (?, 1, 0, 'Evasive', 1, 0",
            "level 10 with 999 XP": "level, xp) VALUES (?, 10, 999",
            "unknown trait": "level, xp, trait_1, trait_1_level, trait_1_xp) VALUES (?, 1, 0, 'Lucky', 1, 0",
            "trait level 5 at 9/10": "level, xp, trait_1, trait_1_level, trait_1_xp) VALUES (?, 1, 0, 'Heart', 5, 9",
            "trait without a level": "level, xp, trait_1) VALUES (?, 1, 0, 'Heart'",
            "level 2 with 301 XP": "level, xp) VALUES (?, 2, 301",
        }
        with sqlite3.connect(w.api._db_path) as conn:
            for label, sql in cases.items():
                cols, values = sql.split(") VALUES (")
                try:
                    conn.execute(f"INSERT INTO skills (fighter_id, {cols}, recorded_in_game_date, recorded_real_date) "
                                 f"VALUES ({values}, '2026-12-07', '2026-12-11')", (f,))
                except sqlite3.IntegrityError as exc:
                    say(f"{label} -> IntegrityError: {str(exc)[:90]}")
                else:
                    raise AssertionError(f"SQLite accepted: {label}")
    finally:
        w.close()


def test_debut_fighter_can_save_the_minimums():
    """A debut fighter (0-0-0) really is level 0 with no traits: unchanged is GREEN and can be saved.
    A loss, a win or a draw on the record ends the exception."""
    w = World()
    try:
        debut = w.fighter("US")
        assert w.api.get_prefight_skills_baseline(debut).is_debut
        assert verdict(w, debut, Skills()) == "green"
        w.api.save_prefight_data(skill_updates=[(debut, Skills())])
        assert w.api.get_skills(debut) == Skills()
        assert verdict(w, debut, Skills()) == "amber"                 # saved and recent: nothing new to save
        for record in (FighterRecord(0, 0, 1, 0), FighterRecord(0, 0, 0, 1), FighterRecord(1, 0, 0, 0)):   # (wins, ko, losses, draws)
            f = veteran(w, record)
            assert not w.api.get_prefight_skills_baseline(f).is_debut
            assert verdict(w, f, Skills()) == "red", record
    finally:
        w.close()


# --------------------------------------------------------------------------- #
# Upgrading an existing database
# --------------------------------------------------------------------------- #
def _fresh_sql() -> dict[str, str]:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "fresh.db"
        database.initialize(path)
        with sqlite3.connect(path) as conn:
            return dict(conn.execute("SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL").fetchall())


def _reopen_and_compare(w: World, label: str) -> None:
    PrizefighterAPI(w.api.data_dir)   # the constructor runs the migration
    with sqlite3.connect(w.api._db_path) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        upgraded = dict(conn.execute("SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL").fetchall())
    fresh = _fresh_sql()
    say(f"{label}: now version {version}; skills table identical to a fresh database: "
        f"{upgraded.get('skills') == fresh['skills']}")
    assert version == database.SCHEMA_VERSION >= 13
    for name in ("skills", "idx_skills_fighter", "tendencies", "idx_tendencies_fighter"):
        assert upgraded.get(name) == fresh[name], f"{name} differs from a fresh database"


def test_upgrade_from_version_12_keeps_data():
    """A version-12 database (tendencies but no skills) gains the skills table; tendencies stay."""
    w = World()
    try:
        f = w.fighter("US")
        w.api.add_tendencies(f, replace(Tendencies(), body_head=5))
        with sqlite3.connect(w.api._db_path) as conn:
            conn.execute("DROP TABLE skills")
            conn.execute("DROP TABLE IF EXISTS attributes")       # (version 14) did not exist at 12 either
            for _t in ("bout_aftermath", "bout_punch_stats", "bout_scorecards", "bout_results"): conn.execute(f"DROP TABLE IF EXISTS {_t}")  # (version 17)
            conn.execute("DROP TABLE IF EXISTS bout_prefight")       # (version 16) did not exist then
            conn.execute("DROP TABLE IF EXISTS prefight_profiles")  # (version 15) nor this
            conn.execute("PRAGMA user_version = 12")
        _reopen_and_compare(w, "from v12")
        assert w.api.get_tendencies(f).body_head == 5
        w.api.add_skills(f, VETERAN)
        assert w.api.get_skills(f) == VETERAN
    finally:
        w.close()


def test_upgrade_from_version_1():
    """A version-1 database (fighters, countries, weight classes, game state only) upgrades all the way up."""
    w = World()
    try:
        f = w.fighter("US")
        with sqlite3.connect(w.api._db_path) as conn:
            conn.execute("PRAGMA foreign_keys = OFF")
            keep = {"fighters", "countries", "weight_classes", "game_state", "sqlite_sequence"}
            for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
                if name not in keep:
                    conn.execute(f"DROP TABLE {name}")
            cols = [r[1] for r in conn.execute("PRAGMA table_info(fighters)") if not r[1].startswith("retired_")]
            sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'fighters'").fetchone()[0]
            sql = "\n".join(line for line in sql.splitlines() if "retired_" not in line)
            conn.execute("ALTER TABLE fighters RENAME TO fighters_old")
            conn.execute(sql)
            conn.execute(f"INSERT INTO fighters ({', '.join(cols)}) SELECT {', '.join(cols)} FROM fighters_old")
            conn.execute("DROP TABLE fighters_old")
            conn.execute("PRAGMA user_version = 1")
        _reopen_and_compare(w, "from v1")
        w.api.add_skills(f, VETERAN)
    finally:
        w.close()


# --------------------------------------------------------------------------- #
# Runner
# --------------------------------------------------------------------------- #
def main() -> int:
    global VERBOSE
    parser = argparse.ArgumentParser(description="Tests for skills (level, XP, signature traits)")
    parser.add_argument("-k", dest="pattern", default="", help="only run tests whose name contains this text")
    parser.add_argument("--quiet", action="store_true", help="don't print details")
    args = parser.parse_args()
    VERBOSE = not args.quiet

    tests = [(n, f) for n, f in globals().items() if n.startswith("test_") and callable(f) and args.pattern in n]
    failures = []
    for name, test in tests:
        print(f"\n{name}")
        if test.__doc__:
            print(f"  {test.__doc__.strip().splitlines()[0]}")
        try:
            test()
        except Exception as exc:  # noqa: BLE001 - report every failure, keep going
            failures.append(name)
            print(f"  FAIL  {type(exc).__name__}: {exc}")
            if VERBOSE:
                traceback.print_exc()
        else:
            print("  PASS")
    print(f"\n{len(tests) - len(failures)} of {len(tests)} passed")
    if failures:
        print("failed:", ", ".join(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
