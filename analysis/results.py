"""How bouts end: methods, rounds, corners, matchups, physical edges, punch output, knockdowns, judges, aftermath."""

from __future__ import annotations
from collections import Counter, defaultdict
from datetime import date

import sqlite3
import statistics

from analysis import formatter
from analysis.common import (
    DESCRIBE_HEADERS, EDGE_HEADERS, age_years, completed_bouts, counted, describe_row, edge_row, pct,
    prefight_sides, punch_totals, side, winner_loser_pairs,
)
from api.PrizeFighterAPI import (
    CLOCK_SPEEDS, PUNCH_LABELS, PUNCH_TYPES, ROUND_SECONDS, STANCES, STYLES, format_stoppage_time,
)

METHOD_ORDER = ["KO", "TKO", "UD", "SD", "MD", "DRAW"]


def run(conn: sqlite3.Connection) -> None:
    formatter.title("Bout results")
    bouts = completed_bouts(conn)
    if not bouts:
        formatter.note("No results recorded yet.")
        return
    decided = [b for b in bouts if b["winner"] is not None]

    formatter.subtitle("Overview")
    formatter.note(f"Results recorded   {len(bouts)} ({bouts[0]['bout_date']} to {bouts[-1]['bout_date']})")
    formatter.note(f"Title bouts        {sum(b['title'] for b in bouts)}")
    formatter.note(f"Draws              {len(bouts) - len(decided)}")
    formatter.line()
    formatter.table(["recording mode", "bouts", "share"],
          [[m, n, pct(n, len(bouts))] for m, n in counted([b["mode"] for b in bouts], ["SPECTATE", "TOTAL", "SIMULATED"]).items()])
    formatter.line()
    formatter.table(["scheduled rounds", "bouts"], [[r, n] for r, n in sorted(Counter(b["rounds"] for b in bouts).items())])

    _methods(bouts)
    _stoppages(bouts)
    _corners_and_matchups(bouts, decided)
    _physical_edges(conn, decided)
    _punches(conn, bouts, decided)
    _judges(conn, bouts)
    _aftermath(conn, bouts)


# --------------------------------------------------------------------------- #
def _methods(bouts: list[dict]) -> None:
    formatter.subtitle("How bouts end")
    formatter.histogram(counted([b["method"] for b in bouts], METHOD_ORDER), percent=True)
    stoppages = sum(b["method"] in ("KO", "TKO") for b in bouts)
    formatter.note(f"Stoppage rate: {pct(stoppages, len(bouts))}; went the distance: {pct(len(bouts) - stoppages, len(bouts))}")

    formatter.subtitle("Method by scheduled rounds (row %)")
    grid = defaultdict(Counter)
    for b in bouts:
        grid[b["rounds"]][b["method"]] += 1
    formatter.table(["rounds", "bouts"] + METHOD_ORDER,
          [[r, sum(grid[r].values())] + [pct(grid[r][m], sum(grid[r].values())) for m in METHOD_ORDER] for r in sorted(grid)])

    formatter.subtitle("Method in title bouts vs the rest (row %)")
    rows = []
    for label, group in (("title", [b for b in bouts if b["title"]]), ("non-title", [b for b in bouts if not b["title"]])):
        if group:
            counts = Counter(b["method"] for b in group)
            rows.append([label, len(group)] + [pct(counts[m], len(group)) for m in METHOD_ORDER])
    formatter.table(["bouts", "n"] + METHOD_ORDER, rows)

    draws = [b for b in bouts if b["method"] == "DRAW"]
    if draws:
        formatter.subtitle("Draw types")
        formatter.histogram(counted([b["draw_type"] or "unknown" for b in draws], ["UD", "SD", "MD"]), percent=True)


def _stoppages(bouts: list[dict]) -> None:
    stopped = [b for b in bouts if b["method"] in ("KO", "TKO")]
    if not stopped:
        return
    formatter.subtitle("Stoppages: the round they came in")
    formatter.histogram([(f"R{r}", n) for r, n in sorted(Counter(b["end_round"] for b in stopped).items())], percent=True)
    share = [100 * b["end_round"] / b["rounds"] for b in stopped]
    formatter.line()
    formatter.table(DESCRIBE_HEADERS, [describe_row("stoppage round", [b["end_round"] for b in stopped]),
                             describe_row("% of the distance", share)])
    times = [b["stoppage_time_cs"] for b in stopped if b["stoppage_time_cs"] is not None]
    if times:
        formatter.note(f"Average time into the round: {format_stoppage_time(round(statistics.fmean(times)))} "
             f"(median {format_stoppage_time(round(statistics.median(times)))})")
    tkos = [b for b in stopped if b["method"] == "TKO"]
    if tkos:
        formatter.subtitle("TKO reasons")
        formatter.histogram(counted([b["tko_reason"] or "unknown" for b in tkos]), percent=True)


