"""Tests for fighting tendencies (api/tendencies.py, schema version 12).

Covers the pre-fight indicator rules (red / amber / green), saving, the one-year window,
validation, atomic saves together with career statistics, and the two upgrade paths
(from version 11 and from version 1). No PySide6 needed; never touches your data/ folder.

    python tests/test_tendencies.py            (add --quiet, or -k name)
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
    TENDENCY_FIELDS, CareerStatistics, PrizefighterAPI, Tendencies,
)
from tests.helpers import World                                     # noqa: E402

VERBOSE = True
CHANGED = replace(Tendencies(), body_head=20, counter_aggressive_second_half=85)


def say(text: str) -> None:
    if VERBOSE:
        print(f"  {text}")


def verdict(w: World, fighter_id: int, values: Tendencies) -> dict:
    v = w.api.evaluate_tendency_update(w.api.get_prefight_tendency_baseline(fighter_id), values)
    say(f"{v['state']:<5}  {v['reason']}")
    return v


def count(w: World) -> int:
    with sqlite3.connect(w.api._db_path) as conn:   # test-only peek at the database
        return conn.execute("SELECT COUNT(*) FROM tendencies").fetchone()[0]


def expect_value_error(call, label: str) -> str:
    try:
        call()
    except ValueError as exc:
        say(f"{label} -> ValueError: {exc}")
        return str(exc)
    raise AssertionError(f"{label} was accepted")


# --------------------------------------------------------------------------- #
# Indicator rules
# --------------------------------------------------------------------------- #
def test_new_fighter_starts_at_50_and_is_red_until_changed():
    """No record at all: every tendency is 50, the indicator is red; any change makes it green."""
    w = World()
    try:
        f = w.fighter("US")
        base = w.api.get_prefight_tendency_baseline(f)
        assert base.loaded == Tendencies() and all(getattr(base.loaded, n) == 50 for n in TENDENCY_FIELDS)
        assert base.has_recent_record is False and base.latest_recorded_on is None
        assert w.api.get_tendencies(f) is None
        assert verdict(w, f, Tendencies())["state"] == "red"
        assert verdict(w, f, CHANGED)["state"] == "green"
        assert verdict(w, f, replace(Tendencies(), block_dodge=0))["state"] == "green"      # an edge value is fine
    finally:
        w.close()


def test_saved_record_loads_as_amber_and_changing_it_is_green():
    """After a save the form loads that record (amber); a change is green; changing it back is amber again."""
    w = World()
    try:
        f = w.fighter("US")
        w.api.save_prefight_data(tendency_updates=[(f, CHANGED)])
        base = w.api.get_prefight_tendency_baseline(f)
        assert base.loaded == CHANGED and base.has_recent_record and base.latest_recorded_on == "2026-12-07"
        assert verdict(w, f, CHANGED)["state"] == "amber"
        assert verdict(w, f, replace(CHANGED, speed_power=51))["state"] == "green"
        assert verdict(w, f, replace(CHANGED, speed_power=CHANGED.speed_power))["state"] == "amber"
        assert verdict(w, f, Tendencies())["state"] == "green"   # back to all 50 IS a change from the record
    finally:
        w.close()


def test_invalid_values_are_red():
    """Values outside 0-100 (or not whole numbers) are red, whatever else is going on."""
    w = World()
    try:
        f = w.fighter("US")
        assert verdict(w, f, replace(CHANGED, inside_outside=101))["state"] == "red"
        assert verdict(w, f, replace(CHANGED, inside_outside=-1))["state"] == "red"
        assert verdict(w, f, replace(CHANGED, inside_outside=50.5))["state"] == "red"
    finally:
        w.close()


# --------------------------------------------------------------------------- #
# The one-year window
# --------------------------------------------------------------------------- #
def test_record_exactly_one_in_game_year_old_still_loads():
    """Recorded Mon wk1 Dec 2026; on Mon wk1 Dec 2027 it is exactly a year old: still loaded (amber)."""
    w = World()
    try:
        f = w.fighter("US")
        w.api.add_tendencies(f, CHANGED)
        w.api.set_in_game_date(date(2027, 12, 6))
        base = w.api.get_prefight_tendency_baseline(f)
        assert base.has_recent_record and base.loaded == CHANGED
        assert verdict(w, f, CHANGED)["state"] == "amber"
    finally:
        w.close()


def test_record_older_than_a_year_is_ignored_and_values_start_at_50():
    """One game date later (Fri wk1 Dec 2027) the record is too old: 50s, red, but its date is still reported."""
    w = World()
    try:
        f = w.fighter("US")
        w.api.add_tendencies(f, CHANGED)
        w.api.set_in_game_date(date(2027, 12, 10))
        base = w.api.get_prefight_tendency_baseline(f)
        assert base.loaded == Tendencies() and not base.has_recent_record
        assert base.latest_recorded_on == "2026-12-07"
        assert verdict(w, f, Tendencies())["state"] == "red"
        assert verdict(w, f, CHANGED)["state"] == "green"   # re-entering the same old values is a valid update
        assert w.api.get_tendencies(f) == CHANGED           # the newest record of any age is still readable
    finally:
        w.close()


# --------------------------------------------------------------------------- #
# Saving
# --------------------------------------------------------------------------- #
def test_history_is_append_only_and_dated_twice():
    """Two saves give two rows, oldest first, each with the in-game and the real date."""
    w = World()
    try:
        f = w.fighter("US")
        w.api.save_prefight_data(tendency_updates=[(f, CHANGED)])
        w.api.set_in_game_date(date(2026, 12, 11))
        second = replace(CHANGED, cautious_reckless_first_half=10)
        w.api.save_prefight_data(tendency_updates=[(f, second)])
        history = w.api.get_tendency_history(f)
        for row in history:
            say(f"#{row['tendency_id']} in-game {row['recorded_in_game_date']}, real {row['recorded_real_date']}, "
                f"body/head {row['body_head']}, cautious/reckless 1st half {row['cautious_reckless_first_half']}")
        assert [r["recorded_in_game_date"] for r in history] == ["2026-12-07", "2026-12-11"]
        assert all(r["recorded_real_date"] == date.today().isoformat() for r in history)
        assert history[0]["cautious_reckless_first_half"] == 50 and history[1]["cautious_reckless_first_half"] == 10
        assert w.api.get_tendencies(f) == second
    finally:
        w.close()


def test_saving_unchanged_values_is_refused():
    """The API re-checks: an amber (unchanged) or red update can't be saved, and nothing is written."""
    w = World()
    try:
        f = w.fighter("US")
        expect_value_error(lambda: w.api.save_prefight_data(tendency_updates=[(f, Tendencies())]), "all 50, no record")
        w.api.save_prefight_data(tendency_updates=[(f, CHANGED)])
        expect_value_error(lambda: w.api.save_prefight_data(tendency_updates=[(f, CHANGED)]), "unchanged record")
        assert count(w) == 1
    finally:
        w.close()


