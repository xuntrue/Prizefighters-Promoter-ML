"""Tests for bout results (api/results.py, schema version 17).

Covers the scorecard verdict (UD/SD/MD/draw), stoppage times, the three recording modes (SPECTATE, TOTAL,
SIMULATED), every validation rule, the day-of-the-event rule, record updates, the database constraints
and the two upgrade paths (from version 16 and from version 1). No PySide6 needed; never touches data/.

    python tests/test_results.py            (add --quiet, or -k name)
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
    AFTERMATH_TENDENCIES, PUNCH_FIELDS, PUNCH_TYPES, Aftermath, BoutResult, FighterRecord, NewBout, NewFighter, PrizefighterAPI,
    PunchStats, ScoreCard, decision_from_cards, format_stoppage_time, parse_stoppage_time,
)
from tests.helpers import World                                     # noqa: E402

VERBOSE = True


def say(text: str) -> None:
    if VERBOSE:
        print(f"  {text}")


# --------------------------------------------------------------------------- #
# Builders
# --------------------------------------------------------------------------- #
class Bout:
    """A carded 4-round bout between two fighters with records, with the in-game date set to fight night."""

    def __init__(self, w: World, rounds: int = 4) -> None:
        self.w = w
        api = w.api
        self.red = api.sign_fighter(NewFighter("Red", "Rojo", "T", "US", date(1995, 1, 1), 147, 68, "Orthodox", "Brawler",
                                               record=FighterRecord(5, 3, 1, 0)))
        self.blue = api.sign_fighter(NewFighter("Blue", "Azul", "T", "US", date(1996, 1, 1), 147, 68, "Orthodox", "Brawler",
                                                record=FighterRecord(4, 1, 2, 1)))
        self.id = api.schedule_bout(NewBout(w.welterweight, self.red, self.blue, w.saturday, rounds))
        api.save_card(w.saturday, [(self.id, "MAIN")], 1)
        api.set_in_game_date(w.saturday)

    def record(self, fighter_id: int) -> tuple[int, int, int, int]:
        r = self.w.api.get_record_for_fighter(fighter_id)
        return r["wins"], r["ko_wins"], r["losses"], r["draws"]


def cards(rounds: int, *judge_scores: list[tuple[int, int]]) -> tuple[ScoreCard, ...]:
    """Per-round cards; judge_scores[j] is that judge's list of (red, blue) per round (repeated if shorter)."""
    out = []
    for judge, scores in enumerate(judge_scores, start=1):
        for rnd in range(1, rounds + 1):
            red, blue = scores[(rnd - 1) % len(scores)]
            out.append(ScoreCard(judge, rnd, red, blue))
    return tuple(out)


def counts(landed: int = 5, thrown: int = 12) -> dict[str, tuple[int, int]]:
    """Each of the six punch types landed/thrown; head gets 4/6 of them and body 2/6, so types = head + body."""
    out = {name: (landed, thrown) for name in PUNCH_TYPES}
    out |= {"head": (4 * landed, 4 * thrown), "body": (2 * landed, 2 * thrown), "counter": (1, 2)}
    return out


def punches(fighters: tuple[int, int], rounds: list[int | None], landed: int = 5, thrown: int = 12, knockdowns: dict | None = None):
    knockdowns = knockdowns or {}
    return tuple(
        PunchStats(f, r, counts(landed, thrown), knockdowns.get((f, r), 0))
        for f in fighters for r in rounds
    )


def aftermath(fighters: tuple[int, int]) -> tuple[Aftermath, ...]:
    return (Aftermath(fighters[0], 600, 1200, 300, {"body_head": 2, **dict.fromkeys(AFTERMATH_TENDENCIES[1:], 0)}),
            Aftermath(fighters[1], 400, 300, 150))