def _corners_and_matchups(bouts: list[dict], decided: list[dict]) -> None:
    formatter.subtitle("Red corner vs blue corner")
    red = sum(b["winner"] == b["red"] for b in bouts)
    blue = sum(b["winner"] == b["blue"] for b in bouts)
    formatter.table(["", "bouts", "share"], [["red won", red, pct(red, len(bouts))], ["blue won", blue, pct(blue, len(bouts))],
                                   ["draw", len(bouts) - red - blue, pct(len(bouts) - red - blue, len(bouts))]])

    formatter.subtitle("Win rate by style (every appearance)")
    _win_rate_by(bouts, "style", list(STYLES))
    formatter.subtitle("Style vs style (wins of the row style against the column style)")
    wins = Counter()
    for b in decided:
        wins[(b[f"{side(b, b['winner'])}_style"], b[f"{side(b, b['loser'])}_style"])] += 1
    formatter.table(["winner \\ loser"] + list(STYLES), [[s] + [wins[(s, o)] for o in STYLES] for s in STYLES])

    formatter.subtitle("Win rate by stance (every appearance)")
    _win_rate_by(bouts, "stance", list(STANCES))
    mixed = [b for b in decided if b["red_stance"] != b["blue_stance"]]
    if mixed:
        southpaw = sum(b[f"{side(b, b['winner'])}_stance"] == "Southpaw" for b in mixed)
        formatter.note(f"Orthodox vs southpaw (decided): southpaw won {southpaw} of {len(mixed)} ({pct(southpaw, len(mixed))})")


def _win_rate_by(bouts: list[dict], key: str, order: list[str]) -> None:
    tally = defaultdict(Counter)
    for b in bouts:
        for corner in ("red", "blue"):
            fid = b[corner]
            outcome = "D" if b["winner"] is None else ("W" if b["winner"] == fid else "L")
            tally[b[f"{corner}_{key}"]][outcome] += 1
    formatter.table([key, "bouts", "W", "L", "D", "win %"],
          [[k, sum(tally[k].values()), tally[k]["W"], tally[k]["L"], tally[k]["D"], pct(tally[k]["W"], sum(tally[k].values()))]
           for k in order if tally[k]])


def _physical_edges(conn: sqlite3.Connection, decided: list[dict]) -> None:
    formatter.subtitle("Does an edge win? (decided bouts; 'higher won %' leaves ties out)")
    sheets = prefight_sides(conn)

    def reach(b, fid):
        return b[f"{side(b, fid)}_reach"]

    def age(b, fid):
        sheet = sheets.get((b["bout_id"], fid))
        if sheet:
            return sheet["age_months"] / 12
        return age_years(b[f"{side(b, fid)}_birthdate"], date.fromisoformat(b["bout_date"]))

    def experience(b, fid):
        sheet = sheets.get((b["bout_id"], fid))
        return None if sheet is None else sheet["wins"] + sheet["losses"] + sheet["draws"]

    def win_pct(b, fid):
        sheet = sheets.get((b["bout_id"], fid))
        if sheet is None:
            return None
        total = sheet["wins"] + sheet["losses"] + sheet["draws"]
        return 100 * sheet["wins"] / total if total else None

    formatter.table(EDGE_HEADERS, [
        edge_row("reach (in)", winner_loser_pairs(decided, reach)),
        edge_row("age (years)", winner_loser_pairs(decided, age)),
        edge_row("pro bouts before", winner_loser_pairs(decided, experience)),
        edge_row("win % before", winner_loser_pairs(decided, win_pct)),
    ])
    formatter.note("Age is read from the pre-fight profile where there is one, otherwise from the birthdate.")
    formatter.note("Bouts before and win % need a pre-fight profile; win % also needs 1+ bouts on both sides.")