def test_career_and_tendencies_save_together_or_not_at_all():
    """One bad section (blue's tendencies unchanged) means NOTHING is saved, not even the good career numbers."""
    w = World()
    try:
        red, blue = w.fighter("US"), w.fighter("GB")
        careers_before = len(w.api.get_career_statistics_history(red))
        expect_value_error(lambda: w.api.save_prefight_data(
            career_updates=[(red, CareerStatistics(punches_thrown=500, punches_landed=200))],
            tendency_updates=[(red, CHANGED), (blue, Tendencies())],
        ), "mixed save with one red section")
        assert count(w) == 0 and len(w.api.get_career_statistics_history(red)) == careers_before
        ids = w.api.save_prefight_data(
            career_updates=[(red, CareerStatistics(punches_thrown=500, punches_landed=200))],
            tendency_updates=[(red, CHANGED), (blue, replace(CHANGED, body_head=90))],
        )
        say(f"good save -> {ids}")
        assert len(ids["career_statistics"]) == 1 and len(ids["tendencies"]) == 2
    finally:
        w.close()


def test_add_tendencies_validates_everything():
    """Out-of-range values are all reported at once with readable names; unknown fighters are refused."""
    w = World()
    try:
        f = w.fighter("US")
        message = expect_value_error(
            lambda: w.api.add_tendencies(f, replace(Tendencies(), body_head=-5, cautious_reckless_second_half=150)),
            "two bad values")
        assert "Body vs Head" in message and "Cautious vs Reckless (second half)" in message
        expect_value_error(lambda: w.api.add_tendencies(9999, Tendencies()), "unknown fighter")
        assert count(w) == 0
    finally:
        w.close()


