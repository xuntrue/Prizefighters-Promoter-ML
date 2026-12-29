"""Tests for the analysis scripts (analysis/).

Builds a small league through the API (two divisions, rankings for three months, P4P, two cards with title
bouts, pre-fight sheets, results in SPECTATE, TOTAL and SIMULATED, a draw, a title change and a defence), then
runs every analysis on it and checks the key numbers in the printed report. Also checks that the database is
opened read-only, that an old schema version is refused, and that an empty database prints without errors.
No PySide6 needed; never touches your data/ folder.

    python tests/test_analysis.py            (add --quiet to hide the report, or -k name)
"""

from __future__ import annotations
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import date
from pathlib import Path

import argparse
import io
import re
import sqlite3
import sys
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # so `api` and `analysis` can be imported

from analysis import fighters, lineage, prefight, rankings, results, stance             # noqa: E402
from analysis.common import completed_bouts, connect, fighter_names, punch_totals        # noqa: E402
from analysis.run_analysis import run_analysis                                          # noqa: E402
from api.PrizeFighterAPI import (                                                       # noqa: E402
    AFTERMATH_TENDENCIES, PUNCH_TYPES, Aftermath, Attributes, BoutResult, CareerStatistics, FighterRecord, NewBout,
    NewFighter, PrefightSheet, PunchStats, ScoreCard, SignatureTrait, Skills, Tendencies,
)
from tests.helpers import World                                                         # noqa: E402

VERBOSE = True
DEC_MON, DEC_FRI, DEC_SAT = date(2026, 12, 7), date(2026, 12, 11), date(2026, 12, 12)


def say(text: str) -> None:
    if VERBOSE:
        print(text)


# --------------------------------------------------------------------------- #
# A small league
# --------------------------------------------------------------------------- #
FIGHTERS = [
    # last name, country, weight, reach, stance, style, record (W, KO, L, D)
    ("Alvarez", "US", 147, 70, "Orthodox", "Boxer Puncher", (12, 8, 1, 0)),   # welterweight champion
    ("Brooks", "GB", 147, 72, "Southpaw", "Out Boxer", (10, 4, 2, 1)),
    ("Castillo", "US", 146, 68, "Orthodox", "Brawler", (9, 7, 3, 0)),
    ("Dimitrov", "GB", 147, 67, "Orthodox", "In Fighter", (8, 3, 4, 0)),
    ("Evans", "US", 145, 69, "Southpaw", "Brawler", (6, 5, 2, 0)),
    ("Fox", "GB", 147, 66, "Orthodox", "Out Boxer", (5, 1, 5, 1)),
    ("Garcia", "US", 147, 71, "Orthodox", "Boxer Puncher", (0, 0, 0, 0)),    # debut
    ("Hughes", "GB", 144, 65, "Orthodox", "In Fighter", (3, 2, 6, 0)),
    ("Ivanov", "US", 160, 74, "Orthodox", "Brawler", (15, 12, 2, 0)),        # middleweight champion
    ("Jones", "GB", 160, 73, "Southpaw", "Boxer Puncher", (11, 6, 1, 0)),
    ("Kowalski", "US", 159, 72, "Orthodox", "Out Boxer", (7, 2, 0, 0)),     # stays unbeaten
]