def spectate_ud(b: Bout) -> BoutResult:
    """Red wins every round on every card: UD for red."""
    return BoutResult("SPECTATE", b.red, "UD", scorecards=cards(4, [(10, 9)], [(10, 9)], [(10, 9)]),
                      punches=punches((b.red, b.blue), [1, 2, 3, 4]), aftermath=aftermath((b.red, b.blue)))


def problems(w: World, b: Bout, result: BoutResult) -> list[str]:
    found = w.api.validate_bout_result(b.id, result)
    for p in found:
        say(f"refused: {p}")
    return found


def count(w: World, table: str) -> int:
    with sqlite3.connect(w.api._db_path) as conn:   # test-only peek at the database
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


# --------------------------------------------------------------------------- #
# Pure rules
# --------------------------------------------------------------------------- #
def test_decision_from_cards():
    """Wins: UD 3-0, SD 2-1, MD 2-0 with one even. Draws: UD all even, SD 1-1 with one even, MD 1-0 with two even."""
    cases = {
        ((40, 36), (39, 37), (38, 38)): ("MD", "red"),
        ((40, 36), (39, 37), (37, 39)): ("SD", "red"),
        ((36, 40), (37, 39), (37, 39)): ("UD", "blue"),
        ((38, 38), (38, 38), (38, 38)): ("UD", None),
        ((39, 37), (37, 39), (38, 38)): ("SD", None),
        ((39, 37), (38, 38), (38, 38)): ("MD", None),
    }
    for scores, expected in cases.items():
        got = decision_from_cards(dict(zip((1, 2, 3), scores)))
        say(f"{scores} -> {got}")
        assert got == expected


def test_stoppage_time_format():
    """0'00"00 = minutes'seconds"hundredths, stored as hundredths of a second."""
    assert parse_stoppage_time("2'15\"40") == 13540 and format_stoppage_time(13540) == "2'15\"40"
    assert parse_stoppage_time("0'00\"00") == 0 and parse_stoppage_time("3'00\"00") == 18000
    assert parse_stoppage_time("1'75\"00") is None and parse_stoppage_time("abc") is None


def test_punch_types_add_up_to_head_plus_body():
    """jab + cross + hooks + uppercuts = head + body, for landed and thrown, per round (and in TOTAL mode).
    Counter is in neither sum."""
    w = World()
    try:
        b = Bout(w)
        good = spectate_ud(b)
        assert problems(w, b, good) == []
        off = dict(counts())
        off["body"] = (off["body"][0] - 1, off["body"][1])           # one landed punch missing a target
        rows = list(good.punches)
        rows[3] = PunchStats(rows[3].fighter_id, rows[3].round, off, 0)
        found = problems(w, b, replace(good, punches=tuple(rows)))
        assert len(found) == 1 and "landed by type (30) don't add up to head + body (29)" in found[0] and "round 4" in found[0]
        heavy = dict(counts(), counter=(99, 99))                       # counters change nothing
        assert problems(w, b, replace(good, punches=tuple(PunchStats(p.fighter_id, p.round, heavy, 0) for p in good.punches))) == []
        total = BoutResult("TOTAL", b.red, "UD", scorecards=(ScoreCard(1, None, 40, 36), ScoreCard(2, None, 40, 36), ScoreCard(3, None, 39, 37)),
                           punches=(PunchStats(b.red, None, counts(), 0), PunchStats(b.blue, None, dict(counts(), head=(20, 47)), 0)),
                           aftermath=aftermath((b.red, b.blue)))
        found = problems(w, b, total)
        assert len(found) == 1 and "Blue corner (totals): punches thrown" in found[0]
    finally:
        w.close()


