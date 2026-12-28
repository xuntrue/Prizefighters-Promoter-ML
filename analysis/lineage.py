"""Championship lineage: each division's reigns, defences and title bouts.

The lineage is pieced together, oldest first, from:
  * monthly ranking snapshots, which record who held the belt that month;
  * title-bout results: the winner of a title bout holds the belt afterwards, a draw changes nothing;
  * the belt history (schema v19): every crowning and vacating since, with its date and reason;
  * the current `champion` table, as of the in-game date.
When a source names someone other than the lineage so far, the lineage follows it and says so.
Reign length is in in-game calendar days, up to the in-game date for a current reign.
Under each division's reigns, every title bout is listed (oldest first): who held the belt going in (or
"vacant"), the bout, the method and what it did to the belt: retained, new champion, won the vacant title,
still vacant after a draw, or a bout without the champion.
"""

from __future__ import annotations
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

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
    for h in conn.execute("SELECT * FROM belt_history WHERE weight_class_id IS NOT NULL ORDER BY belt_event_id"):
        events[h["weight_class_id"]].append((h["in_game_date"], 2, "history", dict(h)))
    for c in conn.execute("SELECT weight_class_id, fighter_id FROM champion"):
        events[c["weight_class_id"]].append((today, 3, "current", (c["fighter_id"], "today")))

    quiet = []
    for division in weight_classes(conn):
        division_events = sorted(events.get(division["weight_class_id"], []), key=lambda e: (e[0], e[1]))
        if not any(kind == "bout" for _, _, kind, _ in division_events) and not any(
                kind != "bout" and payload[0] for _, _, kind, payload in division_events):
            quiet.append(division["name"])
            continue
        reigns, title_bouts = _reigns(division_events, names)
        _show_division(division["name"], reigns, title_bouts, names, today)
    if quiet:
        formatter.subtitle("No champion and no title bouts yet")
        formatter.note(", ".join(quiet))


def _reigns(division_events: list, names: dict[int, str]) -> tuple[list[Reign], list[list]]:
    """The reigns, oldest first, and every title bout as a table row: date, belt before, bout, method, outcome."""
    reigns: list[Reign] = []
    title_bouts: list[list] = []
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
            before = names.get(holder.fighter_id, f"#{holder.fighter_id}") if holder else "vacant"
            title_bouts.append([when, before, _bout_text(b, names), how, _outcome(b, holder, names)])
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
        elif kind == "history":
            e = payload
            current = holder.fighter_id if holder else None
            if e["event"] == "CROWNED" and e["fighter_id"] != current:
                close(when, f"replaced by {names.get(e['fighter_id'])} (per belt history)")
                note = "date inferred at upgrade" if e["inferred"] else "belt history"
                crown(e["fighter_id"], when, f"crowned ({note})")
            elif e["event"] == "VACATED" and e["fighter_id"] == current and e["reason"] != "REPLACED":
                close(when, VACATE_WORDS.get(e["reason"], e["reason"].lower()))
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
    return reigns, title_bouts


def _bout_text(b: dict, names: dict[int, str]) -> str:
    """'Brooks def. Alvarez', or 'Brooks drew with Alvarez' (red first for a draw)."""
    if b["winner"] is None:
        return f"{names.get(b['red'], '?')} drew with {names.get(b['blue'], '?')}"
    return f"{names.get(b['winner'], '?')} def. {names.get(b['loser'], '?')}"


def _outcome(b: dict, holder: Reign | None, names: dict[int, str]) -> str:
    """What the bout did to the belt, judged by who held it going in."""
    winner = b["winner"]
    if holder is None:
        return "still vacant" if winner is None else "won the vacant title"
    if holder.fighter_id in (b["red"], b["blue"]):
        if winner is None:
            return "retained (draw)"
        return "retained" if winner == holder.fighter_id else "new champion"
    if winner is None:      # the champion wasn't in it: a draw changes nothing
        return "draw, without the champion"
    return "won the title, without the champion"


VACATE_WORDS = {"VACATED": "vacated", "RETIRED": "vacated on retiring", "DIVISION_DELETED": "division deleted"}


def _show_division(name: str, reigns: list[Reign], title_bouts: list[list], names: dict[int, str],
                   today: str) -> None:
    formatter.subtitle(name)
    if not reigns:
        formatter.note("Title bouts recorded, but none decided yet.")
    else:
        formatter.table(["#", "champion", "from", "to", "days", "how it began", "def", "draws", "how it ended"],
              [[n, names.get(r.fighter_id, f"#{r.fighter_id}"), r.start, r.end or "-", _days(r.start, r.end or today),
                r.how, r.defences, r.draws, r.ended]
               for n, r in enumerate(reigns, start=1)])
    if title_bouts:
        formatter.line()
        formatter.note(f"All title bouts ({len(title_bouts)})")
        formatter.table(["date", "belt before", "bout", "method", "outcome"], title_bouts)


def _method(b: dict) -> str:
    if b["method"] in ("KO", "TKO"):
        return f"{b['method']} R{b['end_round']}"
    if b["method"] == "DRAW":
        return f"{b['draw_type'] or ''} draw".strip()
    return b["method"]


def _days(start: str, end: str) -> int:
    return (date.fromisoformat(end) - date.fromisoformat(start)).days
