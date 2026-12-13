"""Tests for linking a bout to its pre-fight data (api/bout_prefight.py, schema version 16).

Every bout and fighter gets one `bout_prefight` row pointing at the exact rows used: written now (green)
or reused (amber). Covers the first save, reuse across two bouts, saving a bout again, refusals,
cancelling a bout, the database constraints, and the two upgrade paths (from version 15 with a
back-fill of already-saved pre-fight data, and from version 1).
No PySide6 needed; never touches your data/ folder.

    python tests/test_bout_prefight.py            (add --quiet, or -k name)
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
    Attributes, BoutResult, CareerStatistics, FighterRecord, NewBout, NewFighter, PrefightSheet, PrizefighterAPI, Skills, Tendencies,
)
from tests.helpers import World                                     # noqa: E402

VERBOSE = True
SHEET = PrefightSheet(
    career=CareerStatistics(punches_thrown=900, punches_landed=400, punches_taken=350, total_fans=5000),
    tendencies=replace(Tendencies(), body_head=70),
    skills=Skills(3, 150),
    attributes=replace(Attributes(), strength=6.5, jab=7.0),
)


def say(text: str) -> None:
    if VERBOSE:
        print(f"  {text}")


def veteran(w: World, last: str) -> int:
    return w.api.sign_fighter(NewFighter("Test", last, "Town", "US", date(1995, 1, 1 + len(last)), 147, 68,
                                         "Orthodox", "Brawler", record=FighterRecord(4, 2, 1, 0)))


def carded_bout(w: World, red: int, blue: int, saturday: date) -> int:
    bout_id = w.api.schedule_bout(NewBout(w.welterweight, red, blue, saturday, 10))
    w.api.save_card(saturday, [(bout_id, "MAIN")], 1)
    return bout_id


def link(w: World, bout_id: int, fighter_id: int) -> dict:
    return next(e for e in w.api.get_bout_prefight(bout_id) if e["fighter_id"] == fighter_id)


def show(result: dict) -> None:
    for fighter_id, outcome in result["fighters"].items():
        say(f"fighter #{fighter_id}: written {outcome['written']}, reused {outcome['reused']}")


def count(w: World, table: str) -> int:
    with sqlite3.connect(w.api._db_path) as conn:   # test-only peek at the database
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def expect_value_error(call, label: str) -> str:
    try:
        call()
    except ValueError as exc:
        say(f"{label} -> ValueError: {str(exc).splitlines()[0]}" + (" (...)" if "\n" in str(exc) else ""))
        return str(exc)
    raise AssertionError(f"{label} was accepted")


# --------------------------------------------------------------------------- #
def test_first_save_links_both_fighters_to_the_rows_written():
    """A first save writes every section and links each fighter to exactly those rows."""
    w = World()
    try:
        a, b = veteran(w, "Ann"), veteran(w, "Bo")
        bout = carded_bout(w, a, b, w.saturday)
        result = w.api.save_bout_prefight(bout, {a: SHEET, b: SHEET})
        show(result)
        assert result["changed"] and all(len(o["written"]) == 5 for o in result["fighters"].values())
        data = w.api.get_bout_prefight(bout)
        assert [e["corner"] for e in data] == ["red", "blue"] and [e["fighter_id"] for e in data] == [a, b]
        red = data[0]
        say(f"red link: profile {red['profile_id']}, attributes {red['attribute_id']}, skills {red['skill_id']}, "
            f"tendencies {red['tendency_id']}, career {red['career_stat_id']}, dated {red['recorded_in_game_date']} / {red['recorded_real_date']}")
        assert red["attributes"]["jab"] == 7.0 and red["skills"]["level"] == 3 and red["tendencies"]["body_head"] == 70
        assert red["career_statistics"]["total_fans"] == 5000 and red["profile"]["bout_id"] == bout
        assert all(red[name]["fighter_id"] == a for name in ("attributes", "skills", "tendencies", "career_statistics"))
        assert red["recorded_real_date"] == date.today().isoformat()
    finally:
        w.close()


def test_amber_sections_are_reused_by_the_next_bout():
    """Bout 2 a week later: unchanged sections are NOT written again; bout 2 points at bout 1's rows.
    A section changed for bout 2 gets a new row, and bout 1 still points at the old one."""
    w = World()
    try:
        a, b, c = veteran(w, "Ann"), veteran(w, "Bo"), veteran(w, "Cy")
        week1, week2 = w.api.get_upcoming_bout_days(2)
        bout1 = carded_bout(w, a, b, week1)
        w.api.save_bout_prefight(bout1, {a: SHEET, b: SHEET})
        w.api.set_in_game_date(week1)                              # fight night: bout 1 gets its result...
        w.api.record_bout_result(bout1, BoutResult("SIMULATED", a, "UD"))
        w.api.set_in_game_date(date.fromordinal(week2.toordinal() - 5))   # ...so A can be booked again
        bout2 = carded_bout(w, a, c, week2)
        rows_before = count(w, "tendencies")
        changed = replace(SHEET, attributes=replace(SHEET.attributes, stamina=8.0))
        result = w.api.save_bout_prefight(bout2, {a: changed, c: SHEET})
        show(result)
        assert result["fighters"][a]["written"] == ["profile", "attributes"]
        assert sorted(result["fighters"][a]["reused"]) == ["career_statistics", "skills", "tendencies"]
        first, second = link(w, bout1, a), link(w, bout2, a)
        assert second["tendency_id"] == first["tendency_id"] and second["skill_id"] == first["skill_id"]
        assert second["attribute_id"] != first["attribute_id"]
        assert first["attributes"]["stamina"] == 0.5 and second["attributes"]["stamina"] == 8.0
        assert count(w, "tendencies") == rows_before + 1          # only fighter C's first tendencies were new
    finally:
        w.close()


def test_saving_the_same_bout_again():
    """Unchanged: nothing written, changed=False. One section changed: a new row, and the bout's single
    link now points at it (the old row stays in its table)."""
    w = World()
    try:
        a, b = veteran(w, "Ann"), veteran(w, "Bo")
        bout = carded_bout(w, a, b, w.saturday)
        w.api.save_bout_prefight(bout, {a: SHEET, b: SHEET})
        old = link(w, bout, a)
        again = w.api.save_bout_prefight(bout, {a: SHEET, b: SHEET})
        show(again)
        assert again["changed"] is False and all(o["written"] == [] for o in again["fighters"].values())
        newer = replace(SHEET, skills=Skills(4, 20))
        result = w.api.save_bout_prefight(bout, {a: newer, b: SHEET})
        show(result)
        new = link(w, bout, a)
        assert result["changed"] and new["skill_id"] != old["skill_id"] and new["skills"]["level"] == 4
        assert new["bout_prefight_id"] == old["bout_prefight_id"] and count(w, "bout_prefight") == 2
        assert len(w.api.get_skills_history(a)) == 2              # the replaced row is still history
    finally:
        w.close()


def test_one_red_section_saves_nothing_for_either_fighter():
    """Blue's skills are red (a veteran, unchanged minimums): red's green sections are not written either."""
    w = World()
    try:
        a, b = veteran(w, "Ann"), veteran(w, "Bo")
        bout = carded_bout(w, a, b, w.saturday)
        message = expect_value_error(lambda: w.api.save_bout_prefight(
            bout, {a: SHEET, b: replace(SHEET, skills=Skills())}), "blue skills red")
        assert "Blue corner skills" in message
        assert count(w, "bout_prefight") == count(w, "attributes") == count(w, "prefight_profiles") == 0
    finally:
        w.close()


def test_refusals():
    """Both fighters are required (and only them); the bout must be on a card."""
    w = World()
    try:
        a, b, c = veteran(w, "Ann"), veteran(w, "Bo"), veteran(w, "Cy")
        bout = carded_bout(w, a, b, w.saturday)
        expect_value_error(lambda: w.api.save_bout_prefight(bout, {a: SHEET}), "one fighter only")
        expect_value_error(lambda: w.api.save_bout_prefight(bout, {a: SHEET, c: SHEET}), "a fighter not in the bout")
        loose = w.api.schedule_bout(NewBout(w.welterweight, c, veteran(w, "Dee"), w.api.get_upcoming_bout_days(2)[1], 6))
        expect_value_error(lambda: w.api.save_bout_prefight(loose, {}), "a bout not on a card")
        expect_value_error(lambda: w.api.save_bout_prefight(999, {}), "a bout that does not exist")
    finally:
        w.close()


def test_cancelled_bout_takes_its_links_and_profiles_but_not_the_fighters_data():
    """Card deleted and bout cancelled: its links and profiles go; the fighters' section rows stay."""
    w = World()
    try:
        a, b = veteran(w, "Ann"), veteran(w, "Bo")
        bout = carded_bout(w, a, b, w.saturday)
        w.api.save_bout_prefight(bout, {a: SHEET, b: SHEET})
        w.api.delete_card(w.api.get_card_for_date(w.saturday)["card_id"])
        w.api.cancel_bout(bout)
        assert count(w, "bout_prefight") == count(w, "prefight_profiles") == 0
        assert count(w, "skills") == 2 and w.api.get_skills(a) == SHEET.skills
    finally:
        w.close()