# --------------------------------------------------------------------------- #
# Saving in each mode
# --------------------------------------------------------------------------- #
def test_spectate_decision_saves_everything_and_updates_records():
    """SPECTATE UD: 12 card rows (3 judges x 4 rounds), 8 punch rows, 2 aftermath rows; red 6-1, blue 4-3-1."""
    w = World()
    try:
        b = Bout(w)
        w.api.record_bout_result(b.id, spectate_ud(b))
        saved = w.api.get_bout_result(b.id)
        say(f"saved: {saved['method']} for #{saved['winner_fighter_id']}, end round {saved['end_round']}, "
            f"{len(saved['scorecards'])} card rows, {len(saved['punches'])} punch rows, {len(saved['aftermath'])} aftermath rows")
        assert (saved["method"], saved["winner_fighter_id"], saved["end_round"], saved["recording_mode"]) == ("UD", b.red, 4, "SPECTATE")
        assert (len(saved["scorecards"]), len(saved["punches"]), len(saved["aftermath"])) == (12, 8, 2)
        assert saved["recorded_in_game_date"] == "2026-12-12" and saved["recorded_real_date"] == date.today().isoformat()
        assert b.record(b.red) == (6, 3, 1, 0) and b.record(b.blue) == (4, 1, 3, 1)
        assert w.api.get_pending_bouts() == []                               # completed
        try:
            w.api.record_bout_result(b.id, spectate_ud(b))
        except ValueError as exc:
            say(f"second result -> {exc}")
        else:
            raise AssertionError("a second result was accepted")
    finally:
        w.close()


def test_ko_scores_only_completed_rounds_and_counts_a_ko_win():
    """KO in round 3 at 1'42"05: cards for rounds 1-2, punches for rounds 1-3; blue gets a win AND a KO win."""
    w = World()
    try:
        b = Bout(w)
        result = BoutResult("SPECTATE", b.blue, "KO", end_round=3, stoppage_time_cs=parse_stoppage_time("1'42\"05"),
                            scorecards=cards(2, [(10, 9)], [(10, 9)], [(10, 10)]),   # red ahead: fine for a KO
                            punches=punches((b.red, b.blue), [1, 2, 3]), aftermath=aftermath((b.red, b.blue)))
        assert problems(w, b, result) == []
        w.api.record_bout_result(b.id, result)
        saved = w.api.get_bout_result(b.id)
        assert saved["end_round"] == 3 and saved["stoppage_time_cs"] == 10205
        assert b.record(b.blue) == (5, 2, 2, 1) and b.record(b.red) == (5, 3, 2, 0)
        wrong = replace(result, scorecards=cards(3, [(10, 9)], [(10, 9)], [(10, 10)]))
        assert problems(w, b, wrong)                                         # round 3 can't be scored
    finally:
        w.close()


def test_stoppage_in_round_one_has_no_scorecards():
    w = World()
    try:
        b = Bout(w)
        result = BoutResult("SPECTATE", b.red, "TKO", end_round=1, stoppage_time_cs=5000, tko_reason="referee stoppage",
                            punches=punches((b.red, b.blue), [1]), aftermath=aftermath((b.red, b.blue)))
        assert problems(w, b, result) == []
        assert problems(w, b, replace(result, scorecards=cards(1, [(10, 9)], [(10, 9)], [(10, 9)])))
    finally:
        w.close()


def test_total_mode_draw():
    """TOTAL: one totals row per judge and per fighter. A split draw: both fighters get a draw."""
    w = World()
    try:
        b = Bout(w)
        result = BoutResult("TOTAL", None, "DRAW", draw_type="SD",
                            scorecards=(ScoreCard(1, None, 39, 37), ScoreCard(2, None, 37, 39), ScoreCard(3, None, 38, 38)),
                            punches=punches((b.red, b.blue), [None], landed=60, thrown=150), aftermath=aftermath((b.red, b.blue)))
        w.api.record_bout_result(b.id, result)
        saved = w.api.get_bout_result(b.id)
        assert all(c["round"] is None for c in saved["scorecards"]) and len(saved["punches"]) == 2
        assert saved["method"] == "DRAW" and saved["draw_type"] == "SD"
        assert b.record(b.red) == (5, 3, 1, 1) and b.record(b.blue) == (4, 1, 2, 2)
    finally:
        w.close()


