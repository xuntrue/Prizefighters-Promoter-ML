"""Tests for attributes: physical and punch ratings (api/attributes.py, schema version 14).

Covers the value rules (0.5-10.0 in half steps), the red / amber / green indicator, saving and history,
the one-year window, refused and atomic saves, the database CHECK, and the two upgrade paths
(from version 13 and from version 1). No PySide6 needed; never touches your data/ folder.

    python tests/test_attributes.py            (add --quiet, or -k name)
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
    ATTRIBUTE_FIELDS, MAX_STARS, PHYSICAL_ATTRIBUTE_FIELDS, PUNCH_ATTRIBUTE_FIELDS, Attributes, PrizefighterAPI,
    Skills, attribute_field, star_rating,
)
from tests.helpers import World                                     # noqa: E402

VERBOSE = True
FIT = Attributes(8.5, 7.0, 6.5, 9.0, 10.0, 7.5, 6.0, 4.0, 3.5, 0.5, 5.0)


def say(text: str) -> None:
    if VERBOSE:
        print(f"  {text}")


def verdict(w: World, fighter_id: int, values: Attributes) -> str:
    v = w.api.evaluate_attributes_update(w.api.get_prefight_attributes_baseline(fighter_id), values)
    say(f"{v['state']:<5}  {v['reason']}")
    return v["state"]


def expect_value_error(call, label: str) -> str:
    try:
        call()
    except ValueError as exc:
        say(f"{label} -> ValueError: {exc}")
        return str(exc)
    raise AssertionError(f"{label} was accepted")


def count(w: World) -> int:
    with sqlite3.connect(w.api._db_path) as conn:   # test-only peek at the database
        return conn.execute("SELECT COUNT(*) FROM attributes").fetchone()[0]


# --------------------------------------------------------------------------- #
# The rules
# --------------------------------------------------------------------------- #
def test_fields_follow_the_two_label_lists():
    """Eleven fields: five physical, then six punches, named after their labels."""
    say(f"fields: {', '.join(ATTRIBUTE_FIELDS)}")
    assert ATTRIBUTE_FIELDS == tuple(attribute_field(x) for x in PHYSICAL_ATTRIBUTE_FIELDS + PUNCH_ATTRIBUTE_FIELDS)
    assert len(ATTRIBUTE_FIELDS) == 11 and Attributes() == Attributes(*([0.5] * 11))


def test_star_rating():
    """Sum of the 11 attributes / 17.5, capped at 6 (not rounded): FIT sums to 67.5 -> 3.857 stars."""
    assert abs(star_rating(FIT) - 67.5 / 17.5) < 1e-9
    assert abs(star_rating(Attributes()) - 11 * 0.5 / 17.5) < 1e-9                      # a new fighter: 0.31 stars
    assert 5.97 < star_rating(Attributes(*[9.5] * 11)) < MAX_STARS                     # 104.5 -> 5.97: just short
    assert abs(star_rating(Attributes(*[9.5] * 10, 10.0)) - 105 / 17.5) < 1e-9           # 105 points = exactly 6
    assert star_rating(Attributes(*[10.0] * 11)) == MAX_STARS                            # 110 / 17.5 = 6.29, capped
    say(f"FIT {star_rating(FIT):.3f}, new fighter {star_rating(Attributes()):.3f}, all 10s {star_rating(Attributes(*[10.0] * 11))}")


def test_value_rules():
    """0.5 to 10.0 in steps of 0.5; whole numbers are fine (7 = 7.0); 0, 10.5, 7.3 and text are red."""
    w = World()
    try:
        f = w.fighter("US")
        assert verdict(w, f, replace(Attributes(), chin=10.0)) == "green"
        assert verdict(w, f, replace(Attributes(), chin=7)) == "green"
        for bad in (0.0, 10.5, 7.3, -1.0, float("nan"), "7"):
            assert verdict(w, f, replace(Attributes(), chin=bad)) == "red", bad
    finally:
        w.close()


# --------------------------------------------------------------------------- #
# Indicator and saving
# --------------------------------------------------------------------------- #
def test_new_fighter_starts_at_0_5_and_saved_record_loads_as_amber():
    """No record: all 0.5, red. Saved: loads exactly (halves survive), amber; a change is green."""
    w = World()
    try:
        f = w.fighter("US")
        base = w.api.get_prefight_attributes_baseline(f)
        assert base.loaded == Attributes() and not base.has_recent_record and w.api.get_attributes(f) is None
        assert verdict(w, f, Attributes()) == "red"
        w.api.save_prefight_data(attribute_updates=[(f, FIT)])
        assert w.api.get_attributes(f) == FIT
        assert verdict(w, f, FIT) == "amber"
        assert verdict(w, f, replace(FIT, stamina=5.5)) == "green"      # attributes may go down
        w.api.save_prefight_data(attribute_updates=[(f, replace(FIT, stamina=5.5))])
        history = w.api.get_attributes_history(f)
        say(f"history stamina: {[r['stamina'] for r in history]}, dates {[r['recorded_in_game_date'] for r in history]}")
        assert [r["stamina"] for r in history] == [6.5, 5.5]
    finally:
        w.close()


def test_record_older_than_a_year_is_ignored():
    """Exactly a year old still loads; one game date later the form starts at 0.5 again (red)."""
    w = World()
    try:
        f = w.fighter("US")
        w.api.add_attributes(f, FIT)
        w.api.set_in_game_date(date(2027, 12, 6))
        assert w.api.get_prefight_attributes_baseline(f).loaded == FIT
        w.api.set_in_game_date(date(2027, 12, 10))
        base = w.api.get_prefight_attributes_baseline(f)
        assert base.loaded == Attributes() and base.latest_recorded_on == "2026-12-07"
        assert verdict(w, f, Attributes()) == "red"
    finally:
        w.close()


def test_refused_and_atomic_saves():
    """Unchanged or invalid saves are refused; a bad attributes section stops the skills save too."""
    w = World()
    try:
        f = w.fighter("US")
        expect_value_error(lambda: w.api.save_prefight_data(attribute_updates=[(f, Attributes())]), "unchanged 0.5s")
        expect_value_error(lambda: w.api.save_prefight_data(
            skill_updates=[(f, Skills(1, 0))], attribute_updates=[(f, replace(FIT, jab=7.3))]),
            "good skills + bad attributes")
        assert count(w) == 0 and w.api.get_skills(f) is None
        expect_value_error(lambda: w.api.add_attributes(9999, FIT), "unknown fighter")
    finally:
        w.close()


def test_database_check_backs_up_the_rules():
    """Bypassing the API, SQLite still refuses 7.3, 0.0 and 10.5."""
    w = World()
    try:
        f = w.fighter("US")
        cols = ", ".join(ATTRIBUTE_FIELDS)
        with sqlite3.connect(w.api._db_path) as conn:
            for bad in (7.3, 0.0, 10.5):
                try:
                    conn.execute(f"INSERT INTO attributes (fighter_id, {cols}, recorded_in_game_date, recorded_real_date) "
                                 f"VALUES (?, ?, {', '.join(['5.0'] * 10)}, '2026-12-07', '2026-12-11')", (f, bad))
                except sqlite3.IntegrityError as exc:
                    say(f"strength {bad} -> IntegrityError: {str(exc)[:80]}")
                else:
                    raise AssertionError(f"SQLite accepted strength {bad}")
    finally:
        w.close()


# --------------------------------------------------------------------------- #
# Upgrading an existing database
# --------------------------------------------------------------------------- #
def _reopen_and_compare(w: World, label: str) -> None:
    PrizefighterAPI(w.api.data_dir)   # the constructor runs the migration
    with sqlite3.connect(w.api._db_path) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        upgraded = dict(conn.execute("SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL").fetchall())
    with tempfile.TemporaryDirectory() as tmp:
        database.initialize(Path(tmp) / "fresh.db")
        with sqlite3.connect(Path(tmp) / "fresh.db") as conn:
            fresh = dict(conn.execute("SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL").fetchall())
    say(f"{label}: now version {version}; attributes table identical to a fresh database: "
        f"{upgraded.get('attributes') == fresh['attributes']}")
    assert version == database.SCHEMA_VERSION >= 14
    for name in ("attributes", "idx_attributes_fighter", "skills", "tendencies"):
        assert upgraded.get(name) == fresh[name], f"{name} differs from a fresh database"


def test_upgrade_from_version_13_keeps_data():
    """A version-13 database gains the attributes table; its skills stay."""
    w = World()
    try:
        f = w.fighter("US")
        w.api.add_skills(f, Skills(4, 120))
        with sqlite3.connect(w.api._db_path) as conn:
            conn.execute("DROP TABLE attributes")
            for _t in ("bout_aftermath", "bout_punch_stats", "bout_scorecards", "bout_results"): conn.execute(f"DROP TABLE IF EXISTS {_t}")  # (version 17)
            conn.execute("DROP TABLE IF EXISTS bout_prefight")       # (version 16) did not exist then
            conn.execute("DROP TABLE IF EXISTS prefight_profiles")  # (version 15) did not exist then
            conn.execute("PRAGMA user_version = 13")
        _reopen_and_compare(w, "from v13")
        assert w.api.get_skills(f) == Skills(4, 120)
        w.api.add_attributes(f, FIT)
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
        w.api.add_attributes(f, FIT)
    finally:
        w.close()


# --------------------------------------------------------------------------- #
# Runner
# --------------------------------------------------------------------------- #
def main() -> int:
    global VERBOSE
    parser = argparse.ArgumentParser(description="Tests for attributes")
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