class League:
    def __init__(self, w: World) -> None:
        self.w, api = w, w.api
        self.middleweight = next(c["weight_class_id"] for c in api.get_weight_classes() if c["name"] == "Middleweight")
        self.id = {}
        for n, (last, country, weight, reach, fighter_stance, style, record) in enumerate(FIGHTERS):
            self.id[last] = api.sign_fighter(NewFighter(
                "T", last, "Town", country, date(1990 + n % 8, 1 + n, 5), weight, reach, fighter_stance, style,
                record=FighterRecord(*record)))
        self.welter_ids = [self.id[f[0]] for f in FIGHTERS if f[2] < 150]
        self.middle_ids = [self.id[f[0]] for f in FIGHTERS if f[2] >= 150]

        # December: rankings, champions, one card
        api.set_champion(w.welterweight, self.id["Alvarez"])
        api.set_champion(self.middleweight, self.id["Ivanov"])
        self.rank(["Alvarez", "Brooks", "Castillo", "Dimitrov", "Evans", "Fox", "Hughes"], ["Ivanov", "Jones", "Kowalski"])
        self.card(DEC_MON, DEC_FRI, DEC_SAT, [
            ("Alvarez", "Brooks", 12, True), ("Ivanov", "Jones", 12, True), ("Castillo", "Dimitrov", 6, False),
            ("Evans", "Fox", 4, False), ("Garcia", "Hughes", 4, False),
        ], {
            0: self.spectate_stoppage("blue", "KO", end_round=7),      # Brooks takes the welterweight title
            1: self.total_decision("red", clock_speed="NORMAL"),       # Ivanov defends on points (Normal clock)
            2: self.spectate_decision("red"),                          # Castillo by UD
            3: self.simulated("blue", "TKO", 3),                       # Fox, simulated
            4: self.spectate_draw(),                                    # debut draw
        })
        api.set_champion(w.welterweight, self.id["Brooks"])            # results don't crown the winner yet

        # January: rankings and a second card
        jan_mon, jan_fri, jan_sat = date(2027, 1, 4), date(2027, 1, 8), date(2027, 1, 9)
        api.set_in_game_date(jan_mon)
        self.rank(["Brooks", "Alvarez", "Castillo", "Fox", "Dimitrov", "Evans", "Garcia", "Hughes"], ["Ivanov", "Kowalski", "Jones"])
        self.card(jan_mon, jan_fri, jan_sat, [
            ("Brooks", "Castillo", 12, True), ("Alvarez", "Dimitrov", 8, False), ("Ivanov", "Kowalski", 12, True),
        ], {
            0: self.spectate_decision("red"),                          # Brooks defends
            1: self.spectate_stoppage("red", "TKO", end_round=5),       # Alvarez stops Dimitrov
            2: self.spectate_stoppage("blue", "KO", end_round=1),       # Kowalski KOs Ivanov in round 1
        })
        api.set_in_game_date(date(2027, 2, 1))                         # February: Kowalski shown as champion
        api.set_champion(self.middleweight, self.id["Kowalski"])
        self.rank(["Brooks", "Alvarez", "Castillo", "Fox", "Dimitrov"], ["Kowalski", "Ivanov", "Jones"])

    # ---- building blocks ----------------------------------------------------
    def rank(self, welter: list[str], middle: list[str]) -> None:
        api = self.w.api
        api.record_ranking(self.w.welterweight, [self.id[n] for n in welter])
        api.record_ranking(self.middleweight, [self.id[n] for n in middle])
        api.record_p4p([self.id[n] for n in (welter[:3] + middle[:2])])

    def card(self, monday: date, friday: date, saturday: date, bouts: list, outcomes: dict) -> None:
        api = self.w.api
        api.set_in_game_date(monday)
        self.bouts = []
        for red, blue, rounds, title in bouts:
            division = self.middleweight if self.id[red] in self.middle_ids else self.w.welterweight
            self.bouts.append((api.schedule_bout(NewBout(division, self.id[red], self.id[blue], saturday, rounds, title)),
                               self.id[red], self.id[blue], rounds))
        categories = ["MAIN", "COMAIN"] + ["UNDERCARD"] * (len(bouts) - 2)
        api.save_card(saturday, [(b[0], c) for b, c in zip(self.bouts, categories)], 1)
        api.set_in_game_date(friday)
        for n, (bout_id, red, blue, _) in enumerate(self.bouts):
            api.save_bout_prefight(bout_id, {red: self.sheet(red, n), blue: self.sheet(blue, n + 1)})
        api.set_in_game_date(saturday)
        for n, (bout_id, red, blue, rounds) in enumerate(self.bouts):
            api.record_bout_result(bout_id, outcomes[n](red, blue, rounds))

    def sheet(self, fighter_id: int, salt: int) -> PrefightSheet:
        api = self.w.api
        last = api.get_career_statistics(fighter_id)
        record = api.get_record_for_fighter(fighter_id)
        bouts = record["wins"] + record["losses"] + record["draws"]
        base = last or CareerStatistics()
        career = replace(base, punches_thrown=base.punches_thrown + 300 * bouts + 7,
                         punches_landed=base.punches_landed + 120 * bouts + salt, punches_taken=base.punches_taken + 90 * bouts,
                         total_fans=base.total_fans + 500 + 100 * bouts) if bouts else base
        strong = 2.0 + 0.5 * ((fighter_id * 3 + salt) % 12)
        attributes = Attributes(**{f: min(10.0, strong + 0.5 * (i % 3)) for i, f in enumerate(
            ("strength", "speed", "stamina", "endurance", "chin", "jab", "cross", "lead_hook", "rear_hook", "lead_uppercut", "rear_uppercut"))})
        level = min(10, bouts // 2)
        traits = (SignatureTrait("Heart", 2, 3),) if level >= 3 else ()
        if level >= 5:
            traits += (SignatureTrait("Iron Jaw", 1, 4),)
        traits += (None,) * (4 - len(traits))
        skills = Skills(level, 1000 if level == 10 else 10 * salt % (100 * (level + 1)), traits)
        tendencies = replace(Tendencies(), body_head=40 + (fighter_id * 7 + salt) % 30, speed_power=30 + fighter_id * 5 % 50,
                             counter_aggressive_first_half=20 + (fighter_id * 11) % 60)
        return PrefightSheet(career, tendencies, skills, attributes)

    # ---- results -----------------------------------------------------------
    @staticmethod
    def _counts(landed: int, thrown: int) -> dict:
        out = {name: (landed, thrown) for name in PUNCH_TYPES}
        return out | {"head": (4 * landed, 4 * thrown), "body": (2 * landed, 2 * thrown), "counter": (1, 3)}

    @staticmethod
    def _aftermath(red: int, blue: int, winner: int | None) -> tuple[Aftermath, ...]:
        zero = dict.fromkeys(AFTERMATH_TENDENCIES, 0)
        prize = {red: 300, blue: 300} if winner is None else {winner: 800, (blue if winner == red else red): 250}
        return tuple(Aftermath(f, prize[f], 5000 + prize[f] * 3, prize[f] // 2, zero | {"body_head": 1}) for f in (red, blue))

    def spectate_decision(self, winner_side: str):
        def build(red, blue, rounds):
            winner = red if winner_side == "red" else blue
            score = (10, 9) if winner == red else (9, 10)
            cards = tuple(ScoreCard(j, r, *score) for j in (1, 2, 3) for r in range(1, rounds + 1))
            punches = tuple(PunchStats(f, r, self._counts(6 if f == winner else 4, 14), 0) for f in (red, blue) for r in range(1, rounds + 1))
            return BoutResult("SPECTATE", winner, "UD", scorecards=cards, punches=punches, aftermath=self._aftermath(red, blue, winner))
        return build

    def spectate_draw(self):
        def build(red, blue, rounds):
            cards = tuple(ScoreCard(j, r, 10, 10) for j in (1, 2, 3) for r in range(1, rounds + 1))
            punches = tuple(PunchStats(f, r, self._counts(5, 12), 0) for f in (red, blue) for r in range(1, rounds + 1))
            return BoutResult("SPECTATE", None, "DRAW", draw_type="UD", scorecards=cards, punches=punches,
                              aftermath=self._aftermath(red, blue, None))
        return build

    def spectate_stoppage(self, winner_side: str, method: str, end_round: int):
        """The loser goes down once in round 1 (10-8) when it is scored, and again in the (unscored) final round."""
        def build(red, blue, rounds):
            winner = red if winner_side == "red" else blue
            loser = blue if winner == red else red
            cards = []
            for r in range(1, end_round):
                hi, lo = (10, 8) if r == 1 else (10, 9)
                cards += [ScoreCard(j, r, *((hi, lo) if winner == red else (lo, hi))) for j in (1, 2, 3)]
            downs = {(loser, end_round): 1} | ({(loser, 1): 1} if end_round > 1 else {})
            punches = tuple(PunchStats(f, r, self._counts(7 if f == winner else 3, 15), downs.get((f, r), 0))
                            for f in (red, blue) for r in range(1, end_round + 1))
            return BoutResult("SPECTATE", winner, method, end_round=end_round, stoppage_time_cs=6000 + 100 * end_round,
                              tko_reason="referee stoppage" if method == "TKO" else None,
                              scorecards=tuple(cards), punches=punches, aftermath=self._aftermath(red, blue, winner))
        return build

    def total_decision(self, winner_side: str, clock_speed: str = "DOUBLE"):
        def build(red, blue, rounds):
            winner = red if winner_side == "red" else blue
            top = 10 * rounds
            score = (top, top - rounds) if winner == red else (top - rounds, top)
            punches = tuple(PunchStats(f, None, self._counts(60 if f == winner else 40, 150), 0) for f in (red, blue))
            return BoutResult("TOTAL", winner, "UD", scorecards=tuple(ScoreCard(j, None, *score) for j in (1, 2, 3)),
                              punches=punches, aftermath=self._aftermath(red, blue, winner), clock_speed=clock_speed)
        return build

    def simulated(self, winner_side: str, method: str, end_round: int):
        def build(red, blue, rounds):
            winner = red if winner_side == "red" else blue
            return BoutResult("SIMULATED", winner, method, end_round=end_round,
                              tko_reason="doctor stoppage" if method == "TKO" else None)
        return build


def report(analysis, conn) -> str:
    out = io.StringIO()
    with redirect_stdout(out):
        analysis(conn)
    text = out.getvalue()
    say(text)
    return text


# --------------------------------------------------------------------------- #
def test_the_league_was_built():
    """The fixture itself: 8 results, the punch totals, TOTAL kept as totals."""
    w = World()
    League(w)
    conn = connect(w.api._db_path)
    bouts = completed_bouts(conn)
    assert len(bouts) == 8, len(bouts)
    assert sum(b["winner"] is None for b in bouts) == 1
    totals = punch_totals(conn)
    assert len(totals) == 14, len(totals)            # 7 bouts with punches (not the simulated one) x 2
    total_mode = next(b for b in bouts if b["mode"] == "TOTAL")
    assert totals[(total_mode["bout_id"], total_mode["winner"])]["head_landed"] == 240
    conn.close()
    w.close()


def test_fighters_report():
    w = World()
    League(w)
    with connect(w.api._db_path) as conn:
        text = report(fighters.run, conn)
    assert "Signed (all time)     11" in text
    assert "Debut (0-0-0, active) 0" in text          # Garcia has fought (a draw) since signing
    assert "Welterweight" in text and "Middleweight" in text
    assert "Southpaw" in text and "Boxer Puncher" in text
    assert "Win rate % (11 fighters with 1+ bouts)" in text and "KO rate % of wins (10 fighters with 1+ wins)" in text
    # undefeated: Kowalski 8(3)-0-0 after his KO of Ivanov, then Garcia 0(0)-0-1 (a draw is not a loss); most bouts first
    unbeaten = text[text.index("Undefeated active fighters"):text.index("Most wins")]
    assert "Undefeated active fighters (2)" in unbeaten, unbeaten
    rows = [line for line in unbeaten.splitlines() if line.startswith("  T ")]
    assert [r.split()[1] for r in rows] == ["Kowalski", "Garcia"], rows
    assert "8(3)-0-0" in rows[0] and "37.5%" in rows[0] and "0(0)-0-1" in rows[1]
    w.close()


def test_results_report():
    w = World()
    League(w)
    with connect(w.api._db_path) as conn:
        text = report(results.run, conn)
    assert "Results recorded   8" in text
    assert "Title bouts        4" in text
    for method in ("KO", "TKO", "UD", "DRAW"):
        assert f"\n  {method}" in text or f" {method} |" in text, method
    assert "Stoppage rate: 50.0%" in text              # KO, KO, TKO, TKO of 8
    assert "red won" in text and "blue won" in text
    assert "punches landed" in text and "knockdowns scored" in text
    assert "Rounds where the judges did not all agree" in text
    assert "avg fans gained" in text
    clock = text[text.index("By clock speed"):]
    normal = next(line for line in clock.splitlines() if line.strip().startswith("Normal (60 s)"))
    double = next(line for line in clock.splitlines() if line.strip().startswith("Double (30 s)"))
    assert normal.split()[3:6] == ["1", "75.00", "25.00"], normal      # bouts, thrown/round, landed/round (30 and 20)
    assert normal.split()[6] == "75.00", normal                          # per real minute = per round at 60 s
    assert double.split()[3] == "6", double                              # the other played bouts
    t_round, t_min = float(double.split()[4]), float(double.split()[6])
    assert abs(t_min - 2 * t_round) < 0.01, double                       # 30 s rounds: twice as many per minute
    w.close()


def test_rankings_report():
    w = World()
    League(w)
    with connect(w.api._db_path) as conn:
        text = report(rankings.run, conn)
    assert "6 division snapshots over 3 months" in text
    assert "better rank (both ranked)" in text
    assert "Biggest climbs" in text and "Biggest drops" in text
    assert "T Brooks" in text
    assert "3 months recorded" in text                   # P4P
    w.close()


def test_prefight_report():
    w = World()
    League(w)
    with connect(w.api._db_path) as conn:
        text = report(prefight.run, conn)
    assert "Bouts with pre-fight sheets  8 (16 sheets)" in text
    assert "...of which have a result    8 (7 decided)" in text
    assert "average of all 11" in text and "skill level" in text
    assert "Heart" in text and "Average tendencies by style" in text
    assert "career accuracy %" in text
    assert "points gained, first to latest" in text
    w.close()


def test_lineage_report():
    """Brooks takes Alvarez's belt by KO and defends it; Ivanov defends on points and then loses to Kowalski in R1."""
    w = World()
    League(w)
    with connect(w.api._db_path) as conn:
        text = report(lineage.run, conn)
    welter = text[text.index("Welterweight"):text.index("Middleweight")]
    assert "T Alvarez" in welter and "lost to T Brooks (KO R7)" in welter
    assert "beat T Alvarez (KO R7)" in welter
    brooks = next(line for line in welter.splitlines() if line.strip().startswith("2 ") and "T Brooks" in line)
    assert " 1 " in brooks, brooks                         # one defence (Castillo)
    middle = text[text.index("Middleweight"):]
    assert "lost to T Kowalski (KO R1)" in middle
    ivanov = next(line for line in middle.splitlines() if line.strip().startswith("1 ") and "T Ivanov" in line)
    assert " 1 " in ivanov, ivanov                         # one defence (Jones)
    assert "replaced by" not in text                       # snapshots agree with the bouts
    assert "No champion and no title bouts yet" in text    # the other divisions
    w.close()


def test_stance_statistics():
    """The exact binomial test matches scipy's binomtest (values copied from it): 12 of 20 -> one-sided 0.2517,
    two-sided 0.5034, Wilson 38.7%-78.1%; 15 of 20 -> 0.0207 (significant); 0 and n wins; sample sizes."""
    test = stance.binomial_test(12, 20)
    assert abs(test["greater"] - 0.2517223358154297) < 1e-12 and abs(test["two_sided"] - 0.5034446716308594) < 1e-12
    low, high = stance.wilson_interval(12, 20)
    assert abs(low - 0.38658150076225317) < 1e-9 and abs(high - 0.7811934676271829) < 1e-9
    assert abs(stance.binomial_test(15, 20)["greater"] - 0.020694732666015625) < 1e-12
    assert stance.binomial_test(0, 5)["greater"] == 1.0 and stance.binomial_test(5, 5)["greater"] == 0.5 ** 5
    assert stance.binomial_test(5, 5)["two_sided"] == 2 * 0.5 ** 5
    assert (stance.bouts_needed(0.55), stance.bouts_needed(0.60)) == (617, 153)
    assert "reject H0" in stance.verdict(0.02, 15, 20) and "can't reject H0" in stance.verdict(0.25, 12, 20)
    assert "no evidence" in stance.verdict(0.69, 2, 4)


def test_stance_report():
    """League: 4 orthodox-vs-southpaw bouts, southpaw won 2; the stance table moved here from the results report."""
    w = World()
    League(w)
    with connect(w.api._db_path) as conn:
        text = report(stance.run, conn)
        assert "Win rate by stance" not in report(results.run, conn)
    say(text[:600])
    assert "Southpaw won 2 of 4 (50.0%)" in text
    assert re.search(r"p-value, one-sided \(p > 0\.5\) +0\.6875", text), text
    assert "no evidence of a southpaw advantage" in text and "Ability check" in text
    bouts = completed_bouts(connect(w.api._db_path))
    mixed = stance.mixed_bouts(bouts)
    assert len(mixed) == 4 and all({b["red_stance"], b["blue_stance"]} == {"Orthodox", "Southpaw"} for b in mixed)
    w.close()


def test_lineage_lists_every_title_bout():
    """League: each division's table lists all its title bouts, champion going in and outcome. A vacant belt: a
    drawn title bout leaves it vacant, the next one is won ('won the vacant title'), then defended ('retained')."""
    w = World()
    League(w)
    with connect(w.api._db_path) as conn:
        text = report(lineage.run, conn)
    welter = text[text.index("Welterweight"):text.index("Middleweight")]
    assert "All title bouts (2)" in welter
    assert re.search(r"2026-12-12 +T Alvarez +T Brooks def\. T Alvarez +KO R7 +new champion", welter), welter
    assert re.search(r"2027-01-09 +T Brooks +T Brooks def\. T Castillo +UD +retained", welter), welter
    w.close()

    from tests.test_belt_history import title_bout
    w = World()
    a, b, c = w.fighter("US"), w.fighter("GB"), w.fighter("MX")
    title_bout(w, w.welterweight, a, b, 0, None)         # draw: still vacant
    title_bout(w, w.welterweight, a, b, 1, b)            # B wins the vacant title
    title_bout(w, w.welterweight, b, c, 2, b)            # and defends it
    with connect(w.api._db_path) as conn:
        names = fighter_names(conn)
        text = report(lineage.run, conn)
    welter = text[text.index("Welterweight"):]
    say(welter[:900])
    bout_rows = [line for line in welter.splitlines() if re.match(r"\s+\d{4}-\d\d-\d\d +(vacant|\S)", line)
                 and (" drew with " in line or " def. " in line)]
    assert len(bout_rows) == 3, bout_rows
    assert "vacant" in bout_rows[0] and f"{names[a]} drew with {names[b]}" in bout_rows[0] and "still vacant" in bout_rows[0]
    assert "vacant" in bout_rows[1] and f"{names[b]} def. {names[a]}" in bout_rows[1] and "won the vacant title" in bout_rows[1]
    assert f"{names[b]} def. {names[c]}" in bout_rows[2] and bout_rows[2].rstrip().endswith("retained"), bout_rows[2]
    w.close()
    champion = lineage.Reign(fighter_id=9, start="2026-12-12", how="")        # a bout the champion (9) wasn't in
    assert lineage._outcome({"red": 1, "blue": 2, "winner": 1}, champion, {}) == "won the title, without the champion"
    assert lineage._outcome({"red": 1, "blue": 2, "winner": None}, champion, {}) == "draw, without the champion"
    assert lineage._outcome({"red": 9, "blue": 2, "winner": None}, champion, {}) == "retained (draw)"


def test_lineage_uses_the_belt_history():
    """Kowalski (champion since his KO on Sat 9 Jan) retires on Mon 1 Feb: his reign ends 'vacated on retiring'
    after 23 days; Brooks's current reign counts up to the in-game date."""
    w = World()
    league = League(w)
    w.api.retire_fighter(league.id["Kowalski"])
    with connect(w.api._db_path) as conn:
        text = report(lineage.run, conn)
    middle = text[text.index("Middleweight"):]
    kowalski = next(line for line in middle.splitlines() if "T Kowalski" in line and "vacated on retiring" in line)
    assert "2027-01-09" in kowalski and "2027-02-01" in kowalski and " 23 " in kowalski, kowalski
    welter = text[text.index("Welterweight"):text.index("Middleweight")]
    brooks = next(line for line in welter.splitlines() if line.strip().startswith("2 ") and "T Brooks" in line)
    assert " 51 " in brooks and "current" in brooks, brooks          # 12 Dec 2026 -> 1 Feb 2027
    w.close()


def test_master_script_runs_everything():
    w = World()
    League(w)
    out = io.StringIO()
    with redirect_stdout(out):
        code = run_analysis(w.api._db_path)
    say(out.getvalue()[-200:])
    assert code == 0, out.getvalue()
    assert "Done." in out.getvalue()
    for name in ("FIGHTERS SIGNED", "BOUT RESULTS", "STANCE", "RANKINGS AND FIGHTERS", "PRE-FIGHT DATA", "CHAMPIONSHIP LINEAGE"):
        assert name.lower() in out.getvalue().lower(), name
    w.close()


def test_empty_database_prints_without_errors():
    w = World()   # no fighters at all
    out = io.StringIO()
    with redirect_stdout(out):
        code = run_analysis(w.api._db_path)
    assert code == 0, out.getvalue()
    for text in ("No fighters signed yet.", "No results recorded yet.", "No rankings recorded yet.",
                 "No pre-fight data saved for any bout yet."):
        assert text in out.getvalue(), text
    w.close()


def test_read_only_and_version_check():
    w = World()
    League(w)
    conn = connect(w.api._db_path)
    try:
        conn.execute("DELETE FROM fighters")
        raise AssertionError("a write went through")
    except sqlite3.OperationalError as exc:
        say(f"  write refused: {exc}")
    conn.close()
    with sqlite3.connect(w.api._db_path) as raw:
        raw.execute("PRAGMA user_version = 11")
    out = io.StringIO()
    with redirect_stdout(out):
        code = run_analysis(w.api._db_path)
    say(f"  {out.getvalue().strip()}")
    assert code == 1 and "schema version 11" in out.getvalue()
    assert run_analysis(Path(w.api._db_path).parent / "missing.db") == 1
    w.close()


# --------------------------------------------------------------------------- #
def main() -> int:
    global VERBOSE
    parser = argparse.ArgumentParser()
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("-k", default="")
    args = parser.parse_args()
    VERBOSE = not args.quiet
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_") and args.k in n]
    failed = 0
    for name, test in tests:
        try:
            test()
            print(f"PASS {name}")
        except Exception:
            failed += 1
            print(f"FAIL {name}")
            traceback.print_exc()
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