def test_simulated_records_only_the_result():
    """SIMULATED: winner, method and round only; a stoppage time, cards, punches or aftermath are refused."""
    w = World()
    try:
        b = Bout(w)
        result = BoutResult("SIMULATED", b.red, "TKO", end_round=2)
        assert problems(w, b, replace(result, stoppage_time_cs=3000))
        assert problems(w, b, replace(result, aftermath=aftermath((b.red, b.blue))))
        w.api.record_bout_result(b.id, result)
        saved = w.api.get_bout_result(b.id)
        assert saved["recording_mode"] == "SIMULATED" and saved["stoppage_time_cs"] is None
        assert saved["scorecards"] == saved["punches"] == saved["aftermath"] == []
        assert b.record(b.red) == (6, 4, 1, 0)
    finally:
        w.close()


# --------------------------------------------------------------------------- #
# Validation
# --------------------------------------------------------------------------- #
def test_scorecards_must_agree_with_a_decision():
    """The result says UD for red, but one judge has it even (that's MD): refused, nothing saved."""
    w = World()
    try:
        b = Bout(w)
        md_cards = cards(4, [(10, 9)], [(10, 9)], [(10, 10)])
        result = replace(spectate_ud(b), scorecards=md_cards)
        found = problems(w, b, result)
        assert found and "MD for the red corner" in found[0]
        assert problems(w, b, replace(result, method="MD")) == []
        try:
            w.api.record_bout_result(b.id, result)
        except ValueError:
            pass
        assert count(w, "bout_results") == 0 and b.record(b.red) == (5, 3, 1, 0)
    finally:
        w.close()


def test_a_draw_is_a_decision_of_a_kind():
    """A draw needs its kind (UD/SD/MD), even when simulated; the cards must agree with that kind;
    a win can't have a draw type."""
    w = World()
    try:
        b = Bout(w)
        md_draw = cards(4, [(10, 9), (9, 10)], [(10, 10)], [(10, 9), (10, 10)])   # 38-38, 40-40, 40-38: two even, one red
        base = BoutResult("SPECTATE", None, "DRAW", scorecards=md_draw,
                          punches=punches((b.red, b.blue), [1, 2, 3, 4]), aftermath=aftermath((b.red, b.blue)))
        assert any("choose the kind of draw" in x for x in problems(w, b, base))                # no kind
        found = problems(w, b, replace(base, draw_type="SD"))
        assert found and "say a majority draw, not a split draw" in found[0]
        assert problems(w, b, replace(base, draw_type="MD")) == []
        assert problems(w, b, replace(spectate_ud(b), draw_type="UD"))                          # a win with a draw type
        assert problems(w, b, BoutResult("SIMULATED", None, "DRAW"))                             # simulated: still needs it
        w.api.record_bout_result(b.id, BoutResult("SIMULATED", None, "DRAW", draw_type="UD"))
        assert w.api.get_bout_result(b.id)["draw_type"] == "UD"
    finally:
        w.close()


