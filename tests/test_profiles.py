"""Tests for the pre-fight profile, the "tale of the tape" (api/profiles.py, schema version 15).

Covers what is read (record, weight, reach, age in months, rank and champion from the bout division's
latest ranking), the indicator (green / amber / red), saving per bout, atomic saves, cancelling a bout,
the database CHECKs and the two upgrade paths (from version 14 and from version 1).
No PySide6 needed; never touches your data/ folder.

    python tests/test_profiles.py            (add --quiet, or -k name)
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
from api.PrizeFighterAPI import (                                   # noqa: E402
    CareerStatistics, FighterRecord, NewBout, NewFighter, PrizefighterAPI, Skills, format_age,
)
from tests.helpers import World                                     # noqa: E402

VERBOSE = True


def say(text: str) -> None:
    if VERBOSE:
        print(f"  {text}")


def sign(w: World, last: str, born: date, record: FighterRecord = FighterRecord(), weight: int = 147, reach: int = 68) -> int:
    return w.api.sign_fighter(NewFighter("Test", last, "Town", "US", born, weight, reach, "Orthodox", "Brawler", record=record))


def bout(w: World, red: int, blue: int) -> int:
    return w.api.schedule_bout(NewBout(w.welterweight, red, blue, w.saturday, 10))


def profile(w: World, bout_id: int, fighter_id: int):
    base = w.api.get_prefight_profile_baseline(bout_id, fighter_id)
    v = w.api.evaluate_profile(base)
    p = base.current
    shown = "-" if p is None else (f"{p.wins}-{p.losses}-{p.draws} ({p.ko_wins} KO), {p.weight_lbs} lbs, {p.reach_in} in, "
                                   f"{format_age(p.age_months)}, rank {p.rank}, champion {p.is_champion}")
    say(f"{v['state']:<5} {shown} | {base.division_label}")
    return base, v["state"]


def expect_value_error(call, label: str) -> str:
    try:
        call()
    except ValueError as exc:
        say(f"{label} -> ValueError: {exc}")
        return str(exc)
    raise AssertionError(f"{label} was accepted")


# --------------------------------------------------------------------------- #
# What is read
# --------------------------------------------------------------------------- #
def test_format_age():
    """Months are stored; years and months are shown."""
    assert format_age(443) == "36 years, 11 months" and format_age(13) == "1 year, 1 month" and format_age(0) == "0 years, 0 months"


def test_record_weight_reach_and_age_are_read_from_the_fighter():
    """Age is completed months at the in-game date (Mon 7 Dec 2026); a 0-0-0 fighter is a debut."""
    w = World()
    try:
        vet = sign(w, "Vet", date(1995, 3, 20), FighterRecord(24, 17, 2, 1), weight=146, reach=70)
        new = sign(w, "New", date(2004, 12, 8))           # turns 22 tomorrow: still 21 years, 11 months
        b = bout(w, vet, new)
        base, state = profile(w, b, vet)
        p = base.current
        assert (p.wins, p.ko_wins, p.losses, p.draws, p.weight_lbs, p.reach_in) == (24, 17, 2, 1, 146, 70)
        assert p.age_months == 31 * 12 + 8 and not p.is_debut and state == "green"
        base, _ = profile(w, b, new)
        assert base.current.age_months == 21 * 12 + 11 and base.current.is_debut
    finally:
        w.close()


def test_rank_and_champion_come_from_the_latest_ranking():
    """No ranking yet: unranked. Then December's ranking; then January's replaces it (champion changed hands)."""
    w = World()
    try:
        a, b_, c = (sign(w, n, date(1995, 1, i + 1), FighterRecord(5, 1, 1, 0)) for i, n in enumerate("ABC"))
        bt = bout(w, a, b_)
        base, _ = profile(w, bt, a)
        assert base.current.rank is None and not base.current.is_champion and base.current.ranking_id is None
        assert base.division_label == "No rankings recorded for this division yet"

        w.api.set_champion(w.welterweight, a)
        december = w.api.record_ranking(w.welterweight, [a, c])     # B is not ranked
        base, _ = profile(w, bt, a)
        assert (base.current.rank, base.current.is_champion, base.current.ranking_id) == (1, True, december)
        assert base.division_label == "Welterweight rankings, December 2026"
        base, _ = profile(w, bt, b_)
        assert base.current.rank is None and not base.current.is_champion

        w.api.set_in_game_date(date(2027, 1, 4))                    # a Monday in January 2027
        w.api.set_champion(w.welterweight, c)
        w.api.record_ranking(w.welterweight, [c, b_, a])
        base, _ = profile(w, bt, a)
        assert (base.current.rank, base.current.is_champion) == (3, False)
        base, _ = profile(w, bt, b_)
        assert (base.current.rank, base.current.is_champion) == (2, False)
    finally:
        w.close()


def test_division_standing_for_matchmaking():
    """Schedule Bouts' Rank row: nothing before any ranking; then #n, not ranked (None), or the champion."""
    w = World()
    try:
        a, b_, c = (sign(w, n, date(1995, 1, i + 1), FighterRecord(5, 1, 1, 0)) for i, n in enumerate("ABC"))
        assert w.api.get_division_standing(w.welterweight, a) == {"rank": None, "is_champion": False, "ranking_id": None, "month_label": ""}
        w.api.set_champion(w.welterweight, a)
        w.api.record_ranking(w.welterweight, [a, b_])
        standings = {name: w.api.get_division_standing(w.welterweight, f) for name, f in (("A", a), ("B", b_), ("C", c))}
        say(f"standings: {standings}")
        assert standings["A"]["is_champion"] and standings["A"]["rank"] == 1 and standings["A"]["month_label"] == "December 2026"
        assert (standings["B"]["rank"], standings["B"]["is_champion"]) == (2, False)
        assert standings["C"]["rank"] is None and standings["C"]["ranking_id"] is not None
    finally:
        w.close()