def test_database_constraints():
    """SQLite itself refuses a second link for the same bout and fighter, and a link to a row that doesn't exist."""
    w = World()
    try:
        a, b = veteran(w, "Ann"), veteran(w, "Bo")
        bout = carded_bout(w, a, b, w.saturday)
        w.api.save_bout_prefight(bout, {a: SHEET, b: SHEET})
        existing = link(w, bout, a)
        with sqlite3.connect(w.api._db_path) as conn:
            conn.execute("PRAGMA foreign_keys = ON")
            insert = ("INSERT INTO bout_prefight (bout_id, fighter_id, profile_id, attribute_id, skill_id, tendency_id, "
                      "career_stat_id, recorded_in_game_date, recorded_real_date) VALUES (?, ?, ?, ?, ?, ?, ?, 'x', 'y')")
            for label, values in (
                ("duplicate (bout, fighter)", (bout, a, *[existing[c] for c in ("profile_id", "attribute_id", "skill_id", "tendency_id", "career_stat_id")])),
                ("missing skills row", (bout, 999, existing["profile_id"], existing["attribute_id"], 12345, existing["tendency_id"], existing["career_stat_id"])),
            ):
                try:
                    conn.execute(insert, values)
                except sqlite3.IntegrityError as exc:
                    say(f"{label} -> IntegrityError: {exc}")
                else:
                    raise AssertionError(f"SQLite accepted: {label}")
    finally:
        w.close()


