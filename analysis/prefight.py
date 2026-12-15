"""Pre-fight data: coverage, what the sheets look like, and which pre-fight numbers the winners had more of.

The "edges" tables are a first look at features for the outcome model: for every decided bout with a pre-fight
sheet on both sides, how often the fighter with the higher value won.
"""

from __future__ import annotations
from collections import Counter, defaultdict
from dataclasses import fields

import sqlite3

from analysis import formatter
from analysis.common import (
    DESCRIBE_HEADERS, EDGE_HEADERS, completed_bouts, describe_row, edge_row, pct, prefight_sides, winner_loser_pairs,
)
from api.PrizeFighterAPI import SIGNATURE_TRAIT_GROUPS, STYLES, TENDENCY_PAIRS, Attributes

TENDENCY_FIELDS = [field for field, *_ in TENDENCY_PAIRS]
ATTRIBUTE_FIELDS = [f.name for f in fields(Attributes)]   # strength ... rear_uppercut
MIN_FOR_TRAIT_RATE = 3   # appearances before a trait's win rate is shown


def run(conn: sqlite3.Connection) -> None:
    formatter.title("Pre-fight data")
    sheets = prefight_sides(conn)
    if not sheets:
        formatter.note("No pre-fight data saved for any bout yet.")
        return
    bouts = completed_bouts(conn)
    with_sheets = [b for b in bouts if (b["bout_id"], b["red"]) in sheets and (b["bout_id"], b["blue"]) in sheets]
    decided = [b for b in with_sheets if b["winner"] is not None]

    formatter.subtitle("Coverage")
    bout_ids = {bout_id for bout_id, _ in sheets}
    formatter.note(f"Bouts with pre-fight sheets  {len(bout_ids)} ({len(sheets)} sheets)")
    formatter.note(f"...of which have a result    {len(with_sheets)} ({len(decided)} decided)")
    formatter.note(f"Results without sheets       {len(bouts) - len(with_sheets)}")
    for table_name in ("attributes", "skills", "tendencies", "career_statistics", "prefight_profiles"):
        rows, fighters = conn.execute(f"SELECT COUNT(*), COUNT(DISTINCT fighter_id) FROM {table_name}").fetchone()
        formatter.note(f"{table_name:<28} {rows} rows for {fighters} fighters")

    all_sheets = list(sheets.values())
    _attributes(all_sheets, decided, sheets)
    _skills(all_sheets, decided, sheets)
    _tendencies(conn, all_sheets, decided, sheets)
    _career(decided, sheets)
    _progression(conn)


def _value(sheets: dict, key: str):
    return lambda b, fid: sheets[(b["bout_id"], fid)][key]


def _attributes(all_sheets: list[dict], decided: list[dict], sheets: dict) -> None:
    formatter.subtitle("Attributes on the sheets (0.5-10)")
    rows = [describe_row(f, [s[f] for s in all_sheets]) for f in ATTRIBUTE_FIELDS]
    rows.append(describe_row("average of all 11", [_overall(s) for s in all_sheets]))
    formatter.table(DESCRIBE_HEADERS, rows)
    if decided:
        formatter.subtitle(f"Attribute edges ({len(decided)} decided bouts), strongest first")
        edges = [edge_row(f, winner_loser_pairs(decided, _value(sheets, f))) for f in ATTRIBUTE_FIELDS]
        edges.sort(key=lambda r: -_rate(r))
        edges.append(edge_row("average of all 11", winner_loser_pairs(decided, lambda b, fid: _overall(sheets[(b["bout_id"], fid)]))))
        formatter.table(EDGE_HEADERS, edges)


def _skills(all_sheets: list[dict], decided: list[dict], sheets: dict) -> None:
    formatter.subtitle("Skill level on the sheets")
    formatter.table(DESCRIBE_HEADERS, [describe_row("level", [s["level"] for s in all_sheets]),
                             describe_row("traits held", [_trait_count(s) for s in all_sheets])])
    if decided:
        formatter.line()
        formatter.table(EDGE_HEADERS, [
            edge_row("skill level", winner_loser_pairs(decided, _value(sheets, "level"))),
            edge_row("traits held", winner_loser_pairs(decided, lambda b, fid: _trait_count(sheets[(b["bout_id"], fid)]))),
            edge_row("trait levels summed", winner_loser_pairs(decided, lambda b, fid: _trait_levels(sheets[(b["bout_id"], fid)]))),
        ])

    formatter.subtitle("Signature traits (on the sheets, and win rate when held)")
    held = Counter()
    record = defaultdict(Counter)
    for b in decided:
        for fid in (b["red"], b["blue"]):
            for trait in _traits(sheets[(b["bout_id"], fid)]):
                record[trait]["W" if fid == b["winner"] else "L"] += 1
    for s in all_sheets:
        held.update(_traits(s))
    rows = []
    for n, names in enumerate(SIGNATURE_TRAIT_GROUPS.values(), start=1):
        for name in names:
            w, l = record[name]["W"], record[name]["L"]
            rate = pct(w, w + l) if w + l >= MIN_FOR_TRAIT_RATE else "-"
            rows.append([n, name, held[name], w, l, rate])
    formatter.table(["group", "trait", "sheets", "W", "L", "win %"], rows)
    formatter.note(f"Win % is shown once a trait has {MIN_FOR_TRAIT_RATE}+ decided appearances.")


