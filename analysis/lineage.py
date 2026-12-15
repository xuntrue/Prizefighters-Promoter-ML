"""Championship lineage: each division's reigns, defences and title bouts.

There is no table of belt changes, so the lineage is pieced together, oldest first, from:
  * monthly ranking snapshots, which record who held the belt that month;
  * title-bout results: the winner of a title bout holds the belt afterwards, a draw changes nothing;
  * the current `champion` table, as of the in-game date.
When a snapshot or the current table names someone other than the lineage so far (a belt set by hand, or
vacated), the lineage follows it and says so.
"""

from __future__ import annotations
from collections import defaultdict
from dataclasses import dataclass, field

import sqlite3

from analysis import formatter
from analysis.common import (
    completed_bouts, fighter_names, in_game_date, month_label, weight_classes,
)


@dataclass
class Reign:
    fighter_id: int
    start: str
    how: str
    end: str | None = None
    ended: str = "current"
    defences: int = 0
    draws: int = 0
    bouts: list = field(default_factory=list)


def run(conn: sqlite3.Connection) -> None:
    formatter.title("Championship lineage")
    names = fighter_names(conn)
    today = in_game_date(conn).isoformat()
    events = defaultdict(list)   # weight_class_id -> (date, order, kind, payload)
    for s in conn.execute("SELECT * FROM rankings"):
        label = month_label(s["game_year"], s["game_month"])
        events[s["weight_class_id"]].append((s["recorded_in_game_date"], 0, "ranking", (s["champion_fighter_id"], label)))
    for b in completed_bouts(conn):
        if b["title"]:
            events[b["weight_class_id"]].append((b["bout_date"], 1, "bout", b))
    for c in conn.execute("SELECT weight_class_id, fighter_id FROM champion"):
        events[c["weight_class_id"]].append((today, 2, "current", (c["fighter_id"], "today")))

    quiet = []
    for division in weight_classes(conn):
        division_events = sorted(events.get(division["weight_class_id"], []), key=lambda e: (e[0], e[1]))
        if not any(kind == "bout" for _, _, kind, _ in division_events) and not any(
                kind != "bout" and payload[0] for _, _, kind, payload in division_events):
            quiet.append(division["name"])
            continue
        _show_division(division["name"], _reigns(division_events, names), names)
    if quiet:
        formatter.subtitle("No champion and no title bouts yet")
        formatter.note(", ".join(quiet))


def _reigns(division_events: list, names: dict[int, str]) -> list[Reign]:
    reigns: list[Reign] = []
    holder: Reign | None = None

    def close(when: str, why: str) -> None:
        nonlocal holder
        if holder:
            holder.end, holder.ended = when, why
            holder = None

    def crown(fighter_id: int, when: str, how: str) -> None:
        nonlocal holder
        holder = Reign(fighter_id, when, how)
        reigns.append(holder)

    for when, _, kind, payload in division_events:
        if kind == "bout":
            b = payload
            winner, loser = b["winner"], b["loser"]
            how = _method(b)
            if holder and holder.fighter_id in (b["red"], b["blue"]):
                opponent = b["blue"] if holder.fighter_id == b["red"] else b["red"]
                holder.bouts.append((when, opponent, "draw" if winner is None else ("W" if winner == holder.fighter_id else "L"), how))
                if winner is None:
                    holder.draws += 1
                elif winner == holder.fighter_id:
                    holder.defences += 1
                else:
                    close(when, f"lost to {names.get(winner)} ({how})")
                    crown(winner, when, f"beat {names.get(loser)} ({how})")
            elif winner is not None:
                vacant = holder is None
                close(when, f"belt went to {names.get(winner)} in a bout without the champion")
                crown(winner, when, f"won the {'vacant ' if vacant else ''}title vs {names.get(loser)} ({how})")
        else:
            fighter_id, label = payload
            current = holder.fighter_id if holder else None
            if fighter_id == current:
                continue
            source = "the current champion list" if kind == "current" else f"the {label} ranking"
            if fighter_id is None:
                close(when, f"vacated (per {source})")
            else:
                close(when, f"replaced by {names.get(fighter_id)} (per {source})")
                crown(fighter_id, when, f"champion per {source}")
    return reigns


def _show_division(name: str, reigns: list[Reign], names: dict[int, str]) -> None:
    formatter.subtitle(name)
    if not reigns:
        formatter.note("Title bouts recorded, but none decided yet.")
        return
    formatter.table(["#", "champion", "from", "to", "how it began", "def", "draws", "how it ended"],
          [[n, names.get(r.fighter_id, f"#{r.fighter_id}"), r.start, r.end or "-", r.how, r.defences, r.draws, r.ended]
           for n, r in enumerate(reigns, start=1)])
    log = [(when, names.get(r.fighter_id), names.get(opponent), outcome, how)
           for r in reigns for when, opponent, outcome, how in r.bouts]
    if log:
        formatter.line()
        formatter.note("Title bouts with the champion")
        formatter.table(["date", "champion", "challenger", "result", "method"], log)


def _method(b: dict) -> str:
    if b["method"] in ("KO", "TKO"):
        return f"{b['method']} R{b['end_round']}"
    if b["method"] == "DRAW":
        return f"{b['draw_type'] or ''} draw".strip()
    return b["method"]