def test_bouts_are_listed_in_card_order():
    """The pre-fight list follows each card's running order (main event first), not the bout ids,
    card by card (soonest first); bouts with saved results drop out."""
    w = World()
    try:
        f = [veteran(w, name) for name in ("Ann", "Bo", "Cy", "Dee", "Ed", "Flo", "Gus", "Hal")]
        week1, week2 = w.api.get_upcoming_bout_days(2)
        b1 = w.api.schedule_bout(NewBout(w.welterweight, f[0], f[1], week1, 4))
        b2 = w.api.schedule_bout(NewBout(w.welterweight, f[2], f[3], week1, 4))
        b3 = w.api.schedule_bout(NewBout(w.welterweight, f[4], f[5], week1, 4))
        later = w.api.schedule_bout(NewBout(w.welterweight, f[6], f[7], week2, 4))
        w.api.save_card(week2, [(later, "MAIN")], 1)                        # saved first, but a week later
        w.api.save_card(week1, [(b3, "MAIN"), (b1, "COMAIN"), (b2, "UNDERCARD")], 1)
        listed = [(b["bout_id"], b["category"]) for b in w.api.get_prefight_bouts()]
        say(f"listed: {listed}")
        assert listed == [(b3, "MAIN"), (b1, "COMAIN"), (b2, "UNDERCARD"), (later, "MAIN")]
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
    say(f"{label}: now version {version}; bout_prefight identical to a fresh database: "
        f"{upgraded.get('bout_prefight') == fresh['bout_prefight']}")
    assert version == database.SCHEMA_VERSION >= 16
    for name in ("bout_prefight", "prefight_profiles", "attributes", "skills", "tendencies"):
        assert upgraded.get(name) == fresh[name], f"{name} differs from a fresh database"


def test_upgrade_from_version_15_back_fills_saved_pre_fight_data():
    """Pre-fight data saved with version 15 (no links) is linked on upgrade to the rows in force when its
    profile was saved; a fighter missing a section is left unlinked."""
    w = World()
    try:
        a, b, c, d = veteran(w, "Ann"), veteran(w, "Bo"), veteran(w, "Cy"), veteran(w, "Dee")
        week1, week2 = w.api.get_upcoming_bout_days(2)
        bout1, bout2 = carded_bout(w, a, b, week1), carded_bout(w, c, d, week2)
        # the old (version 15) way: sections and profiles saved without links
        w.api.save_prefight_data(
            career_updates=[(a, SHEET.career), (b, SHEET.career), (c, SHEET.career)],
            tendency_updates=[(a, SHEET.tendencies), (b, SHEET.tendencies), (c, SHEET.tendencies)],
            skill_updates=[(a, SHEET.skills), (b, SHEET.skills), (c, SHEET.skills)],
            attribute_updates=[(a, SHEET.attributes), (b, SHEET.attributes)],          # C has no attributes
            profile_updates=[(bout1, a), (bout1, b), (bout2, c)],
        )
        w.api.set_in_game_date(date(2026, 12, 11))                 # later rows must NOT be picked
        w.api.add_skills(a, Skills(9, 5))
        with sqlite3.connect(w.api._db_path) as conn:
            for _t in ("bout_aftermath", "bout_punch_stats", "bout_scorecards", "bout_results"): conn.execute(f"DROP TABLE IF EXISTS {_t}")  # (version 17)
            conn.execute("DROP TABLE bout_prefight")
            conn.execute("PRAGMA user_version = 15")
        _reopen_and_compare(w, "from v15")
        linked = w.api.get_bout_prefight(bout1)
        say(f"bout 1 linked fighters: {[e['fighter_id'] for e in linked]}; A's skills level {linked[0]['skills']['level']}")
        assert [e["fighter_id"] for e in linked] == [a, b] and linked[0]["skills"]["level"] == 3
        assert w.api.get_bout_prefight(bout2) == []                # C had no attributes row: not linked
    finally:
        w.close()


def test_upgrade_from_version_1():
    """A version-1 database (fighters, countries, weight classes, game state only) upgrades all the way up."""
    w = World()
    try:
        veteran(w, "Ann")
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
    finally:
        w.close()


# --------------------------------------------------------------------------- #
# Runner
# --------------------------------------------------------------------------- #
def main() -> int:
    global VERBOSE
    parser = argparse.ArgumentParser(description="Tests for linking bouts to their pre-fight data")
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
