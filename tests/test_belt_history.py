"""Tests for the belt history (api/champions.py, schema version 19).

Covers: vacating logs the in-game and real dates; retiring a champion retires them, vacates every belt
and logs it; nothing is vacated on a Saturday (Vacate, retiring a champion, set_champion(None)), while a
title change on a Saturday is fine; set_champion logs REPLACED + CROWNED and ignores a no-change; deleting
a division keeps its history; reigns and their length; the database CHECKs; and the upgrades from
version 18 (current champions back-filled, inferred from the rankings) and from version 1.
No PySide6 needed; never touches data/.

    python tests/test_belt_history.py            (add --quiet, or -k name)
"""

from __future__ import annotations
from datetime import date
from pathlib import Path

import argparse
import sqlite3
import sys
import tempfile
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # so `api` can be imported from anywhere

from api import database                                            # noqa: E402
from api.PrizeFighterAPI import NewFighter, PrizefighterAPI         # noqa: E402
from tests.helpers import World                                     # noqa: E402

VERBOSE = True
MONDAY, SATURDAY = date(2026, 12, 7), date(2026, 12, 12)
TODAY_REAL = date.today().isoformat()


def say(text: str) -> None:
    if VERBOSE:
        print(f"  {text}")


def refused(call, *args, contains: str = "") -> str:
    try:
        call(*args)
    except ValueError as exc:
        say(f"refused: {exc}")
        assert contains in str(exc), str(exc)
        return str(exc)
    raise AssertionError("expected a ValueError")


def middleweight(w: World) -> int:
    return next(c["weight_class_id"] for c in w.api.get_weight_classes() if c["name"] == "Middleweight")


# --------------------------------------------------------------------------- #
def test_vacating_records_both_dates():
    """Crown on Monday 7 Dec, vacate on Friday 18 Dec: two rows, both dates, a closed 11-day reign."""
    w = World()
    try:
        champ = w.fighter("US")
        w.api.set_champion(w.welterweight, champ)
        w.api.set_in_game_date(date(2026, 12, 18))
        w.api.vacate_belt(w.welterweight, champ)
        history = w.api.get_belt_history(w.welterweight)
        for e in history:
            say(f"{e['event']:<8} {e['reason'] or '':<9} {e['fighter_name']}  in-game {e['in_game_date']}  real {e['real_date']}")
        assert [(e["event"], e["reason"], e["in_game_date"]) for e in history] == [
            ("CROWNED", None, "2026-12-07"), ("VACATED", "VACATED", "2026-12-18")]
        assert all(e["real_date"] == TODAY_REAL and not e["inferred"] for e in history)
        assert history[0]["weight_class_name"] == "Welterweight"
        assert w.api.get_champion(w.welterweight)["fighter_id"] is None
        (reign,) = w.api.get_reigns(w.welterweight)
        say(f"reign: {reign['started_in_game_date']} -> {reign['ended_in_game_date']} ({reign['days']} days, {reign['end_reason']})")
        assert reign["days"] == 11 and reign["end_reason"] == "VACATED" and reign["ended_real_date"] == TODAY_REAL
        refused(w.api.vacate_belt, w.welterweight, champ, contains="doesn't currently hold")   # nothing to vacate now
    finally:
        w.close()


def test_retiring_a_champion_retires_and_vacates_every_belt():
    """A two-belt champion retires: status retired, both belts vacant, two VACATED (RETIRED) rows."""
    w = World()
    try:
        champ = w.fighter("US")
        w.api.set_champion(w.welterweight, champ)
        w.api.set_champion(middleweight(w), champ)
        w.api.set_in_game_date(date(2026, 12, 14))
        w.api.retire_fighter(champ)
        fighter = w.api.get_fighter(champ)
        say(f"retired {fighter['retired_in_game_date']} (real {fighter['retired_real_date']}); belts held: {w.api.get_belts_held(champ)}")
        assert fighter["retired_in_game_date"] == "2026-12-14" and w.api.get_belts_held(champ) == []
        vacated = [e for e in w.api.get_belt_history(fighter_id=champ) if e["event"] == "VACATED"]
        assert sorted(e["weight_class_name"] for e in vacated) == ["Middleweight", "Welterweight"]
        assert all(e["reason"] == "RETIRED" and e["in_game_date"] == "2026-12-14" for e in vacated)
        assert [r["end_reason"] for r in w.api.get_reigns(fighter_id=champ)] == ["RETIRED", "RETIRED"]
    finally:
        w.close()


