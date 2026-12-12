"""Tests for advancing the in-game date one step (api/advance.py).

Covers each blocker (this month's rankings, pre-fight data the Friday before a card, results on the
Saturday of a card), that a refused advance changes nothing, the skipped fifth-Monday week, an invalid
stored date, and that Settings' set_in_game_date stays unchecked.
No PySide6 needed; never touches your data/ folder.

    python tests/test_advance.py            (add --quiet, or -k name)
"""

from __future__ import annotations
from dataclasses import replace
from datetime import date
from pathlib import Path

import argparse
import sqlite3
import sys
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # so `api` can be imported from anywhere

from api.PrizeFighterAPI import (                                   # noqa: E402
    Attributes, BoutResult, CareerStatistics, NewBout, PrefightSheet, Skills, Tendencies,
)
from tests.helpers import World                                     # noqa: E402

VERBOSE = True
SHEET = PrefightSheet(CareerStatistics(punches_thrown=10, punches_landed=5), replace(Tendencies(), body_head=60),
                      Skills(), replace(Attributes(), jab=5.0))


def say(text: str) -> None:
    if VERBOSE:
        print(f"  {text}")


def blockers(w: World) -> list[dict]:
    status = w.api.get_advance_status()
    say(f"{status['today_label']}: " + ("free to advance" if not status["blockers"] else
        " | ".join(f"[{b['tab']}] {b['message']}" for b in status["blockers"])))
    return status["blockers"]


def refused(w: World) -> str:
    before = w.api.get_in_game_date()
    try:
        w.api.advance_in_game_date()
    except ValueError as exc:
        assert w.api.get_in_game_date() == before, "a refused advance changed the date"
        return str(exc)
    raise AssertionError("the advance was not refused")


def record_rankings(w: World) -> None:
    """This month's rankings for every division that has rankable fighters, and the P4P list."""
    for division in w.api.get_ranking_overview()["divisions"]:
        eligible = [f["fighter_id"] for f in w.api.get_ranking_eligible_fighters(division["weight_class_id"])]
        if eligible and not division["recorded"]:
            w.api.record_ranking(division["weight_class_id"], eligible[:10])
    if not w.api.get_p4p_overview()["recorded"]:
        w.api.record_p4p([f["fighter_id"] for f in w.api.list_fighters(active_only=True)][:15])


# --------------------------------------------------------------------------- #
def test_nothing_to_do_moves_one_step():
    """No fighters, no cards: Mon -> Fri -> Sat -> next Mon."""
    w = World()
    try:
        steps = [w.api.get_in_game_date()]
        for _ in range(3):
            assert blockers(w) == []
            steps.append(w.api.advance_in_game_date())
        say(f"steps: {[d.isoformat() for d in steps]}")
        assert [d.isoformat() for d in steps] == ["2026-12-07", "2026-12-11", "2026-12-12", "2026-12-14"]
    finally:
        w.close()


def test_rankings_block_until_recorded():
    """A Monday of a month without rankings: the division with fighters and the P4P list block; an empty
    division does not. Once recorded, the rest of the month is free."""
    w = World()
    try:
        w.fighter("US")
        found = blockers(w)
        assert [b["tab"] for b in found] == ["Rankings", "P4P Rankings"]
        assert "Welterweight" in found[0]["message"] and "Heavyweight" not in found[0]["message"]
        say(f"refused: {refused(w).splitlines()[1]}")
        record_rankings(w)
        assert blockers(w) == []
        w.api.advance_in_game_date()                     # Friday, same month: still recorded
        assert blockers(w) == []
    finally:
        w.close()


def test_friday_before_a_card_needs_pre_fight_data():
    """Friday: tomorrow's card has a bout without pre-fight data -> blocked; saving it clears the blocker."""
    w = World()
    try:
        a, b = w.fighter("US"), w.fighter("GB")
        record_rankings(w)
        bout = w.api.schedule_bout(NewBout(w.welterweight, a, b, w.saturday, 4))
        w.api.save_card(w.saturday, [(bout, "MAIN")], 1)
        w.api.advance_in_game_date()                     # Monday -> Friday (nothing blocks Monday)
        found = blockers(w)
        assert [x["tab"] for x in found] == ["Pre-fight Data"]
        w.api.save_bout_prefight(bout, {a: SHEET, b: SHEET})
        assert blockers(w) == []
        assert w.api.advance_in_game_date() == w.saturday
    finally:
        w.close()


def test_saturday_of_a_card_needs_every_result():
    """Saturday: one of two bouts recorded -> still blocked; both -> free, and Monday comes next."""
    w = World()
    try:
        ids = [w.fighter("US") for _ in range(4)]
        record_rankings(w)
        b1 = w.api.schedule_bout(NewBout(w.welterweight, ids[0], ids[1], w.saturday, 4))
        b2 = w.api.schedule_bout(NewBout(w.welterweight, ids[2], ids[3], w.saturday, 4))
        w.api.save_card(w.saturday, [(b1, "MAIN"), (b2, "UNDERCARD")], 1)
        w.api.set_in_game_date(w.saturday)               # (the unchecked way, like Settings)
        w.api.record_bout_result(b1, BoutResult("SIMULATED", ids[0], "KO", end_round=2))
        found = blockers(w)
        assert [x["tab"] for x in found] == ["Results"] and "1 bout" in found[0]["message"]
        w.api.record_bout_result(b2, BoutResult("SIMULATED", None, "DRAW", draw_type="UD"))
        assert blockers(w) == [] and w.api.advance_in_game_date() == date(2026, 12, 14)
    finally:
        w.close()


def test_skipped_fifth_week_and_a_new_month():
    """Saturday 28 Nov 2026 -> Monday 7 Dec (30 Nov is a fifth Monday: skipped), a new month: rankings due."""
    w = World()
    try:
        w.fighter("US")
        w.api.set_in_game_date(date(2026, 11, 28))
        assert blockers(w) == []                         # a Saturday with no card: nothing due
        assert w.api.advance_in_game_date() == date(2026, 12, 7)
        assert [b["tab"] for b in blockers(w)] == ["Rankings", "P4P Rankings"]
    finally:
        w.close()


def test_invalid_stored_date_blocks_and_settings_is_unchecked():
    """A stored date that isn't a game date (old data) must be fixed in Settings; set_in_game_date ignores blockers."""
    w = World()
    try:
        w.fighter("US")                                  # rankings are due today...
        w.api.set_in_game_date(date(2027, 1, 4))         # ...but Settings may jump anyway
        assert w.api.get_in_game_date() == date(2027, 1, 4)
        with sqlite3.connect(w.api._db_path) as conn:
            conn.execute("UPDATE game_state SET in_game_date = '2027-01-05'")   # a Tuesday
        found = blockers(w)
        assert [b["tab"] for b in found] == ["Settings"] and "not a valid" in refused(w)
    finally:
        w.close()


# --------------------------------------------------------------------------- #
def main() -> int:
    global VERBOSE
    parser = argparse.ArgumentParser(description="Tests for advancing the in-game date")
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
