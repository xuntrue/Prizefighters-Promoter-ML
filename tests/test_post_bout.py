"""Tests for the career statistics, tendencies and skills written after a bout (api/post_bout.py).

Covers the arithmetic (head + body, punches taken, knockdowns both ways, fans), title defences and wins,
tendency changes (kept within 0-100), XP into skills (level-ups, traits kept, no XP, level 10), when an update is skipped (SIMULATED, no pre-fight data, pre-fight
data not from the Friday before, a newer record since), and reused (amber) pre-fight rows.
No PySide6 needed; never touches your data/ folder.

    python tests/test_post_bout.py            (add --quiet, or -k name)
"""

from __future__ import annotations
from dataclasses import replace
from datetime import date
from pathlib import Path

import argparse
import sys
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # so `api` can be imported from anywhere

from api.PrizeFighterAPI import (                                   # noqa: E402
    AFTERMATH_TENDENCIES, Aftermath, Attributes, BoutResult, CareerStatistics, FighterRecord, NewBout, NewFighter,
    PrefightSheet, PunchStats, ScoreCard, Skills, Tendencies,
)
from tests.helpers import World                                     # noqa: E402

VERBOSE = True
FRIDAY, SATURDAY, MONDAY = date(2026, 12, 11), date(2026, 12, 12), date(2026, 12, 7)
RED_CAREER = CareerStatistics(punches_thrown=900, punches_landed=400, punches_taken=300, knockdowns=2,
                              times_knocked_down=1, titles_won=1, titles_defended=0, total_fans=5000)
BLUE_CAREER = CareerStatistics(punches_thrown=500, punches_landed=200, punches_taken=250, total_fans=3000)
TENDENCIES = replace(Tendencies(), body_head=60, single_combinations=97, speed_power=40)


def say(text: str) -> None:
    if VERBOSE:
        print(f"  {text}")


def sheet(career: CareerStatistics) -> PrefightSheet:
    return PrefightSheet(career, TENDENCIES, Skills(2, 50), replace(Attributes(), jab=6.0))


def counts(head: tuple[int, int], body: tuple[int, int]) -> dict:
    """(landed, thrown) to the head and body; all of it thrown as jabs, so the types add up."""
    zero = (0, 0)
    out = {name: zero for name in ("cross", "lead_hook", "rear_hook", "lead_uppercut", "rear_uppercut", "counter")}
    return out | {"jab": (head[0] + body[0], head[1] + body[1]), "head": head, "body": body}


class Fight:
    """Red vs blue (records 5-1-0), a carded bout on Saturday 12 Dec, pre-fight data saved on `prefight_day`."""

    def __init__(self, w: World, rounds: int = 4, title: bool = False, champion: str | None = None,
                 prefight_day: date | None = FRIDAY) -> None:
        self.w, api = w, w.api
        def sign(last: str) -> int:
            return api.sign_fighter(NewFighter("T", last, "Town", "US", date(1995, 1, 1 + len(last)), 147, 68,
                                               "Orthodox", "Brawler", record=FighterRecord(5, 3, 1, 0)))
        self.red, self.blue = sign("Red"), sign("Blue")
        if champion:
            api.set_champion(w.welterweight, self.red if champion == "red" else self.blue)
        self.id = api.schedule_bout(NewBout(w.welterweight, self.red, self.blue, SATURDAY, 12 if title else rounds, title))
        api.save_card(SATURDAY, [(self.id, "MAIN")], 1)
        if prefight_day:
            api.set_in_game_date(prefight_day)
            api.save_bout_prefight(self.id, {self.red: sheet(RED_CAREER), self.blue: sheet(BLUE_CAREER)})
        api.set_in_game_date(SATURDAY)

    def total_result(self, winner: str | None, rounds: int, red_kd: int = 0, blue_kd: int = 0, changes=None) -> BoutResult:
        """TOTAL mode, a decision: red landed 120/300 (head 90/220, body 30/80), blue 70/200 (head 50/150, body 20/50).
        red_kd / blue_kd = the times THAT fighter went down."""
        side = {"red": self.red, "blue": self.blue, None: None}[winner]
        top = 10 * rounds
        cards = {"red": (top, top - rounds), "blue": (top - rounds, top), None: (top, top)}[winner]
        changes = changes or {}
        return BoutResult(
            "TOTAL", side, "UD" if winner else "DRAW", draw_type=None if winner else "UD",
            scorecards=tuple(ScoreCard(j, None, *cards) for j in (1, 2, 3)),
            punches=(PunchStats(self.red, None, counts((90, 220), (30, 80)), red_kd),
                     PunchStats(self.blue, None, counts((50, 150), (20, 50)), blue_kd)),
            aftermath=(Aftermath(self.red, 500, 6200, 300, changes.get("red", dict.fromkeys(AFTERMATH_TENDENCIES, 0))),
                       Aftermath(self.blue, 300, 2900, 200, changes.get("blue", dict.fromkeys(AFTERMATH_TENDENCIES, 0)))),
        )

    def career(self, fighter_id: int) -> CareerStatistics:
        return self.w.api.get_career_statistics(fighter_id)


