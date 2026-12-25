"""Tests for undoing a saved result (api/results.py undo_result) and the empty-entry guards.

Undo: fight night only; takes back exactly what saving added (result, cards, punches, aftermath, the win/loss/draw
and KO win, the post-bout career statistics/tendencies/skills rows, a belt change) and opens the bout again.
Guards: SPECTATE/TOTAL refuse a bout with no punches thrown, and a fighter with no prize money.
No PySide6 needed; never touches data/.

    python tests/test_undo_result.py            (add --quiet, or -k name)
"""

from __future__ import annotations
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import argparse
import sys
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # so `api` can be imported from anywhere

from api.PrizeFighterAPI import Aftermath, BoutResult, PunchStats, ScoreCard   # noqa: E402
from tests.helpers import World                                     # noqa: E402
from tests.test_belt_history import title_bout                      # noqa: E402
from tests.test_results import Bout, aftermath, count, punches, spectate_ud   # noqa: E402

VERBOSE = True
TABLES = ("bout_results", "bout_scorecards", "bout_punch_stats", "bout_aftermath",
          "career_statistics", "tendencies", "skills", "belt_history")


def say(text: str) -> None:
    if VERBOSE:
        print(f"  {text}")


def snapshot(w: World, b: Bout) -> tuple:
    return (tuple(count(w, t) for t in TABLES), b.record(b.red), b.record(b.blue))


def refused(call, *args, contains: str) -> None:
    try:
        call(*args)
    except ValueError as exc:
        say(f"refused: {exc}")
        assert contains in str(exc), exc
    else:
        raise AssertionError("accepted")


# --------------------------------------------------------------------------- #
# Undo
# --------------------------------------------------------------------------- #
def test_undo_puts_everything_back_and_the_bout_can_be_recorded_again():
    """SPECTATE UD saved, undone: every table and both records as before; the bout is open; record it again."""
    w = World()
    try:
        b = Bout(w)
        before = snapshot(w, b)
        summary = w.api.record_bout_result(b.id, spectate_ud(b))
        say(f"saved, post-bout: {summary}")
        assert snapshot(w, b) != before
        undone = w.api.undo_bout_result(b.id)
        say(f"undone: removed {undone['removed']}")
        assert snapshot(w, b) == before
        assert w.api.get_bout_result(b.id) is None
        assert [p["bout_id"] for p in w.api.get_pending_bouts()] == [b.id]          # back on the card, to record
        w.api.record_bout_result(b.id, spectate_ud(b))                              # and recordable again
        assert b.record(b.red) == (6, 3, 1, 0)
    finally:
        w.close()


def test_undo_removes_the_post_bout_records():
    """Fighters with pre-fight records: the fight-night career statistics, tendencies and skills rows go, earlier
    rows stay."""
    w = World()
    try:
        b = Bout(w)
        with w.api._connect() as conn:                                             # test-only: earlier records (Friday)
            friday = (w.saturday - timedelta(days=1)).isoformat()
            for f in (b.red, b.blue):
                conn.execute("INSERT INTO career_statistics (fighter_id, total_fans, recorded_in_game_date, "
                             "recorded_real_date) VALUES (?, 100, ?, ?)", (f, friday, date.today().isoformat()))
        before = count(w, "career_statistics")
        w.api.record_bout_result(b.id, spectate_ud(b))
        added = count(w, "career_statistics") - before
        say(f"career statistics rows added on fight night: {added}")
        assert added == 2
        w.api.undo_bout_result(b.id)
        assert count(w, "career_statistics") == before
        assert [r["total_fans"] for r in w.api.get_career_statistics_history(b.red)][-1] == 100
    finally:
        w.close()


def test_undo_a_ko_and_a_draw():
    """A KO win takes back the win and the KO win; a draw takes back both draws."""
    w = World()
    try:
        b = Bout(w)
        before = snapshot(w, b)
        ko = BoutResult("SIMULATED", b.blue, "KO", end_round=2)
        w.api.record_bout_result(b.id, ko)
        assert b.record(b.blue) == (5, 2, 2, 1)
        w.api.undo_bout_result(b.id)
        assert snapshot(w, b) == before
        draw = BoutResult("TOTAL", None, "DRAW", draw_type="SD",
                          scorecards=(ScoreCard(1, None, 39, 37), ScoreCard(2, None, 37, 39), ScoreCard(3, None, 38, 38)),
                          punches=punches((b.red, b.blue), [None], landed=60, thrown=150), aftermath=aftermath((b.red, b.blue)))
        w.api.record_bout_result(b.id, draw)
        assert b.record(b.red)[3] == 1 and b.record(b.blue)[3] == 2
        w.api.undo_bout_result(b.id)
        assert snapshot(w, b) == before
    finally:
        w.close()


