"""Tests for the career statistics, tendencies and skills written after a bout (api/post_bout.py).

Covers the arithmetic (head + body, punches taken, knockdowns both ways, fans), title defences and wins,
tendency changes (kept within 0-100), XP into skills (level-ups, traits kept, no XP, level 10), and which record
each part builds on: SIMULATED writes nothing; with no earlier bout the newest record counts whatever its date
(none at all: zero for a true debut, skipped otherwise; tendencies always skipped); after a fight, only a record
dated from that fight to the day before counts (older is outdated, fight day is refused).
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
                            aftermath=(Aftermath(f.red, 400, 5100, 0), Aftermath(f.blue, 250, 3000, 0)))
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
    the half-specific tendencies carry over. No change at all: still a new record (same values, dated fight night)."""
    w = World()
    try:
        f = Fight(w)
        changes = {"red": {"body_head": 5, "single_combinations": 10, "speed_power": -15, "inside_outside": 0, "block_dodge": 0}}
        summary = w.api.record_bout_result(f.id, f.total_result("red", 4, changes=changes))
        show(summary)
        assert w.api.get_tendencies(f.red) == replace(TENDENCIES, body_head=65, single_combinations=100, speed_power=25)
        assert isinstance(summary["tendencies"][f.blue], int) and w.api.get_tendencies(f.blue) == TENDENCIES
        assert w.api.get_tendency_history(f.blue)[-1]["recorded_in_game_date"] == "2026-12-12"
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


def test_no_xp_or_top_level_still_writes_a_dated_skills_record():
    """0 XP, or already level 10: the values don't change, but the record is still written on fight night."""
    w = World()
    try:
        f = Fight(w)
        result = f.total_result("red", 4)
        result = replace(result, aftermath=(replace(result.aftermath[0], xp=0), result.aftermath[1]))
        summary = w.api.record_bout_result(f.id, result)
        history = w.api.get_skills_history(f.red)
        assert isinstance(summary["skills"][f.red], int) and len(history) == 2
        assert (history[-1]["level"], history[-1]["xp"], history[-1]["recorded_in_game_date"]) == (2, 50, "2026-12-12")
    finally:
        w.close()
    w = World()
    try:
        f = Fight(w, prefight_day=None)
        w.api.set_in_game_date(FRIDAY)
        top = PrefightSheet(RED_CAREER, TENDENCIES, Skills(10, 1000), replace(Attributes(), jab=6.0))
        w.api.save_bout_prefight(f.id, {f.red: top, f.blue: sheet(BLUE_CAREER)})
        w.api.set_in_game_date(SATURDAY)
        w.api.record_bout_result(f.id, f.total_result("red", 4))
        skills = w.api.get_skills(f.red)
        assert (skills.level, skills.xp) == (10, 1000)
    finally:
        w.close()


def test_simulated_writes_nothing():
    w = World()
    try:
        f = Fight(w)
        before = len(w.api.get_career_statistics_history(f.red))
        summary = w.api.record_bout_result(f.id, BoutResult("SIMULATED", f.red, "UD"))
        show(summary)
        assert all(summary[part][f.red] == "a simulated bout records no fight data" for part in summary)
        assert len(w.api.get_career_statistics_history(f.red)) == before
        assert w.api.get_bout_result(f.id) is not None                      # the result itself is saved
    finally:
        w.close()


def test_no_earlier_bout_uses_the_newest_record_whatever_its_date():
    """No bout recorded before (here 5-1-0, signed with a record): the newest record counts even from the Monday.
    Without any pre-fight data: career statistics build on the all-zero record written at signing; tendencies
    and skills have no record, and zeros would be wrong for a 5-1-0 fighter, so they are skipped."""
    w = World()
    try:
        f = Fight(w, prefight_day=MONDAY)                                  # saved on the Monday, not the Friday
        summary = w.api.record_bout_result(f.id, f.total_result("red", 4))
        show(summary)
        assert all(isinstance(summary[part][f.red], int) for part in ("career_statistics", "tendencies", "skills"))
        assert f.career(f.red).punches_thrown == 900 + 300
    finally:
        w.close()
    w = World()
    try:
        f = Fight(w, prefight_day=None)                                    # no records at all
        summary = w.api.record_bout_result(f.id, f.total_result("red", 4))
        show(summary)
        # signing writes an all-zero career record, so career statistics build on it; the others have nothing
        assert isinstance(summary["career_statistics"][f.red], int) and f.career(f.red).punches_thrown == 300
        assert all("no earlier" in summary[part][f.red] for part in ("tendencies", "skills"))
    finally:
        w.close()