def _tendencies(conn: sqlite3.Connection, all_sheets: list[dict], decided: list[dict], sheets: dict) -> None:
    formatter.subtitle("Tendencies on the sheets (0 = left word, 100 = right word)")
    labels = {field: f"{field} ({left}/{right}{', ' + half.lower() if half else ''})"
              for field, left, right, half in TENDENCY_PAIRS}
    formatter.table(DESCRIBE_HEADERS, [describe_row(labels[f], [s[f] for s in all_sheets]) for f in TENDENCY_FIELDS])

    styles = {r["fighter_id"]: r["style"] for r in conn.execute("SELECT fighter_id, style FROM fighters")}
    by_style = defaultdict(lambda: defaultdict(list))
    for (_, fid), s in sheets.items():
        for f in TENDENCY_FIELDS:
            by_style[styles[fid]][f].append(s[f])
    formatter.subtitle("Average tendencies by style")
    present = [st for st in STYLES if by_style[st]]
    formatter.table(["tendency"] + present,
          [[f] + [sum(by_style[st][f]) / len(by_style[st][f]) for st in present] for f in TENDENCY_FIELDS])

    if decided:
        formatter.subtitle("Tendency edges (does leaning further right win?)")
        formatter.table(EDGE_HEADERS, [edge_row(f, winner_loser_pairs(decided, _value(sheets, f))) for f in TENDENCY_FIELDS])


def _career(decided: list[dict], sheets: dict) -> None:
    if not decided:
        return

    def accuracy(b, fid):
        s = sheets[(b["bout_id"], fid)]
        return 100 * s["punches_landed"] / s["punches_thrown"] if s["punches_thrown"] else None

    def landed_vs_taken(b, fid):
        s = sheets[(b["bout_id"], fid)]
        return s["punches_landed"] - s["punches_taken"]

    formatter.subtitle("Career statistics edges (before the bout)")
    formatter.table(EDGE_HEADERS, [
        edge_row("career accuracy %", winner_loser_pairs(decided, accuracy)),
        edge_row("landed - taken", winner_loser_pairs(decided, landed_vs_taken)),
        edge_row("knockdowns scored", winner_loser_pairs(decided, _value(sheets, "career_knockdowns"))),
        edge_row("times knocked down", winner_loser_pairs(decided, _value(sheets, "times_knocked_down"))),
        edge_row("total fans", winner_loser_pairs(decided, _value(sheets, "total_fans"))),
    ])
    formatter.note("Debut fighters have all-zero career statistics, so accuracy leaves them out.")


def _progression(conn: sqlite3.Connection) -> None:
    formatter.subtitle("Attribute progression (fighters with 2+ attribute records)")
    history = defaultdict(list)
    for r in conn.execute(f"SELECT fighter_id, {', '.join(ATTRIBUTE_FIELDS)} FROM attributes ORDER BY attribute_id"):
        history[r["fighter_id"]].append(sum(r[f] for f in ATTRIBUTE_FIELDS))
    gains = [h[-1] - h[0] for h in history.values() if len(h) > 1]
    steps = [b - a for h in history.values() for a, b in zip(h, h[1:])]
    if not gains:
        formatter.note("Nobody has two attribute records yet.")
        return
    formatter.table(DESCRIBE_HEADERS, [describe_row("points gained, first to latest", gains),
                             describe_row("points gained per new record", steps)])
    formatter.note(f"{len(gains)} fighters; points = the 11 attributes summed (max 110).")


# --------------------------------------------------------------------------- #
def _overall(sheet: dict) -> float:
    return sum(sheet[f] for f in ATTRIBUTE_FIELDS) / len(ATTRIBUTE_FIELDS)


def _traits(sheet: dict) -> list[str]:
    return [sheet[f"trait_{n}"] for n in (1, 2, 3, 4) if sheet[f"trait_{n}"]]


def _trait_count(sheet: dict) -> int:
    return len(_traits(sheet))


def _trait_levels(sheet: dict) -> int:
    return sum(sheet[f"trait_{n}_level"] or 0 for n in (1, 2, 3, 4))


def _rate(row: list) -> float:
    """Sort key: the higher-won share of an edge row (rows with no decisive pairs last)."""
    higher, lower = row[2], row[3]
    return higher / (higher + lower) if higher + lower else -1