def show(summary: dict) -> None:
    for part, per_fighter in summary.items():
        for fighter_id, outcome in per_fighter.items():
            say(f"{part} #{fighter_id}: " + (f"new record #{outcome}" if isinstance(outcome, int) else f"skipped ({outcome})"))


# --------------------------------------------------------------------------- #
def test_career_statistics_arithmetic():
    """Thrown/landed + head + body, taken + the opponent's landed, knockdowns both ways, fans = the new total."""
    w = World()
    try:
        f = Fight(w)
        summary = w.api.record_bout_result(f.id, f.total_result("red", 4, red_kd=1, blue_kd=2))
        show(summary)
        red, blue = f.career(f.red), f.career(f.blue)
        say(f"red: {red}")
        assert red == replace(RED_CAREER, punches_thrown=900 + 300, punches_landed=400 + 120, punches_taken=300 + 70,
                              knockdowns=2 + 2, times_knocked_down=1 + 1, total_fans=6200)
        assert blue == replace(BLUE_CAREER, punches_thrown=500 + 200, punches_landed=200 + 70, punches_taken=250 + 120,
                               knockdowns=1, times_knocked_down=2, total_fans=2900)   # fans can go down
        newest = w.api.get_career_statistics_history(f.red)[-1]
        assert newest["recorded_in_game_date"] == "2026-12-12" and newest["recorded_real_date"] == date.today().isoformat()
    finally:
        w.close()


def test_spectate_rounds_are_summed():
    """SPECTATE: the rounds are added up (two rounds of 10/20 head + 5/10 body = 30 landed, 60 thrown)."""
    w = World()
    try:
        f = Fight(w, rounds=4)
        rows = tuple(PunchStats(fid, rnd, counts((10, 20), (5, 10)), 0) for fid in (f.red, f.blue) for rnd in (1, 2))
        result = BoutResult("SPECTATE", f.red, "KO", end_round=2, stoppage_time_cs=6000,
                            scorecards=tuple(ScoreCard(j, 1, 10, 9) for j in (1, 2, 3)), punches=rows,
                            aftermath=(Aftermath(f.red, 0, 5100, 0), Aftermath(f.blue, 0, 3000, 0)))
        show(w.api.record_bout_result(f.id, result))
        assert (f.career(f.red).punches_landed, f.career(f.red).punches_thrown) == (400 + 30, 900 + 60)
        assert f.career(f.blue).punches_taken == 250 + 30
    finally:
        w.close()


def test_titles():
    """Champion wins: defended + 1. Challenger wins: won + 1 (the champion gets nothing). Vacant: the winner's
    won + 1. A draw: nothing."""
    cases = (("red", "red", (0, 1), (0, 0)), ("red", "blue", (0, 0), (1, 0)),
             (None, "blue", (0, 0), (1, 0)), ("red", None, (0, 0), (0, 0)))
    for champion, winner, red_change, blue_change in cases:
        w = World()
        try:
            f = Fight(w, title=True, champion=champion)
            w.api.record_bout_result(f.id, f.total_result(winner, 12))
            red, blue = f.career(f.red), f.career(f.blue)
            got = ((red.titles_won - RED_CAREER.titles_won, red.titles_defended - RED_CAREER.titles_defended),
                   (blue.titles_won - BLUE_CAREER.titles_won, blue.titles_defended - BLUE_CAREER.titles_defended))
            say(f"champion {champion or 'vacant'}, winner {winner or 'draw'}: (won, defended) red {got[0]}, blue {got[1]}")
            assert got == (red_change, blue_change)
        finally:
            w.close()


def test_tendencies_move_by_the_changes_within_0_100():
    """body_head 60 + 5 = 65; single_combinations 97 + 10 = 100 (not 107); speed_power 40 - 15 = 25;
    the half-specific tendencies carry over. No change at all: no new record."""
    w = World()
    try:
        f = Fight(w)
        changes = {"red": {"body_head": 5, "single_combinations": 10, "speed_power": -15, "inside_outside": 0, "block_dodge": 0}}
        summary = w.api.record_bout_result(f.id, f.total_result("red", 4, changes=changes))
        show(summary)
        assert w.api.get_tendencies(f.red) == replace(TENDENCIES, body_head=65, single_combinations=100, speed_power=25)
        assert summary["tendencies"][f.blue] == "no tendency changed" and w.api.get_tendencies(f.blue) == TENDENCIES
    finally:
        w.close()