def test_true_debut_without_records_starts_from_zero():
    """0-0-0 and no records: career statistics from zero, skills from level 0 (+300 XP -> level 1 with 200),
    tendencies skipped (there is nothing to start from)."""
    w = World()
    try:
        red, blue = w.fighter("US"), w.fighter("GB")                     # signed 0-0-0
        bout = w.api.schedule_bout(NewBout(w.welterweight, red, blue, SATURDAY, 4))
        w.api.save_card(SATURDAY, [(bout, "MAIN")], 1)
        w.api.set_in_game_date(SATURDAY)
        f = Fight.__new__(Fight)
        f.w, f.red, f.blue, f.id = w, red, blue, bout
        summary = w.api.record_bout_result(bout, f.total_result("red", 4))
        show(summary)
        assert w.api.get_career_statistics(red) == CareerStatistics(punches_thrown=300, punches_landed=120,
                                                                    punches_taken=70, total_fans=6200)
        skills = w.api.get_skills(red)
        assert (skills.level, skills.xp) == (1, 200)
        assert summary["tendencies"][red] == "no earlier tendencies record to start from"
    finally:
        w.close()


def _next_bout(f: Fight, saturday: date, monday: date) -> int:
    """The same pair again on `saturday`, booked and carded on `monday`."""
    api = f.w.api
    api.set_in_game_date(monday)
    bout = api.schedule_bout(NewBout(f.w.welterweight, f.red, f.blue, saturday, 4))
    api.save_card(saturday, [(bout, "MAIN")], 1)
    return bout


def test_after_a_fight_the_window_runs_from_that_fight_to_the_day_before():
    """Fight 1 on Sat 12 Dec writes records dated 12 Dec. Fight 2 on Sat 19 Dec: red's newest records are from
    12 Dec (the last fight: allowed, no pre-fight data needed); blue gets a career record on Mon 14 Dec (inside
    the window: used) and then one on fight day (refused)."""
    w = World()
    try:
        f = Fight(w)
        w.api.record_bout_result(f.id, f.total_result("red", 4))
        second = _next_bout(f, date(2026, 12, 19), date(2026, 12, 14))
        after_first = f.career(f.blue)
        w.api.add_career_statistics(f.blue, replace(after_first, total_fans=3500))          # Monday 14 Dec
        w.api.set_in_game_date(date(2026, 12, 19))
        f.id = second
        summary = w.api.record_bout_result(second, f.total_result("blue", 4))
        show(summary)
        assert all(isinstance(summary[part][f.red], int) for part in ("career_statistics", "tendencies", "skills"))
        assert f.career(f.red).punches_thrown == 900 + 300 + 300
        assert isinstance(summary["career_statistics"][f.blue], int)                       # built on Monday's row
        assert f.career(f.blue).punches_thrown == after_first.punches_thrown + 200
    finally:
        w.close()
    w = World()
    try:
        f = Fight(w)
        w.api.record_bout_result(f.id, f.total_result("red", 4))
        second = _next_bout(f, date(2026, 12, 19), date(2026, 12, 14))
        w.api.set_in_game_date(date(2026, 12, 19))
        w.api.add_career_statistics(f.red, replace(f.career(f.red), total_fans=7000))     # on fight day
        f.id = second
        summary = w.api.record_bout_result(second, f.total_result("red", 4))
        show(summary)
        assert "fight day" in summary["career_statistics"][f.red]
        assert isinstance(summary["tendencies"][f.red], int)                               # judged separately
    finally:
        w.close()


def test_records_older_than_the_last_fight_are_outdated():
    """Fight 1 is SIMULATED (no post-bout records), so the newest records are from Fri 11 Dec, before it.
    Fight 2 without new pre-fight data: skipped as outdated. With the Friday 18 Dec pre-fight save: updated."""
    for refresh in (False, True):
        w = World()
        try:
            f = Fight(w)
            w.api.record_bout_result(f.id, BoutResult("SIMULATED", f.red, "UD"))
            second = _next_bout(f, date(2026, 12, 19), date(2026, 12, 14))
            if refresh:
                w.api.set_in_game_date(date(2026, 12, 18))
                w.api.save_bout_prefight(second, {f.red: sheet(replace(RED_CAREER, total_fans=5100)),
                                                  f.blue: sheet(replace(BLUE_CAREER, total_fans=3100))})
            w.api.set_in_game_date(date(2026, 12, 19))
            f.id = second
            summary = w.api.record_bout_result(second, f.total_result("red", 4))
            show(summary)
            for part in ("career_statistics", "tendencies", "skills"):
                outcome = summary[part][f.red]
                if refresh:
                    assert isinstance(outcome, int), (part, outcome)
                else:
                    assert "older than the last fight (2026-12-12)" in outcome, (part, outcome)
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