def test_nothing_is_vacated_on_a_saturday():
    """Saturday: Vacate, retiring a champion and set_champion(None) are refused and change nothing;
    a non-champion can still retire, and a title change (set_champion to someone else) is fine."""
    w = World()
    try:
        champ, challenger, journeyman = w.fighter("US"), w.fighter("GB"), w.fighter("MX")
        w.api.set_champion(w.welterweight, champ)
        w.api.set_in_game_date(SATURDAY)
        assert w.api.get_vacate_status()[0] is False
        refused(w.api.vacate_belt, w.welterweight, champ, contains="Saturday")
        refused(w.api.retire_fighter, champ, contains="Saturday")
        refused(w.api.set_champion, w.welterweight, None, contains="Saturday")
        assert w.api.get_champion(w.welterweight)["fighter_id"] == champ
        assert w.api.get_fighter(champ)["retired_in_game_date"] is None          # the refused retirement left no trace
        assert len(w.api.get_belt_history()) == 1                                 # just the crowning
        w.api.retire_fighter(journeyman)                                          # no belt: fine on a Saturday
        w.api.set_champion(w.welterweight, challenger)                            # a title changing hands: fine
        events = [(e["event"], e["reason"], e["fighter_id"]) for e in w.api.get_belt_history()]
        say(f"after the title change: {events}")
        assert events[1:] == [("VACATED", "REPLACED", champ), ("CROWNED", None, challenger)]
        w.api.set_in_game_date(date(2026, 12, 14))
        assert w.api.get_vacate_status()[0] is True
        w.api.vacate_belt(w.welterweight, challenger)                             # Monday: fine
    finally:
        w.close()


def test_set_champion_with_no_change_logs_nothing():
    w = World()
    try:
        champ = w.fighter("US")
        w.api.set_champion(w.welterweight, champ)
        w.api.set_champion(w.welterweight, champ)
        w.api.set_champion(middleweight(w), None)                                 # already vacant
        assert len(w.api.get_belt_history()) == 1
        refused(w.api.set_champion, w.welterweight, 9999, contains="does not exist")
    finally:
        w.close()


def test_deleting_a_division_keeps_its_history():
    """The belt goes with the division, but the history keeps the name (weight_class_id becomes NULL)."""
    w = World()
    try:
        champ = w.fighter("US")
        extra = w.api.add_weight_class("Test Openweight", 999)
        w.api.set_champion(extra, champ)
        w.api.set_in_game_date(date(2026, 12, 14))
        w.api.delete_weight_class(extra)
        history = w.api.get_belt_history(fighter_id=champ)
        say(f"{[(e['weight_class_id'], e['weight_class_name'], e['event'], e['reason']) for e in history]}")
        assert [(e["weight_class_id"], e["weight_class_name"], e["reason"]) for e in history] == [
            (None, "Test Openweight", None), (None, "Test Openweight", "DIVISION_DELETED")]
        (reign,) = w.api.get_reigns(fighter_id=champ)
        assert reign["end_reason"] == "DIVISION_DELETED" and reign["days"] == 7
    finally:
        w.close()


def test_current_reign_counts_up_to_today():
    w = World()
    try:
        champ = w.fighter("US")
        w.api.set_champion(w.welterweight, champ)
        w.api.set_in_game_date(date(2027, 1, 4))
        (reign,) = w.api.get_reigns(w.welterweight)
        assert reign["ended_in_game_date"] is None and reign["end_reason"] is None and reign["days"] == 28
    finally:
        w.close()