def test_database_check_backs_up_the_range():
    """Even bypassing the API, SQLite refuses a value above 100."""
    w = World()
    try:
        f = w.fighter("US")
        cols = ", ".join(TENDENCY_FIELDS)
        with sqlite3.connect(w.api._db_path) as conn:
            try:
                conn.execute(f"INSERT INTO tendencies (fighter_id, {cols}, recorded_in_game_date, recorded_real_date) "
                             f"VALUES (?, {', '.join(['101'] + ['50'] * (len(TENDENCY_FIELDS) - 1))}, '2026-12-07', '2026-12-11')", (f,))
            except sqlite3.IntegrityError as exc:
                say(f"direct insert of 101 -> IntegrityError: {exc}")
            else:
                raise AssertionError("SQLite accepted 101")
    finally:
        w.close()


# --------------------------------------------------------------------------- #
# Upgrading an existing database
# --------------------------------------------------------------------------- #
def _fresh_table_sql() -> dict[str, str]:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "fresh.db"
        database.initialize(path)
        with sqlite3.connect(path) as conn:
            rows = conn.execute("SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL").fetchall()
        return dict(rows)


def _reopen_and_compare(w: World, label: str) -> None:
    PrizefighterAPI(w.api.data_dir)   # the constructor runs the migration
    with sqlite3.connect(w.api._db_path) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        upgraded = dict(conn.execute("SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL").fetchall())
    fresh = _fresh_table_sql()
    say(f"{label}: now version {version}; tendencies table and index present: "
        f"{'tendencies' in upgraded and 'idx_tendencies_fighter' in upgraded}")
    assert version == database.SCHEMA_VERSION >= 12
    for name in ("tendencies", "idx_tendencies_fighter"):
        assert upgraded.get(name) == fresh[name], f"{name} differs from a fresh database"


def test_upgrade_from_version_11_keeps_data():
    """A version-11 database (no tendencies table) gains it on startup; fighters and career rows are untouched."""
    w = World()
    try:
        f = w.fighter("US", fans=1234)
        with sqlite3.connect(w.api._db_path) as conn:
            conn.execute("DROP TABLE tendencies")                 # also drops its index
            conn.execute("DROP TABLE IF EXISTS skills")           # (version 13) did not exist at 11 either
            conn.execute("DROP TABLE IF EXISTS attributes")       # (version 14) nor this
            for _t in ("bout_aftermath", "bout_punch_stats", "bout_scorecards", "bout_results"): conn.execute(f"DROP TABLE IF EXISTS {_t}")  # (version 17)
            conn.execute("DROP TABLE IF EXISTS bout_prefight")       # (version 16) did not exist then
            conn.execute("DROP TABLE IF EXISTS prefight_profiles")  # (version 15) did not exist then
            conn.execute("PRAGMA user_version = 11")
        _reopen_and_compare(w, "from v11")
        assert w.api.get_fighter(f)["last_name"].startswith("Fighter")
        assert w.api.get_career_statistics(f).total_fans == 1234
        assert w.api.get_prefight_tendency_baseline(f).has_recent_record is False
        w.api.add_tendencies(f, CHANGED)                          # and the new table works
    finally:
        w.close()


def test_upgrade_from_version_1():
    """A version-1 database (fighters, countries, weight classes, game state only) upgrades all the way up."""
    w = World()
    try:
        f = w.fighter("US")
        db = w.api._db_path
        with sqlite3.connect(db) as conn:
            conn.execute("PRAGMA foreign_keys = OFF")
            keep = {"fighters", "countries", "weight_classes", "game_state", "sqlite_sequence"}
            for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
                if name not in keep:
                    conn.execute(f"DROP TABLE {name}")
            # version 1 had no retirement columns: rebuild fighters without them
            cols = [r[1] for r in conn.execute("PRAGMA table_info(fighters)") if not r[1].startswith("retired_")]
            sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'fighters'").fetchone()[0]
            sql = "\n".join(line for line in sql.splitlines() if "retired_" not in line)
            conn.execute("ALTER TABLE fighters RENAME TO fighters_old")
            conn.execute(sql)
            conn.execute(f"INSERT INTO fighters ({', '.join(cols)}) SELECT {', '.join(cols)} FROM fighters_old")
            conn.execute("DROP TABLE fighters_old")
            conn.execute("PRAGMA user_version = 1")
        _reopen_and_compare(w, "from v1")
        assert w.api.get_fighter(f)["is_active"] == 1
        w.api.add_tendencies(f, CHANGED)
    finally:
        w.close()


# --------------------------------------------------------------------------- #
# Runner
# --------------------------------------------------------------------------- #
def main() -> int:
    global VERBOSE
    parser = argparse.ArgumentParser(description="Tests for fighting tendencies")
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