def test_problems_are_red():
    """A fighter outside the bout, or without a professional record, is red (nothing can be saved)."""
    w = World()
    try:
        a, b_ = sign(w, "A", date(1995, 1, 1)), sign(w, "B", date(1996, 6, 15))
        outsider = sign(w, "Outsider", date(1993, 5, 5))
        bt = bout(w, a, b_)
        assert profile(w, bt, outsider)[1] == "red"
        w.api.delete_record(w.api.get_record_for_fighter(a)["record_id"])
        base, state = profile(w, bt, a)
        assert state == "red" and "no professional record" in base.problems[0]
        expect_value_error(lambda: w.api.save_prefight_data(profile_updates=[(bt, a)]), "save without a record")
    finally:
        w.close()


def test_debut_fighter_can_save_all_zero_career_statistics():
    """A debut fighter (0-0-0) with no career row from the last year: all zeros is green and saves.
    A fighter with a fight on his record still has to enter his numbers (red)."""
    w = World()
    try:
        debut = sign(w, "Debut", date(2000, 1, 1))
        vet = sign(w, "Vet", date(1995, 1, 1), FighterRecord(1, 0, 0, 0))
        w.api.set_in_game_date(date(2028, 1, 10))                # the all-zero rows from signing are now too old
        for fighter, expected in ((debut, "green"), (vet, "red")):
            v = w.api.evaluate_career_update(w.api.get_prefight_career_baseline(fighter), CareerStatistics())
            say(f"{expected:<5} expected -> {v['state']}: {v['reason']}")
            assert v["state"] == expected
        w.api.save_prefight_data(career_updates=[(debut, CareerStatistics())])
        assert len(w.api.get_career_statistics_history(debut)) == 2
    finally:
        w.close()


# --------------------------------------------------------------------------- #
# Saving
# --------------------------------------------------------------------------- #
def test_saved_profile_is_amber_until_something_changes():
    """Saved: amber (a second save is refused). A month later the age changed: green again, saved as a new row."""
    w = World()
    try:
        a, b_ = sign(w, "A", date(1995, 1, 1)), sign(w, "B", date(1996, 6, 15))
        bt = bout(w, a, b_)
        ids = w.api.save_prefight_data(profile_updates=[(bt, a), (bt, b_)])["profiles"]
        say(f"saved profile ids {ids}")
        assert profile(w, bt, a)[1] == "amber"
        expect_value_error(lambda: w.api.save_prefight_data(profile_updates=[(bt, a)]), "saving an unchanged profile")
        w.api.set_in_game_date(date(2027, 1, 4))
        assert profile(w, bt, a)[1] == "green"                      # 31 years 11 months -> 32 years 0 months
        w.api.save_prefight_data(profile_updates=[(bt, a)])
        rows = w.api.get_fighter_profiles(a)
        say(f"history: {[(r['age_months'], r['recorded_in_game_date']) for r in rows]}")
        assert [r["age_months"] for r in rows] == [383, 384] and len(w.api.get_bout_profiles(bt)) == 3
    finally:
        w.close()