def _punches(conn: sqlite3.Connection, bouts: list[dict], decided: list[dict]) -> None:
    totals = punch_totals(conn)
    tracked = [b for b in bouts if (b["bout_id"], b["red"]) in totals and (b["bout_id"], b["blue"]) in totals]
    if not tracked:
        return
    by_clock = Counter(b["clock_speed"] for b in tracked)
    formatter.subtitle(f"Punch statistics ({len(tracked)} bouts with punch data; SPECTATE and TOTAL; "
                       + ", ".join(f"{by_clock[s]} at {s.capitalize()} clock" for s in CLOCK_SPEEDS if by_clock[s]) + ")")
    rows = []
    for field in list(PUNCH_TYPES) + ["head", "body", "counter"]:
        landed = sum(totals[(b["bout_id"], b[c])][f"{field}_landed"] for b in tracked for c in ("red", "blue"))
        thrown = sum(totals[(b["bout_id"], b[c])][f"{field}_thrown"] for b in tracked for c in ("red", "blue"))
        rows.append([PUNCH_LABELS.get(field, field), landed, thrown, pct(landed, thrown)])
    formatter.table(["punch", "landed", "thrown", "accuracy"], rows)

    formatter.note("Counts above are pooled over both clock speeds; rates below are split by clock speed.")
    _clock_speeds(bouts, tracked, totals)

    def landed(b, fid):
        t = totals.get((b["bout_id"], fid))
        return None if t is None else t["head_landed"] + t["body_landed"]

    def accuracy(b, fid):
        t = totals.get((b["bout_id"], fid))
        thrown = None if t is None else t["head_thrown"] + t["body_thrown"]
        return 100 * (t["head_landed"] + t["body_landed"]) / thrown if thrown else None

    def thrown(b, fid):
        t = totals.get((b["bout_id"], fid))
        return None if t is None else t["head_thrown"] + t["body_thrown"]

    def body_share(b, fid):
        t = totals.get((b["bout_id"], fid))
        total = None if t is None else t["head_landed"] + t["body_landed"]
        return 100 * t["body_landed"] / total if total else None

    def knocked_down(b, fid):   # times the OPPONENT went down = knockdowns this fighter scored
        opponent = b["blue"] if fid == b["red"] else b["red"]
        t = totals.get((b["bout_id"], opponent))
        return None if t is None else t["knockdowns"]

    formatter.subtitle("Punch edges (decided bouts with punch data)")
    formatter.table(EDGE_HEADERS, [
        edge_row("punches landed", winner_loser_pairs(decided, landed)),
        edge_row("punches thrown", winner_loser_pairs(decided, thrown)),
        edge_row("accuracy %", winner_loser_pairs(decided, accuracy)),
        edge_row("body share of landed %", winner_loser_pairs(decided, body_share)),
        edge_row("knockdowns scored", winner_loser_pairs(decided, knocked_down)),
    ])

    downs = [totals[(b["bout_id"], b[c])]["knockdowns"] for b in tracked for c in ("red", "blue")]
    with_kd = sum(1 for b in tracked if totals[(b["bout_id"], b["red"])]["knockdowns"] + totals[(b["bout_id"], b["blue"])]["knockdowns"])
    formatter.note(f"Knockdowns: {sum(downs)} in {len(tracked)} bouts; {with_kd} bouts ({pct(with_kd, len(tracked))}) had at least one.")


def _clock_speeds(bouts: list[dict], tracked: list[dict], totals: dict) -> None:
    """Output per round and per REAL minute, split by the game clock (a NORMAL round lasts 60 real seconds,
    DOUBLE 30), and how often played bouts end by KO/TKO at each speed. Rounds fought = the end round (a
    stopped last round counts whole)."""
    formatter.subtitle("By clock speed (played bouts: SPECTATE and TOTAL)")
    rows, distributions = [], []
    for speed in CLOCK_SPEEDS:
        played = [b for b in bouts if b["clock_speed"] == speed]
        if not played:
            continue
        with_punches = [b for b in tracked if b["clock_speed"] == speed]
        minutes = ROUND_SECONDS[speed] / 60
        thrown, landed = [], []                  # per fighter per bout: punches per round
        all_thrown = all_landed = 0              # pooled, for the accuracy
        for b in with_punches:
            for corner in ("red", "blue"):
                t = totals[(b["bout_id"], b[corner])]
                bout_thrown, bout_landed = t["head_thrown"] + t["body_thrown"], t["head_landed"] + t["body_landed"]
                thrown.append(bout_thrown / b["end_round"])
                landed.append(bout_landed / b["end_round"])
                all_thrown += bout_thrown
                all_landed += bout_landed
        stopped = sum(b["method"] in ("KO", "TKO") for b in played)
        rows.append([f"{speed.capitalize()} ({ROUND_SECONDS[speed]} s)", len(played),
                     _mean(thrown), _mean(landed),
                     _mean(thrown) / minutes if thrown else None, _mean(landed) / minutes if landed else None,
                     pct(all_landed, all_thrown), f"{stopped} ({pct(stopped, len(played))})"])
        distributions.append(describe_row(f"thrown per round, {speed.capitalize()}", thrown))
    formatter.table(["clock (round length)", "bouts", "thrown/round", "landed/round", "thrown/min", "landed/min",
                     "accuracy", "KO/TKO"], rows)
    formatter.note("Per fighter; thrown/min and landed/min use real time (rounds x round length), comparable across speeds.")
    if distributions:
        formatter.line()
        formatter.table(DESCRIBE_HEADERS, distributions)