def test_undo_gives_the_belt_back():
    """A title changes hands, then is undone: the old champion holds it again and the belt history is as before.
    A vacant title won, then undone: vacant again."""
    w = World()
    try:
        a, c = w.fighter("US"), w.fighter("GB")
        title_bout(w, w.welterweight, a, c, 0, a)                                  # A crowned (vacant before)
        history = w.api.get_belt_history(w.welterweight)
        second, summary = title_bout(w, w.welterweight, a, c, 1, c)                # C beats A
        say(summary["title"])
        assert w.api.get_champion(w.welterweight)["fighter_id"] == c
        w.api.undo_bout_result(second)
        assert w.api.get_champion(w.welterweight)["fighter_id"] == a
        assert w.api.get_belt_history(w.welterweight) == history

        w2 = World()
        try:
            x, y = w2.fighter("US"), w2.fighter("MX")
            only, _ = title_bout(w2, w2.welterweight, x, y, 0, x)
            w2.api.undo_bout_result(only)
            assert w2.api.get_champion(w2.welterweight)["fighter_id"] is None
            assert w2.api.get_belt_history(w2.welterweight) == []
        finally:
            w2.close()
    finally:
        w.close()


def test_undo_only_on_fight_night():
    """Not before saving, not the day after, not an unknown bout; nothing changes when refused."""
    w = World()
    try:
        b = Bout(w)
        refused(w.api.undo_bout_result, b.id, contains="no saved result")
        w.api.record_bout_result(b.id, spectate_ud(b))
        after_save = snapshot(w, b)
        w.api.set_in_game_date(w.saturday + timedelta(days=2))                    # Monday
        refused(w.api.undo_bout_result, b.id, contains="fight night")
        assert snapshot(w, b) == after_save
        refused(w.api.undo_bout_result, 9999, contains="does not exist")
    finally:
        w.close()


# --------------------------------------------------------------------------- #
# Guards
# --------------------------------------------------------------------------- #
def test_no_punches_thrown_is_refused():
    """SPECTATE and TOTAL: an all-zero punch grid is refused; one punch thrown is enough. SIMULATED has none."""
    w = World()
    try:
        b = Bout(w)
        zero = tuple(replace(p, counts={k: (0, 0) for k in p.counts}) for p in spectate_ud(b).punches)
        found = w.api.validate_bout_result(b.id, replace(spectate_ud(b), punches=zero))
        say(f"SPECTATE: {found}")
        assert any("no punches were thrown" in p for p in found)
        total = BoutResult("TOTAL", b.red, "UD",
                           scorecards=(ScoreCard(1, None, 40, 36), ScoreCard(2, None, 40, 36), ScoreCard(3, None, 40, 36)),
                           punches=tuple(PunchStats(f, None, {k: (0, 0) for k in zero[0].counts}) for f in (b.red, b.blue)),
                           aftermath=aftermath((b.red, b.blue)))
        assert any("no punches were thrown" in p for p in w.api.validate_bout_result(b.id, total))
        one = dict.fromkeys(zero[0].counts, (0, 0)) | {"jab": (0, 1), "head": (0, 1)}
        assert w.api.validate_bout_result(b.id, replace(total, punches=(PunchStats(b.red, None, one),
                                                                      replace(total.punches[1])))) == []
        assert w.api.validate_bout_result(b.id, BoutResult("SIMULATED", b.red, "UD")) == []
    finally:
        w.close()


def test_no_prize_money_is_refused():
    """SPECTATE and TOTAL: a fighter with 0 prize money is refused, naming the corner."""
    w = World()
    try:
        b = Bout(w)
        good = spectate_ud(b)
        unpaid = replace(good, aftermath=(replace(good.aftermath[0], prize_money=0), good.aftermath[1]))
        found = w.api.validate_bout_result(b.id, unpaid)
        say(f"{found}")
        assert found == ["Red corner: no prize money. Type in the aftermath before saving."]
        both = replace(good, aftermath=tuple(Aftermath(a.fighter_id, 0, a.fans, a.xp, a.tendency_changes)
                                             for a in good.aftermath))
        assert len(w.api.validate_bout_result(b.id, both)) == 2
    finally:
        w.close()


# --------------------------------------------------------------------------- #
# Runner
# --------------------------------------------------------------------------- #
def main() -> int:
    global VERBOSE
    parser = argparse.ArgumentParser(description="Tests for undoing a result and the empty-entry guards")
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