def test_knockdowns_decide_the_round():
    """A knockdown makes the round 10-8 for the other fighter on every card, two make it 10-7, equal numbers
    cancel out. The stopped round of a KO isn't scored, so it isn't checked; neither is TOTAL mode."""
    w = World()
    try:
        b = Bout(w)
        good = spectate_ud(b)                                    # red wins every round 10-9 on every card

        def with_down(knockdowns: dict, scores_r2=None):
            rows = punches((b.red, b.blue), [1, 2, 3, 4], knockdowns=knockdowns)
            cards_ = good.scorecards if scores_r2 is None else tuple(
                ScoreCard(c.judge, c.round, *scores_r2) if c.round == 2 else c for c in good.scorecards)
            return replace(good, punches=rows, scorecards=cards_)

        found = problems(w, b, with_down({(b.red, 2): 1}))      # red down once in round 2, cards still 10-9 red
        assert len(found) == 1 and "every judge must score it 10-8 to Azul" in found[0] and "judge 1 has 10-9" in found[0]
        assert problems(w, b, with_down({(b.red, 2): 1}, (8, 10))) == []       # 30-27 + 8-10 = 38-37: still UD for red
        assert problems(w, b, with_down({(b.blue, 2): 2}, (10, 9)))            # blue down twice: must be 10-7
        assert problems(w, b, with_down({(b.blue, 2): 2}, (10, 7))) == []
        assert problems(w, b, with_down({(b.red, 2): 1, (b.blue, 2): 2}, (10, 8))) == []   # 1 vs 2: 10-8 red
        assert problems(w, b, with_down({(b.red, 2): 1, (b.blue, 2): 1})) == []            # equal: no rule (10-9 fine)

        ko = BoutResult("SPECTATE", b.red, "KO", end_round=3, stoppage_time_cs=4000,
                        scorecards=cards(2, [(10, 9)], [(10, 9)], [(10, 9)]),
                        punches=punches((b.red, b.blue), [1, 2, 3], knockdowns={(b.blue, 3): 1}),
                        aftermath=aftermath((b.red, b.blue)))
        assert problems(w, b, ko) == []                          # the knockdown was in the stopped round 3
        total = BoutResult("TOTAL", b.red, "UD",
                           scorecards=(ScoreCard(1, None, 40, 36), ScoreCard(2, None, 40, 36), ScoreCard(3, None, 39, 37)),
                           punches=punches((b.red, b.blue), [None], knockdowns={(b.blue, None): 1}),
                           aftermath=aftermath((b.red, b.blue)))
        assert problems(w, b, total) == []                       # totals: rounds unknown, not checked
    finally:
        w.close()


def test_the_other_rules():
    """10-point must, landed <= thrown, prize money, the 3 knockdown rule, stoppage details, missing rounds."""
    w = World()
    try:
        b = Bout(w)
        good = spectate_ud(b)
        assert problems(w, b, good) == []
        assert problems(w, b, replace(good, scorecards=cards(4, [(9, 8)], [(10, 9)], [(10, 9)])))       # nobody scored 10
        assert problems(w, b, replace(good, punches=punches((b.red, b.blue), [1, 2, 3, 4], landed=13, thrown=12)))
        assert problems(w, b, replace(good, punches=punches((b.red, b.blue), [1, 2, 3])))              # round 4 missing
        assert problems(w, b, replace(good, aftermath=(Aftermath(b.red, 1001), Aftermath(b.blue))))
        assert problems(w, b, replace(good, end_round=2))                                              # decisions go the distance
        assert problems(w, b, replace(good, winner_fighter_id=None))                                   # UD needs a winner
        tko = BoutResult("SPECTATE", b.red, "TKO", end_round=2, stoppage_time_cs=9000, tko_reason="3 knockdown rule",
                         scorecards=cards(1, [(10, 8)], [(10, 8)], [(10, 8)]),
                         punches=punches((b.red, b.blue), [1, 2], knockdowns={(b.blue, 2): 2}), aftermath=aftermath((b.red, b.blue)))
        assert problems(w, b, tko)                                                                     # only 2 knockdowns
        assert problems(w, b, replace(tko, punches=punches((b.red, b.blue), [1, 2], knockdowns={(b.blue, 2): 3}))) == []
        assert problems(w, b, replace(tko, stoppage_time_cs=None))                                     # time missing
        assert problems(w, b, replace(tko, stoppage_time_cs=18001))                                    # past 3'00"00
        assert problems(w, b, replace(tko, end_round=5))                                               # only 4 rounds
    finally:
        w.close()


def test_only_on_fight_night_and_only_for_bouts_on_a_card():
    w = World()
    try:
        b = Bout(w)
        w.api.set_in_game_date(date(2026, 12, 11))                                     # the Friday before
        try:
            w.api.record_bout_result(b.id, spectate_ud(b))
        except ValueError as exc:
            say(f"Friday -> {exc}")
        else:
            raise AssertionError("recorded on the wrong day")
        open_, message = w.api.get_results_status(w.saturday)
        assert not open_
        w.api.set_in_game_date(w.saturday)
        assert w.api.get_results_status(w.saturday)[0]
        cards_list = w.api.get_result_cards()
        say(f"result cards: {cards_list}")
        assert cards_list[0]["open_count"] == 1
    finally:
        w.close()