def test_skills_gain_the_bouts_xp():
    """Both start at level 2 with 50 XP (bar 300). Red +300 -> 350 -> level 3 with 50; blue +200 -> 250 at
    level 2. Traits carry over; the new rows are dated the bout day."""
    w = World()
    try:
        f = Fight(w)
        before = w.api.get_skills(f.red)
        summary = w.api.record_bout_result(f.id, f.total_result("red", 4))
        show(summary)
        red, blue = w.api.get_skills(f.red), w.api.get_skills(f.blue)
        assert (red.level, red.xp) == (3, 50) and red.traits == before.traits
        assert (blue.level, blue.xp) == (2, 250)
        assert isinstance(summary["skills"][f.red], int)
        assert w.api.get_skills_history(f.red)[-1]["recorded_in_game_date"] == "2026-12-12"
    finally:
        w.close()


def test_no_xp_or_top_level_writes_no_skills_record():
    w = World()
    try:
        f = Fight(w)
        result = f.total_result("red", 4)
        result = replace(result, aftermath=(replace(result.aftermath[0], xp=0), result.aftermath[1]))
        summary = w.api.record_bout_result(f.id, result)
        assert summary["skills"][f.red] == "no XP gained" and len(w.api.get_skills_history(f.red)) == 1
    finally:
        w.close()
    w = World()
    try:
        f = Fight(w, prefight_day=None)
        w.api.set_in_game_date(FRIDAY)
        top = PrefightSheet(RED_CAREER, TENDENCIES, Skills(10, 1000), replace(Attributes(), jab=6.0))
        w.api.save_bout_prefight(f.id, {f.red: top, f.blue: sheet(BLUE_CAREER)})
        w.api.set_in_game_date(SATURDAY)
        summary = w.api.record_bout_result(f.id, f.total_result("red", 4))
        assert summary["skills"][f.red] == "already at level 10", summary["skills"]
    finally:
        w.close()


def test_skipped_without_fresh_pre_fight_data():
    """SIMULATED, no pre-fight data, or pre-fight data from the Monday: the result saves, the updates are skipped."""
    for label, prefight_day, simulated in (("simulated", FRIDAY, True), ("no pre-fight data", None, False),
                                           ("saved on the Monday", MONDAY, False)):
        w = World()
        try:
            f = Fight(w, prefight_day=prefight_day)
            before = len(w.api.get_career_statistics_history(f.red))
            result = BoutResult("SIMULATED", f.red, "UD") if simulated else f.total_result("red", 4)
            summary = w.api.record_bout_result(f.id, result)
            reason = summary["career_statistics"][f.red]
            say(f"{label}: {reason}")
            assert isinstance(reason, str) and len(w.api.get_career_statistics_history(f.red)) == before
            assert isinstance(summary["skills"][f.red], str)                 # no skills record either
            assert w.api.get_bout_result(f.id) is not None                  # the result itself is saved
        finally:
            w.close()


def test_reused_amber_rows_count_but_a_newer_record_does_not():
    """Red's career row is from Monday and unchanged on Friday (reused, amber): still updated. Blue got a
    newer career row after the pre-fight save: skipped."""
    w = World()
    try:
        f = Fight(w, prefight_day=None)
        w.api.add_career_statistics(f.red, RED_CAREER)                      # Monday's row
        w.api.set_in_game_date(FRIDAY)
        saved = w.api.save_bout_prefight(f.id, {f.red: sheet(RED_CAREER), f.blue: sheet(BLUE_CAREER)})
        assert "career_statistics" in saved["fighters"][f.red]["reused"]
        w.api.add_career_statistics(f.blue, replace(BLUE_CAREER, total_fans=3100))   # after the pre-fight save
        w.api.set_in_game_date(SATURDAY)
        summary = w.api.record_bout_result(f.id, f.total_result("red", 4))
        show(summary)
        assert isinstance(summary["career_statistics"][f.red], int)
        assert "newer record" in summary["career_statistics"][f.blue]
    finally:
        w.close()


def test_next_pre_fight_starts_from_the_post_bout_record():
    """The next pre-fight form loads the post-bout record (amber: nothing to re-enter)."""
    w = World()
    try:
        f = Fight(w)
        w.api.record_bout_result(f.id, f.total_result("red", 4))
        base = w.api.get_prefight_career_baseline(f.red)
        assert base.has_recent_record and base.loaded.punches_thrown == 1200
        assert w.api.evaluate_career_update(base, base.loaded)["state"] == "amber"
    finally:
        w.close()


# --------------------------------------------------------------------------- #
def main() -> int:
    global VERBOSE
    parser = argparse.ArgumentParser(description="Tests for post-bout career statistics and tendencies")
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
