"""Tests for the medical suspension rule (api/bouts.py: MEDICAL_SUSPENSION, MEDICAL_SUSPENSION_DAYS).

A fighter whose last bout was a loss by KO or TKO (any recording mode) can't fight again until
MEDICAL_SUSPENSION_DAYS after it; the new bout's date counts, not the booking day. Covers: KO and TKO losses
(SIMULATED too), the 28th day exactly, the winner and other results (decision, draw) untouched, editing a bout
into the suspension, only the LAST bout counting, and the flag and the number of days.
No PySide6 needed; never touches data/.

    python tests/test_medical_suspension.py            (add --quiet, or -k name)
"""

from __future__ import annotations
from datetime import date
from pathlib import Path

import argparse
import sys
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # so `api` can be imported from anywhere

from api import bouts                                               # noqa: E402
from api.PrizeFighterAPI import BoutResult, NewBout                 # noqa: E402
from tests.helpers import World                                     # noqa: E402

VERBOSE = True
STOPPED_ON = date(2026, 12, 12)                                     # Saturday of the first card
MONDAY_AFTER = date(2026, 12, 14)
SAT = {days: date.fromordinal(STOPPED_ON.toordinal() + days) for days in (7, 14, 21, 28, 35)}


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


def fight(w: World, red: int, blue: int, saturday: date, monday: date, result: BoutResult) -> int:
    """Book red vs blue (4 rounds) on `monday` for `saturday`, put it on a card and record `result` there."""
    w.api.set_in_game_date(monday)
    bout = w.api.schedule_bout(NewBout(w.welterweight, red, blue, saturday, 4))
    w.api.save_card(saturday, [(bout, "MAIN")], 1)
    w.api.set_in_game_date(saturday)
    w.api.record_bout_result(bout, result)
    return bout


def stopped(winner: int, method: str = "KO") -> BoutResult:
    return BoutResult("SIMULATED", winner, method, end_round=3,
                      tko_reason="referee stoppage" if method == "TKO" else None)


# --------------------------------------------------------------------------- #
def test_ko_loss_suspends_until_the_28th_day():
    """Stopped on Sat 12 Dec: a bout on 2 Jan (21 days) is refused, 9 Jan (exactly 28 days) is fine. The winner
    can fight the next week. Booking happens on Mon 14 Dec: only the bout's date counts."""
    w = World()
    try:
        winner, loser, other = w.fighter("US"), w.fighter("GB"), w.fighter("MX")
        bout = fight(w, winner, loser, STOPPED_ON, date(2026, 12, 7), stopped(winner))
        suspension = w.api.get_medical_suspension(loser)
        say(f"suspension: {suspension}")
        assert suspension == {"bout_id": bout, "bout_date": "2026-12-12", "method": "KO", "cleared_on": "2027-01-09"}
        assert w.api.get_medical_suspension(winner) is None
        w.api.set_in_game_date(MONDAY_AFTER)
        error = refused(w.api.schedule_bout, NewBout(w.welterweight, loser, other, SAT[21], 4), contains="medical suspension")
        assert "losing by KO on 2026-12-12" in error and "can't be before 2027-01-09" in error
        w.api.schedule_bout(NewBout(w.welterweight, loser, other, SAT[28], 4))           # day 28: allowed
        w.api.schedule_bout(NewBout(w.welterweight, winner, w.fighter("MX"), SAT[7], 4))   # the winner isn't suspended
    finally:
        w.close()


def test_tko_counts_decisions_and_draws_do_not():
    w = World()
    try:
        a, b, c, d, e, f = (w.fighter(code) for code in ("US", "GB", "MX", "US", "GB", "MX"))
        w.api.set_in_game_date(date(2026, 12, 7))
        tko = w.api.schedule_bout(NewBout(w.welterweight, a, b, STOPPED_ON, 4))
        decision = w.api.schedule_bout(NewBout(w.welterweight, c, d, STOPPED_ON, 4))
        draw = w.api.schedule_bout(NewBout(w.welterweight, e, f, STOPPED_ON, 4))
        w.api.save_card(STOPPED_ON, [(tko, "MAIN"), (decision, "COMAIN"), (draw, "UNDERCARD")], 1)
        w.api.set_in_game_date(STOPPED_ON)
        w.api.record_bout_result(tko, stopped(a, "TKO"))
        w.api.record_bout_result(decision, BoutResult("SIMULATED", c, "UD"))
        w.api.record_bout_result(draw, BoutResult("SIMULATED", None, "DRAW", draw_type="SD"))
        assert w.api.get_medical_suspension(b)["method"] == "TKO"
        assert all(w.api.get_medical_suspension(x) is None for x in (a, c, d, e, f))
    finally:
        w.close()


def test_editing_a_bout_into_the_suspension_is_refused():
    w = World()
    try:
        winner, loser, other = w.fighter("US"), w.fighter("GB"), w.fighter("MX")
        fight(w, winner, loser, STOPPED_ON, date(2026, 12, 7), stopped(winner))
        w.api.set_in_game_date(MONDAY_AFTER)
        booked = NewBout(w.welterweight, loser, other, SAT[35], 4)
        bout_id = w.api.schedule_bout(booked)
        refused(w.api.update_bout, bout_id, NewBout(w.welterweight, loser, other, SAT[14], 4), contains="medical suspension")
        w.api.update_bout(bout_id, NewBout(w.welterweight, loser, other, SAT[28], 4))     # day 28: fine
    finally:
        w.close()


def test_only_the_last_bout_counts():
    """KO'd on 12 Dec, then (rule off) a win on 19 Dec: with the rule back on, the last bout is a win, so no
    suspension."""
    w = World()
    try:
        winner, loser, other = w.fighter("US"), w.fighter("GB"), w.fighter("MX")
        fight(w, winner, loser, STOPPED_ON, date(2026, 12, 7), stopped(winner))
        bouts.MEDICAL_SUSPENSION = False
        try:
            fight(w, loser, other, SAT[7], MONDAY_AFTER, BoutResult("SIMULATED", loser, "UD"))
        finally:
            bouts.MEDICAL_SUSPENSION = True
        assert w.api.get_medical_suspension(loser) is None
    finally:
        w.close()


def test_the_flag_and_the_number_of_days():
    w = World()
    try:
        winner, loser = w.fighter("US"), w.fighter("GB")
        fight(w, winner, loser, STOPPED_ON, date(2026, 12, 7), stopped(winner))
        w.api.set_in_game_date(MONDAY_AFTER)
        bouts.MEDICAL_SUSPENSION_DAYS = 14
        try:
            assert w.api.get_medical_suspension(loser)["cleared_on"] == "2026-12-26"
            refused(w.api.schedule_bout, NewBout(w.welterweight, loser, w.fighter("MX"), SAT[7], 4),
                    contains="14-day medical suspension")
        finally:
            bouts.MEDICAL_SUSPENSION_DAYS = 28
        bouts.MEDICAL_SUSPENSION = False
        try:
            assert w.api.get_medical_suspension(loser) is None
            w.api.schedule_bout(NewBout(w.welterweight, loser, w.fighter("MX"), SAT[7], 4))
        finally:
            bouts.MEDICAL_SUSPENSION = True
    finally:
        w.close()


# --------------------------------------------------------------------------- #
def main() -> int:
    global VERBOSE
    parser = argparse.ArgumentParser(description="Tests for the medical suspension rule")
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