def test_database_checks():
    """SQLite refuses an unknown event, a CROWNED row with a reason, and a VACATED row without one."""
    w = World()
    try:
        champ = w.fighter("US")
        with sqlite3.connect(w.api._db_path) as conn:
            for label, event, reason in (("unknown event", "LOST", None), ("crowned with a reason", "CROWNED", "RETIRED"),
                                         ("vacated without a reason", "VACATED", None)):
                try:
                    conn.execute("INSERT INTO belt_history (weight_class_id, weight_class_name, fighter_id, event, reason, "
                                 "in_game_date, real_date) VALUES (?, 'Welterweight', ?, ?, ?, '2026-12-07', '2026-12-16')",
                                 (w.welterweight, champ, event, reason))
                except sqlite3.IntegrityError as exc:
                    say(f"{label} -> IntegrityError: {exc}")
                else:
                    raise AssertionError(f"SQLite accepted: {label}")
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
    same = all(upgraded.get(n) == fresh[n] for n in ("belt_history", "idx_belt_history_class"))
    say(f"{label}: now version {version}; belt_history identical to a fresh database: {same}")
    assert version == database.SCHEMA_VERSION >= 19 and same


def test_upgrade_from_version_18_back_fills_current_champions():
    """Welterweight: A in December's ranking, B crowned for January and February -> B's reign is inferred
    to start on the January snapshot (its dates). Middleweight: C, never in a snapshot -> the upgrade day."""
    w = World()
    try:
        a, b = w.fighter("US"), w.fighter("GB")
        c = w.api.sign_fighter(NewFighter("Test", "Middle", "Town", "US", date(1995, 1, 1), 160, 72, "Orthodox", "Brawler"))
        w.api.set_champion(w.welterweight, a)
        w.api.record_ranking(w.welterweight, [b])
        w.api.set_in_game_date(date(2027, 1, 4))
        w.api.set_champion(w.welterweight, b)
        w.api.record_ranking(w.welterweight, [a])
        w.api.set_in_game_date(date(2027, 2, 1))
        w.api.record_ranking(w.welterweight, [a])
        w.api.set_champion(middleweight(w), c)
        with sqlite3.connect(w.api._db_path) as conn:          # turn it back into a version-18 database
            # give each snapshot its own real date (Jan -> 2026-01-01, Feb -> 2026-01-02) to see which one is used
            conn.execute("UPDATE rankings SET recorded_real_date = '2026-01-0' || game_month WHERE game_month < 10")
            conn.execute("DROP TABLE belt_history")
            conn.execute("PRAGMA user_version = 18")
        _reopen_and_compare(w, "from v18")
        history = w.api.get_belt_history()
        for e in history:
            say(f"{e['weight_class_name']:<12} {e['event']} {e['fighter_name']}  in-game {e['in_game_date']}  "
                f"real {e['real_date']}  inferred={e['inferred']}")
        assert [(e["fighter_id"], e["event"], e["in_game_date"], e["real_date"], e["inferred"]) for e in history] == [
            (b, "CROWNED", "2027-01-04", "2026-01-01", True),        # January snapshot's dates
            (c, "CROWNED", "2027-02-01", TODAY_REAL, True),          # no snapshot: the upgrade day
        ]
        w.api.set_in_game_date(date(2027, 2, 5))
        w.api.vacate_belt(w.welterweight, b)                        # new rows carry on after the back-fill
        assert w.api.get_reigns(w.welterweight)[0]["days"] == 32
    finally:
        w.close()


def test_upgrade_from_version_1():
    w = World()
    try:
        w.fighter("US")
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
        assert w.api.get_belt_history() == []
    finally:
        w.close()


# --------------------------------------------------------------------------- #
def main() -> int:
    global VERBOSE
    parser = argparse.ArgumentParser(description="Tests for the belt history")
    parser.add_argument("-k", dest="pattern", default="", help="only run tests whose name contains this text")
    parser.add_argument("--quiet", action="store_true", help="don't print details")
    args = parser.parse_args()
    VERBOSE = not args.quiet
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_") and callable(f) and args.pattern in n]
    failures = []
    for name, test in tests:
        print(f"\n{name}")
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