def test_completed_bout_frees_the_fighter_and_closes_pre_fight():
    """After the result: retiring is allowed (no pending bouts); the card can no longer be edited."""
    w = World()
    try:
        b = Bout(w)
        w.api.record_bout_result(b.id, spectate_ud(b))
        w.api.retire_fighter(b.blue)
        assert w.api.get_fighter(b.blue)["is_active"] == 0
        try:
            w.api.delete_card(w.api.get_card_for_date(w.saturday)["card_id"])
        except ValueError as exc:
            say(f"delete card -> {exc}")
        else:
            raise AssertionError("a card with a completed bout was deleted")
    finally:
        w.close()


def test_database_constraints():
    """SQLite itself refuses landed > thrown, a second totals card for a judge, and a draw with a winner."""
    w = World()
    try:
        b = Bout(w)
        w.api.record_bout_result(b.id, BoutResult("TOTAL", b.red, "UD",
                                 scorecards=(ScoreCard(1, None, 40, 36), ScoreCard(2, None, 40, 36), ScoreCard(3, None, 39, 37)),
                                 punches=punches((b.red, b.blue), [None]), aftermath=aftermath((b.red, b.blue))))
        with sqlite3.connect(w.api._db_path) as conn:
            conn.execute("PRAGMA foreign_keys = ON")
            cols = ", ".join(f"{n}_{k}" for n in PUNCH_FIELDS for k in ("landed", "thrown"))
            values = ", ".join(["9, 5"] + ["1, 1"] * (len(PUNCH_FIELDS) - 1))
            for label, sql in (
                ("landed > thrown", f"INSERT INTO bout_punch_stats (bout_id, fighter_id, round, {cols}, knockdowns) VALUES ({b.id}, {b.red}, 1, {values}, 0)"),
                ("second totals card", f"INSERT INTO bout_scorecards (bout_id, judge, round, red_score, blue_score) VALUES ({b.id}, 1, NULL, 1, 1)"),
                ("draw with a winner", f"UPDATE bout_results SET method = 'DRAW' WHERE bout_id = {b.id}"),
            ):
                try:
                    conn.execute(sql)
                except sqlite3.IntegrityError as exc:
                    say(f"{label} -> IntegrityError: {exc}")
                else:
                    raise AssertionError(f"SQLite accepted: {label}")
    finally:
        w.close()


# --------------------------------------------------------------------------- #
# Upgrading an existing database
# --------------------------------------------------------------------------- #
RESULT_OBJECTS = ("bout_results", "bout_scorecards", "bout_punch_stats", "bout_aftermath",
                  "idx_scorecards_round", "idx_scorecards_total", "idx_punch_stats_round", "idx_punch_stats_total")


def _reopen_and_compare(w: World, label: str) -> None:
    PrizefighterAPI(w.api.data_dir)   # the constructor runs the migration
    with sqlite3.connect(w.api._db_path) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        upgraded = dict(conn.execute("SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL").fetchall())
    with tempfile.TemporaryDirectory() as tmp:
        database.initialize(Path(tmp) / "fresh.db")
        with sqlite3.connect(Path(tmp) / "fresh.db") as conn:
            fresh = dict(conn.execute("SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL").fetchall())
    same = all(upgraded.get(n) == fresh[n] for n in RESULT_OBJECTS)
    say(f"{label}: now version {version}; result tables identical to a fresh database: {same}")
    same = same and upgraded.get("bout_results") == fresh["bout_results"]
    assert version == database.SCHEMA_VERSION >= 18 and same


