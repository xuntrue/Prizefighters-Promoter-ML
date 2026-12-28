"""Tests for the head-to-head lookup (api/bouts.py head_to_head; facade get_head_to_head).

Every bout between two fighters, oldest first, recorded or still booked, so the Schedule tab can warn that a
new bout would be a rematch (fight II, III, ...). Covers: no meetings; a recorded KO, a recorded draw and a
booked bout in order with their results; either corner order; another opponent not counted; the bout being
edited left out; a cancelled bout no longer counting.
No PySide6 needed; never touches data/.

    python tests/test_head_to_head.py            (add --quiet, or -k name)
"""

from __future__ import annotations
from datetime import date
from pathlib import Path

import argparse
import sys
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # so `api` can be imported from anywhere

from api.PrizeFighterAPI import BoutResult, NewBout                 # noqa: E402
from tests.helpers import World                                     # noqa: E402
from tests.test_medical_suspension import fight, stopped            # noqa: E402

VERBOSE = True


def say(text: str) -> None:
    if VERBOSE:
        print(f"  {text}")


def test_no_meetings():
    w = World()
    try:
        a, b = w.fighter("US"), w.fighter("GB")
        assert w.api.get_head_to_head(a, b) == []
    finally:
        w.close()


def test_meetings_in_order_with_results():
    """A beats B by KO (12 Dec), they draw (16 Jan, B in red), a third bout is booked (20 Feb): three meetings,
    oldest first, the same whichever fighter is asked first; A vs C isn't one of them. Excluding the booked bout
    (being edited) leaves two; cancelling it leaves two as well."""
    w = World()
    try:
        a, b, c = w.fighter("US"), w.fighter("GB"), w.fighter("MX")
        first = fight(w, a, b, date(2026, 12, 12), date(2026, 12, 7), stopped(a))
        draw = BoutResult("SIMULATED", None, "DRAW", draw_type="SD")
        second = fight(w, b, a, date(2027, 1, 16), date(2027, 1, 11), draw)
        fight(w, a, c, date(2027, 1, 23), date(2027, 1, 18), stopped(a))
        w.api.set_in_game_date(date(2027, 1, 25))
        third = w.api.schedule_bout(NewBout(w.welterweight, a, b, date(2027, 2, 20), 6))
        meetings = w.api.get_head_to_head(a, b)
        for m in meetings:
            say(f"{m}")
        assert [m["bout_id"] for m in meetings] == [first, second, third]
        assert w.api.get_head_to_head(b, a) == meetings
        assert (meetings[0]["winner_fighter_id"], meetings[0]["method"], meetings[0]["end_round"]) == (a, "KO", 3)
        assert (meetings[1]["winner_fighter_id"], meetings[1]["method"], meetings[1]["draw_type"]) == (None, "DRAW", "SD")
        assert (meetings[2]["status"], meetings[2]["method"], meetings[2]["bout_date"]) == ("scheduled", None, "2027-02-20")
        assert [m["bout_id"] for m in w.api.get_head_to_head(a, b, exclude_bout_id=third)] == [first, second]
        w.api.cancel_bout(third)
        assert [m["bout_id"] for m in w.api.get_head_to_head(a, b)] == [first, second]
    finally:
        w.close()


# --------------------------------------------------------------------------- #
def main() -> int:
    global VERBOSE
    parser = argparse.ArgumentParser(description="Tests for the head-to-head lookup")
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
