"""Tests for changing a scheduled bout (api/bouts.update_bout).

Covers: date, rounds and a replacement corner change in place (the scheduled-on dates stay); swapping corners;
the bout's own fighters and own title slot don't count as clashes, but other bookings and other title bouts do;
the division can't change; only 'scheduled' bouts, only on a Monday or Friday; the usual rules (Saturday,
future, rounds, 12-round titles) still apply, and nothing changes when the update is refused.
No PySide6 needed; never touches data/.

    python tests/test_update_bout.py            (add --quiet, or -k name)
"""

from __future__ import annotations
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import argparse
import sqlite3
import sys
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # so `api` can be imported from anywhere

from api.PrizeFighterAPI import NewBout, NewFighter                 # noqa: E402
from tests.helpers import World                                     # noqa: E402

VERBOSE = True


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


def row(w: World, bout_id: int) -> dict:
    with sqlite3.connect(w.api._db_path) as conn:
        conn.row_factory = sqlite3.Row
        return dict(conn.execute("SELECT * FROM bouts WHERE bout_id = ?", (bout_id,)).fetchone())


def book(w: World, rounds: int = 10, title: bool = False, when: date | None = None) -> tuple[int, NewBout]:
    bout = NewBout(w.welterweight, w.fighter("US"), w.fighter("GB"), when or w.saturday, rounds, title)
    return w.api.schedule_bout(bout), bout


# --------------------------------------------------------------------------- #
def test_change_date_rounds_and_a_corner():
    w = World()
    try:
        bout_id, bout = book(w)
        before = row(w, bout_id)
        stand_in = w.fighter("MX")
        later = w.saturday + timedelta(days=7)
        w.api.update_bout(bout_id, replace(bout, blue_fighter_id=stand_in, bout_date=later, scheduled_rounds=8))
        after = row(w, bout_id)
        say(f"blue {before['blue_fighter_id']} -> {after['blue_fighter_id']}, {before['bout_date']} -> {after['bout_date']}, "
            f"{before['scheduled_rounds']} -> {after['scheduled_rounds']} rounds")
        assert (after["blue_fighter_id"], after["bout_date"], after["scheduled_rounds"]) == (stand_in, later.isoformat(), 8)
        assert after["status"] == "scheduled"
        assert (after["scheduled_in_game_date"], after["scheduled_real_date"]) == (
            before["scheduled_in_game_date"], before["scheduled_real_date"])
        # the replaced fighter is free again
        w.api.schedule_bout(NewBout(w.welterweight, bout.blue_fighter_id, w.fighter("MX"), w.saturday, 6))
    finally:
        w.close()


def test_swap_corners():
    w = World()
    try:
        bout_id, bout = book(w)
        w.api.update_bout(bout_id, replace(bout, red_fighter_id=bout.blue_fighter_id, blue_fighter_id=bout.red_fighter_id))
        after = row(w, bout_id)
        assert (after["red_fighter_id"], after["blue_fighter_id"]) == (bout.blue_fighter_id, bout.red_fighter_id)
    finally:
        w.close()


def test_other_bookings_still_clash():
    """Replacing a corner with a fighter who has another bout is refused (and nothing changes)."""
    w = World()
    try:
        bout_id, bout = book(w)
        other_id, other = book(w)
        refused(w.api.update_bout, bout_id, replace(bout, blue_fighter_id=other.red_fighter_id), contains="already booked")
        assert row(w, bout_id)["blue_fighter_id"] == bout.blue_fighter_id
    finally:
        w.close()


def test_title_bout_keeps_its_own_slot():
    """Changing a title bout's date doesn't clash with itself; turning a second bout into a title bout does."""
    w = World()
    try:
        champ = w.fighter("US")
        w.api.set_champion(w.welterweight, champ)
        title = NewBout(w.welterweight, champ, w.fighter("GB"), w.saturday, 12, True)
        title_id = w.api.schedule_bout(title)
        later = w.saturday + timedelta(days=7)
        w.api.update_bout(title_id, replace(title, bout_date=later))
        assert row(w, title_id)["bout_date"] == later.isoformat() and row(w, title_id)["is_championship"] == 1
        refused(w.api.update_bout, title_id, replace(title, scheduled_rounds=10), contains="12 rounds")
        status = w.api.get_championship_status(w.welterweight, champ, title.blue_fighter_id, title_id)
        assert status["allowed"], status
        other_id, other = book(w)
        refused(w.api.update_bout, other_id, replace(other, scheduled_rounds=12, is_championship=True),
                contains="already scheduled")
        w.api.update_bout(title_id, replace(title, bout_date=later, is_championship=False))   # can be made non-title
        assert row(w, title_id)["is_championship"] == 0
    finally:
        w.close()


def test_division_cannot_change():
    w = World()
    try:
        bout_id, bout = book(w)
        middle = next(c["weight_class_id"] for c in w.api.get_weight_classes() if c["name"] == "Middleweight")
        a = w.api.sign_fighter(NewFighter("Test", "MidA", "Town", "US", date(1995, 1, 1), 160, 72, "Orthodox", "Brawler"))
        b = w.api.sign_fighter(NewFighter("Test", "MidB", "Town", "US", date(1995, 1, 2), 160, 72, "Orthodox", "Brawler"))
        refused(w.api.update_bout, bout_id, NewBout(middle, a, b, w.saturday, 10), contains="division can't be changed")
    finally:
        w.close()


def test_only_scheduled_bouts_on_monday_or_friday():
    w = World()
    try:
        bout_id, bout = book(w)
        refused(w.api.update_bout, 9999, bout, contains="does not exist")
        w.api.set_in_game_date(w.saturday - timedelta(days=1))     # Friday: still open
        w.api.update_bout(bout_id, replace(bout, scheduled_rounds=6))
        w.api.set_in_game_date(date(2026, 12, 7))
        w.api.save_card(w.saturday, [(bout_id, "MAIN")], 1)
        refused(w.api.update_bout, bout_id, replace(bout, scheduled_rounds=4), contains="take it off its card")
        free_id, free = book(w, when=w.saturday + timedelta(days=7))
        w.api.set_in_game_date(w.saturday)                         # a Saturday: scheduling (and editing) closed
        refused(w.api.update_bout, free_id, replace(free, scheduled_rounds=4), contains="Monday or Friday")
        assert row(w, free_id)["scheduled_rounds"] == 10
    finally:
        w.close()


def test_usual_rules_still_apply():
    w = World()
    try:
        bout_id, bout = book(w)
        error = refused(w.api.update_bout, bout_id, replace(bout, bout_date=date(2026, 12, 9), scheduled_rounds=5,
                                                            blue_fighter_id=bout.red_fighter_id))
        for text in ("Saturday", "Scheduled rounds", "can't fight themselves"):
            assert text in error, text
        refused(w.api.update_bout, bout_id, replace(bout, bout_date=date(2026, 12, 5)), contains="Saturday")
        assert row(w, bout_id)["bout_date"] == w.saturday.isoformat()
    finally:
        w.close()


# --------------------------------------------------------------------------- #
def main() -> int:
    global VERBOSE
    parser = argparse.ArgumentParser(description="Tests for changing a scheduled bout")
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