def test_recent_results_newest_first():
    """Four bouts on four Saturdays: the last three come back newest first as L, D, W, with opponent and method."""
    w = World()
    try:
        me = w.fighter("US")
        opponents = [w.fighter(c) for c in ("GB", "PH", "MX", "JP")]
        results = [("KO", "me", None), ("UD", "me", None), ("DRAW", None, "MD"), ("TKO", "them", None)]
        saturdays = w.api.get_upcoming_bout_days(4)
        for saturday, opponent, (method, who, draw_type) in zip(saturdays, opponents, results):
            monday = date.fromordinal(saturday.toordinal() - 5)
            w.api.set_in_game_date(monday)
            bout = w.api.schedule_bout(NewBout(w.welterweight, me, opponent, saturday, 4))
            w.api.save_card(saturday, [(bout, "MAIN")], 1)
            w.api.set_in_game_date(saturday)
            winner = {"me": me, "them": opponent, None: None}[who]
            w.api.record_bout_result(bout, BoutResult("SIMULATED", winner, method, draw_type=draw_type,
                                                      end_round=2 if method in ("KO", "TKO") else None))
        recent = w.api.get_recent_results(me, 3)
        for r in recent:
            say(f"{r['bout_date']}  {r['outcome']}  {r['method']}{' ' + r['draw_type'] if r['draw_type'] else ''}"
                f"  vs {r['opponent_name']} ({r['opponent_country']})")
        assert [r["outcome"] for r in recent] == ["L", "D", "W"]
        assert [r["opponent_id"] for r in recent] == opponents[:0:-1]
        assert recent[0]["method"] == "TKO" and recent[0]["end_round"] == 2 and recent[1]["draw_type"] == "MD"
        assert [r["outcome"] for r in w.api.get_recent_results(opponents[3])] == ["W"]
        assert len(w.api.get_recent_results(me, 10)) == 4 and w.api.get_recent_results(w.fighter("US")) == []
    finally:
        w.close()


def test_one_bout_at_a_time():
    """A fighter with a bout not yet completed (scheduled, on a card, awaiting its result) can't be booked again,
    on any date; once the result is in, he can. The corner list marks him as booked meanwhile."""
    w = World()
    try:
        a, b, c = w.fighter("US"), w.fighter("GB"), w.fighter("PH")
        week1, week2 = w.api.get_upcoming_bout_days(2)
        first = w.api.schedule_bout(NewBout(w.welterweight, a, b, week1, 4))
        try:
            w.api.schedule_bout(NewBout(w.welterweight, c, a, week2, 4))
        except ValueError as exc:
            say(f"second booking -> {exc}")
            assert "Blue corner" in str(exc) and "already booked" in str(exc)
        else:
            raise AssertionError("a fighter was booked twice")
        booked = {f["fighter_id"]: f["booked_bout_date"] for f in w.api.get_eligible_fighters(w.welterweight)}
        assert booked[a] == week1.isoformat() and booked[c] is None
        w.api.save_card(week1, [(first, "MAIN")], 1)
        w.api.set_in_game_date(week1)
        w.api.record_bout_result(first, BoutResult("SIMULATED", a, "KO", end_round=2))
        w.api.set_in_game_date(date.fromordinal(week2.toordinal() - 5))
        w.api.schedule_bout(NewBout(w.welterweight, c, a, week2, 4))           # free again
        recent = w.api.get_recent_results(a)
        assert (recent[0]["end_round"], recent[0]["scheduled_rounds"]) == (2, 4)  # shown as 'KO 2/4'
    finally:
        w.close()


def test_upgrade_from_version_16():
    w = World()
    try:
        b = Bout(w)
        with sqlite3.connect(w.api._db_path) as conn:
            for table in ("bout_aftermath", "bout_punch_stats", "bout_scorecards", "bout_results"):
                conn.execute(f"DROP TABLE {table}")
            conn.execute("PRAGMA user_version = 16")
        _reopen_and_compare(w, "from v16")
        w.api.record_bout_result(b.id, spectate_ud(b))
    finally:
        w.close()


