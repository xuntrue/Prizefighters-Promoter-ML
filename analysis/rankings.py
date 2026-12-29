"""Rankings and fighters: what a ranked record looks like, how rank predicts results, who moves, and P4P."""

from __future__ import annotations
from collections import Counter, defaultdict

import sqlite3

from analysis import formatter
from analysis.common import (
    EDGE_HEADERS, completed_bouts, edge_row, fighter_names, month_label, pct, prefight_sides, weight_classes,
)

RANK_BANDS = (("#1-3", 1, 3), ("#4-6", 4, 6), ("#7-10", 7, 10))
TOP_MOVERS = 10
TOP_LONGEST = 20


def run(conn: sqlite3.Connection) -> None:
    formatter.title("Rankings and fighters")
    names = fighter_names(conn)
    snapshots = conn.execute("SELECT * FROM rankings ORDER BY game_year, game_month, weight_class_id").fetchall()
    if not snapshots:
        formatter.note("No rankings recorded yet.")
        return
    entries = defaultdict(list)   # ranking_id -> entries best first
    for e in conn.execute("SELECT * FROM ranking_entries ORDER BY ranking_id, rank"):
        entries[e["ranking_id"]].append(dict(e))

    _coverage(conn, snapshots)
    _ranked_records(snapshots, entries)
    _rank_and_results(conn)
    _movement(snapshots, entries, names)
    _p4p(conn, names)


def _coverage(conn: sqlite3.Connection, snapshots: list[sqlite3.Row]) -> None:
    formatter.subtitle("Snapshots recorded")
    months = sorted({(s["game_year"], s["game_month"]) for s in snapshots})
    formatter.note(f"{len(snapshots)} division snapshots over {len(months)} month{'' if len(months) == 1 else 's'} "
         f"({month_label(*months[0])} to {month_label(*months[-1])})")
    per_division = Counter(s["weight_class_name"] for s in snapshots)
    order = [w["name"] for w in weight_classes(conn)]
    formatter.table(["division", "months", "with a champion"],
          [[d, per_division[d], sum(1 for s in snapshots if s["weight_class_name"] == d and s["champion_fighter_id"])]
           for d in order + sorted(set(per_division) - set(order)) if per_division[d]])


def _ranked_records(snapshots: list[sqlite3.Row], entries: dict) -> None:
    formatter.subtitle("Records by rank (every snapshot; record at the time)")
    bands = defaultdict(lambda: defaultdict(list))
    for s in snapshots:
        for e in entries[s["ranking_id"]]:
            band = next(label for label, lo, hi in RANK_BANDS if lo <= e["rank"] <= hi)
            total = e["wins"] + e["losses"] + e["draws"]
            bands[band]["bouts"].append(total)
            bands[band]["wins"].append(e["wins"])
            if total:
                bands[band]["win%"].append(100 * e["wins"] / total)
            if e["wins"]:
                bands[band]["ko%"].append(100 * e["ko_wins"] / e["wins"])
    rows = []
    for label, _, _ in RANK_BANDS:
        b = bands[label]
        if b["bouts"]:
            rows.append([label, len(b["bouts"]), _avg(b["bouts"]), _avg(b["wins"]), _avg(b["win%"]), _avg(b["ko%"])])
    formatter.table(["rank", "entries", "avg bouts", "avg wins", "avg win %", "avg KO % of wins"], rows)

    champions = [s for s in snapshots if s["champion_fighter_id"]]
    if champions:
        ranked_champion = sum(1 for s in champions if any(e["fighter_id"] == s["champion_fighter_id"] for e in entries[s["ranking_id"]]))
        formatter.note(f"Champion also listed in the top 10 of their division: {ranked_champion} of {len(champions)} snapshots")


def _rank_and_results(conn: sqlite3.Connection) -> None:
    bouts = [b for b in completed_bouts(conn) if b["winner"] is not None]
    sheets = prefight_sides(conn)
    profiled = [b for b in bouts if (b["bout_id"], b["red"]) in sheets and (b["bout_id"], b["blue"]) in sheets]
    formatter.subtitle(f"Rank before the bout vs the result ({len(profiled)} decided bouts with pre-fight profiles)")
    if not profiled:
        formatter.note("Needs results for bouts with pre-fight data.")
        return

    def rank(b, fid):
        return sheets[(b["bout_id"], fid)]["rank"]

    both = [b for b in profiled if rank(b, b["red"]) and rank(b, b["blue"])]
    # a better rank is a smaller number: compare negated ranks so 'higher' means better
    pairs = [(-rank(b, b["winner"]), -rank(b, b["loser"])) for b in both]
    formatter.table(EDGE_HEADERS, [edge_row("better rank (both ranked)", pairs)])
    formatter.note("'higher' = the better (smaller) rank; the gap is in rank places.")

    one = [b for b in profiled if bool(rank(b, b["red"])) != bool(rank(b, b["blue"]))]
    if one:
        won = sum(1 for b in one if rank(b, b["winner"]))
        formatter.note(f"Ranked vs unranked: the ranked fighter won {won} of {len(one)} ({pct(won, len(one))})")
    champs = [b for b in profiled if sheets[(b["bout_id"], b["red"])]["is_champion"] or sheets[(b["bout_id"], b["blue"])]["is_champion"]]
    if champs:
        won = sum(1 for b in champs if sheets[(b["bout_id"], b["winner"])]["is_champion"])
        formatter.note(f"Bouts with a champion in them: the champion won {won} of {len(champs)} ({pct(won, len(champs))})")

    tally = defaultdict(Counter)
    for b in profiled:
        for fid in (b["red"], b["blue"]):
            r = rank(b, fid)
            band = "unranked" if r is None else next(label for label, lo, hi in RANK_BANDS if lo <= r <= hi)
            tally[band]["W" if fid == b["winner"] else "L"] += 1
    formatter.line()
    formatter.table(["rank before", "appearances", "W", "L", "win %"],
          [[band, sum(tally[band].values()), tally[band]["W"], tally[band]["L"], pct(tally[band]["W"], sum(tally[band].values()))]
           for band in [label for label, _, _ in RANK_BANDS] + ["unranked"] if tally[band]])
    formatter.note("Draws are left out of this section.")