def _judges(conn: sqlite3.Connection, bouts: list[dict]) -> None:
    by_id = {b["bout_id"]: b for b in bouts}
    rounds = defaultdict(dict)   # (bout, round) -> {judge: (red, blue)}
    for r in conn.execute("SELECT bout_id, judge, round, red_score, blue_score FROM bout_scorecards WHERE round IS NOT NULL"):
        if r["bout_id"] in by_id:
            rounds[(r["bout_id"], r["round"])][r["judge"]] = (r["red_score"], r["blue_score"])
    if not rounds:
        return
    formatter.subtitle(f"Judges ({len(rounds)} rounds scored round by round, SPECTATE)")
    scores = Counter()
    split = 0
    for cards in rounds.values():
        for red, blue in cards.values():
            scores[f"{max(red, blue)}-{min(red, blue)}" if red != blue else f"{red}-{blue} (even)"] += 1
        verdicts = {(red > blue) - (red < blue) for red, blue in cards.values()}
        split += len(verdicts) > 1
    formatter.histogram(sorted(scores.items(), key=lambda kv: -kv[1]), percent=True)
    formatter.note(f"Rounds where the judges did not all agree on who won it: {split} of {len(rounds)} ({pct(split, len(rounds))})")

    decisions = [b for b in bouts if b["method"] in ("UD", "SD", "MD") and b["mode"] == "SPECTATE"]
    if decisions:
        lone = Counter()
        for b in decisions:
            for judge in (1, 2, 3):
                red = sum(rounds[(b["bout_id"], r)].get(judge, (0, 0))[0] for r in range(1, b["end_round"] + 1))
                blue = sum(rounds[(b["bout_id"], r)].get(judge, (0, 0))[1] for r in range(1, b["end_round"] + 1))
                pick = None if red == blue else (b["red"] if red > blue else b["blue"])
                lone[judge] += pick != b["winner"]
        formatter.note("Cards that did not pick the winner, per judge: "
             + ", ".join(f"judge {j}: {lone[j]} of {len(decisions)}" for j in (1, 2, 3)))


def _aftermath(conn: sqlite3.Connection, bouts: list[dict]) -> None:
    rows = {(r["bout_id"], r["fighter_id"]): dict(r) for r in conn.execute("SELECT * FROM bout_aftermath")}
    if not rows:
        return
    fans_before = {(r["bout_id"], r["fighter_id"]): r["total_fans"] for r in conn.execute(
        "SELECT bp.bout_id, bp.fighter_id, c.total_fans FROM bout_prefight bp "
        "JOIN career_statistics c ON c.career_stat_id = bp.career_stat_id")}
    formatter.subtitle("Aftermath: prize money, XP and fans")
    groups = defaultdict(lambda: defaultdict(list))
    for b in bouts:
        for corner in ("red", "blue"):
            fid = b[corner]
            row = rows.get((b["bout_id"], fid))
            if row is None:
                continue
            outcome = "draw" if b["winner"] is None else ("winner" if b["winner"] == fid else "loser")
            groups[outcome]["prize"].append(row["prize_money"])
            groups[outcome]["xp"].append(row["xp"])
            before = fans_before.get((b["bout_id"], fid))
            if before is not None:
                groups[outcome]["fans"].append(row["fans"] - before)
    formatter.table(["", "n", "avg prize", "avg XP", "avg fans gained", "fan changes known"],
          [[o, len(groups[o]["prize"]), _mean(groups[o]["prize"]), _mean(groups[o]["xp"]), _mean(groups[o]["fans"]),
            len(groups[o]["fans"])] for o in ("winner", "loser", "draw") if groups[o]["prize"]])
    formatter.note("Fans gained = the aftermath total minus the total in the pre-fight career statistics.")


def _mean(values: list[float]) -> float | None:
    return statistics.fmean(values) if values else None