def test_upgrade_from_version_17_works_out_earlier_draws():
    """Draws saved with version 17 (no draw type): the upgrade works out the kind from their cards;
    a simulated draw (no cards) stays unknown (NULL) instead of being guessed."""
    w = World()
    try:
        b1, b2 = Bout(w), None
        w.api.record_bout_result(b1.id, BoutResult("TOTAL", None, "DRAW", draw_type="SD",
                                 scorecards=(ScoreCard(1, None, 39, 37), ScoreCard(2, None, 37, 39), ScoreCard(3, None, 38, 38)),
                                 punches=punches((b1.red, b1.blue), [None]), aftermath=aftermath((b1.red, b1.blue))))
        # a second card a week later for a simulated draw
        w.api.set_in_game_date(date(2026, 12, 14))
        c, d = w.fighter("US"), w.fighter("GB")
        saturday2 = w.api.get_upcoming_bout_days(1)[0]
        b2 = w.api.schedule_bout(NewBout(w.welterweight, c, d, saturday2, 4))
        w.api.save_card(saturday2, [(b2, "MAIN")], 1)
        w.api.set_in_game_date(saturday2)
        w.api.record_bout_result(b2, BoutResult("SIMULATED", None, "DRAW", draw_type="MD"))
        # turn it back into a version-17 database
        with sqlite3.connect(w.api._db_path) as conn:
            conn.execute("ALTER TABLE bout_results DROP COLUMN clock_speed")     # added later (v21)
            conn.execute("ALTER TABLE bout_results DROP COLUMN draw_type")
            conn.execute("PRAGMA user_version = 17")
        _reopen_and_compare(w, "from v17")
        kinds = (w.api.get_bout_result(b1.id)["draw_type"], w.api.get_bout_result(b2)["draw_type"])
        say(f"draw types after the upgrade: cards SD -> {kinds[0]}, simulated -> {kinds[1]}")
        assert kinds == ("SD", None)
        clocks = (w.api.get_bout_result(b1.id)["clock_speed"], w.api.get_bout_result(b2)["clock_speed"])
        assert clocks == ("DOUBLE", None), clocks                       # v21: played -> DOUBLE, simulated -> none
    finally:
        w.close()


def test_clock_speed():
    """Saved with SPECTATE/TOTAL (DOUBLE unless NORMAL is chosen); anything else is refused; a SIMULATED bout
    saves none, whatever is passed; the database refuses an unknown value."""
    w = World()
    try:
        b = Bout(w)
        result = replace(spectate_ud(b), clock_speed="NORMAL")
        assert any("clock speed" in p for p in problems(w, b, replace(result, clock_speed="TRIPLE")))
        assert any("clock speed" in p for p in problems(w, b, replace(result, clock_speed=None)))
        w.api.record_bout_result(b.id, result)
        assert w.api.get_bout_result(b.id)["clock_speed"] == "NORMAL"
        assert spectate_ud(b).clock_speed == "DOUBLE"                    # the default
        with sqlite3.connect(w.api._db_path) as conn:
            try:
                conn.execute("UPDATE bout_results SET clock_speed = 'TRIPLE' WHERE bout_id = ?", (b.id,))
            except sqlite3.IntegrityError as exc:
                say(f"TRIPLE -> IntegrityError: {exc}")
            else:
                raise AssertionError("SQLite accepted clock_speed = 'TRIPLE'")
    finally:
        w.close()
    w = World()
    try:
        b = Bout(w)
        w.api.record_bout_result(b.id, BoutResult("SIMULATED", b.red, "UD", clock_speed="NORMAL"))
        assert w.api.get_bout_result(b.id)["clock_speed"] is None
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
    finally:
        w.close()


# --------------------------------------------------------------------------- #
# Runner
# --------------------------------------------------------------------------- #
def main() -> int:
    global VERBOSE
    parser = argparse.ArgumentParser(description="Tests for bout results")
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