def test_profiles_save_with_the_other_sections_or_not_at_all():
    """A bad skills section stops the profile being saved too."""
    w = World()
    try:
        a, b_ = sign(w, "A", date(1995, 1, 1), FighterRecord(3, 1, 0, 0)), sign(w, "B", date(1996, 6, 15))
        bt = bout(w, a, b_)
        expect_value_error(lambda: w.api.save_prefight_data(
            skill_updates=[(a, Skills())], profile_updates=[(bt, a), (bt, b_)]), "profiles + unchanged veteran skills")
        assert w.api.get_bout_profiles(bt) == []
    finally:
        w.close()


def test_a_cancelled_bout_takes_its_profiles_with_it():
    """Card deleted, bout cancelled: its profiles go too (the bout never happened)."""
    w = World()
    try:
        a, b_ = sign(w, "A", date(1995, 1, 1)), sign(w, "B", date(1996, 6, 15))
        bt = bout(w, a, b_)
        card = w.api.save_card(w.saturday, [(bt, "MAIN")], 1)
        w.api.save_prefight_data(profile_updates=[(bt, a)])
        w.api.delete_card(card)
        w.api.cancel_bout(bt)
        assert w.api.get_bout_profiles(bt) == []
    finally:
        w.close()


def test_database_checks():
    """Bypassing the API, SQLite refuses rank 11 and KO wins above wins."""
    w = World()
    try:
        a, b_ = sign(w, "A", date(1995, 1, 1)), sign(w, "B", date(1996, 6, 15))
        bt = bout(w, a, b_)
        with sqlite3.connect(w.api._db_path) as conn:
            for label, values in (("rank 11", "1, 0, 0, 1, 147, 68, 300, 11"), ("KO above wins", "1, 0, 0, 2, 147, 68, 300, NULL")):
                try:
                    conn.execute("INSERT INTO prefight_profiles (bout_id, fighter_id, wins, losses, draws, ko_wins, weight_lbs, "
                                 "reach_in, age_months, rank, is_champion, recorded_in_game_date, recorded_real_date) "
                                 f"VALUES (?, ?, {values}, 0, '2026-12-07', '2026-12-11')", (bt, a))
                except sqlite3.IntegrityError as exc:
                    say(f"{label} -> IntegrityError: {exc}")
                else:
                    raise AssertionError(f"SQLite accepted {label}")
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
    say(f"{label}: now version {version}; prefight_profiles identical to a fresh database: "
        f"{upgraded.get('prefight_profiles') == fresh['prefight_profiles']}")
    assert version == database.SCHEMA_VERSION >= 15
    for name in ("prefight_profiles", "idx_prefight_profiles_bout", "idx_prefight_profiles_fighter", "attributes", "skills"):
        assert upgraded.get(name) == fresh[name], f"{name} differs from a fresh database"


def test_upgrade_from_version_14_keeps_data():
    """A version-14 database gains prefight_profiles; its bouts and fighters are untouched."""
    w = World()
    try:
        a, b_ = sign(w, "A", date(1995, 1, 1)), sign(w, "B", date(1996, 6, 15))
        bt = bout(w, a, b_)
        with sqlite3.connect(w.api._db_path) as conn:
            for _t in ("bout_aftermath", "bout_punch_stats", "bout_scorecards", "bout_results"): conn.execute(f"DROP TABLE IF EXISTS {_t}")  # (version 17)
            conn.execute("DROP TABLE IF EXISTS bout_prefight")       # (version 16) did not exist at 14
            conn.execute("DROP TABLE prefight_profiles")
            conn.execute("PRAGMA user_version = 14")
        _reopen_and_compare(w, "from v14")
        assert w.api.get_pending_bouts()[0]["bout_id"] == bt
        w.api.save_prefight_data(profile_updates=[(bt, a)])
    finally:
        w.close()


def test_upgrade_from_version_1():
    """A version-1 database (fighters, countries, weight classes, game state only) upgrades all the way up."""
    w = World()
    try:
        sign(w, "A", date(1995, 1, 1))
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
    parser = argparse.ArgumentParser(description="Tests for the pre-fight profile")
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