def _movement(snapshots: list[sqlite3.Row], entries: dict, names: dict[int, str]) -> None:
    by_division = defaultdict(list)
    for s in snapshots:
        by_division[s["weight_class_id"]].append(s)
    moves = []           # (change, fighter, division, from month, to month, old, new)
    new_entries = 0
    changes = []
    months_ranked = Counter()
    months_top = Counter()
    for division_snaps in by_division.values():
        for s in division_snaps:
            for e in entries[s["ranking_id"]]:
                months_ranked[e["fighter_id"]] += 1
                months_top[e["fighter_id"]] += e["rank"] == 1
        for before, after in zip(division_snaps, division_snaps[1:]):
            old = {e["fighter_id"]: e["rank"] for e in entries[before["ranking_id"]]}
            for e in entries[after["ranking_id"]]:
                if e["fighter_id"] in old:
                    change = old[e["fighter_id"]] - e["rank"]
                    changes.append(abs(change))
                    moves.append((change, e["fighter_id"], after["weight_class_name"],
                                  month_label(after["game_year"], after["game_month"]), old[e["fighter_id"]], e["rank"]))
                else:
                    new_entries += 1

    formatter.subtitle("Movement between consecutive months")
    if not moves:
        formatter.note("Needs two months of rankings in a division.")
    else:
        formatter.note(f"Average move of a fighter who stayed ranked: {sum(changes) / len(changes):.2f} places; "
             f"unchanged {pct(sum(1 for c in changes if c == 0), len(changes))}; new entries {new_entries}")
        for title, chosen in (("Biggest climbs", sorted(moves, key=lambda m: -m[0])[:TOP_MOVERS]),
                              ("Biggest drops", sorted(moves, key=lambda m: m[0])[:TOP_MOVERS])):
            chosen = [m for m in chosen if (m[0] > 0 if title == "Biggest climbs" else m[0] < 0)]
            if chosen:
                formatter.line()
                formatter.note(title)
                formatter.table(["fighter", "division", "month", "from", "to", "change"],
                      [[names.get(f, f"#{f}"), d, month, old, new, f"{c:+d}"] for c, f, d, month, old, new in chosen])

    formatter.subtitle(f"Most months ranked (top {TOP_LONGEST})")
    formatter.table(["fighter", "months ranked", "months at #1"],
          [[names.get(f, f"#{f}"), n, months_top[f]] for f, n in months_ranked.most_common(TOP_LONGEST)])


def _p4p(conn: sqlite3.Connection, names: dict[int, str]) -> None:
    lists = conn.execute("SELECT * FROM p4p_rankings ORDER BY game_year, game_month").fetchall()
    formatter.subtitle("Pound for pound")
    if not lists:
        formatter.note("No P4P rankings recorded yet.")
        return
    entries = conn.execute("SELECT * FROM p4p_ranking_entries").fetchall()
    formatter.note(f"{len(lists)} month{'' if len(lists) == 1 else 's'} recorded ({month_label(lists[0]['game_year'], lists[0]['game_month'])} to "
         f"{month_label(lists[-1]['game_year'], lists[-1]['game_month'])})")
    formatter.line()
    formatter.note("Divisions of the P4P entries (every month)")
    formatter.histogram(Counter(e["weight_class_name"] for e in entries).most_common(), percent=True)
    appearances = Counter(e["fighter_id"] for e in entries)
    top5 = Counter(e["fighter_id"] for e in entries if e["rank"] <= 5)
    number_one = Counter(e["fighter_id"] for e in entries if e["rank"] == 1)
    best = {}
    for e in entries:
        best[e["fighter_id"]] = min(best.get(e["fighter_id"], 99), e["rank"])
    formatter.line()
    formatter.table(["fighter", "months listed", "months top 5", "months #1", "best"],
          [[names.get(f, f"#{f}"), n, top5[f], number_one[f], f"#{best[f]}"] for f, n in appearances.most_common(TOP_LONGEST)])


def _avg(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None
