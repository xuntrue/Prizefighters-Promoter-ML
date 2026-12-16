"""Who has been signed: divisions, countries, stance and style, age, size, records and signings over time."""

from __future__ import annotations
from collections import Counter, defaultdict

import sqlite3

import pandas as pd

from analysis import formatter
from analysis.common import (
    DESCRIBE_HEADERS, age_years, counted, describe_row, in_game_date, month_label, pct, weight_classes,
)
from api.PrizeFighterAPI import STANCES, STYLES

TOP_COUNTRIES = 15
TOP_RECORDS = 10
AGE_BIN_YEARS = 3
BOUT_BIN = 3          # pro bouts are grouped 0, 1-3, 4-6, ...
RATE_BIN = 10         # win % and KO % are grouped 0-9, 10-19, ... 90-99, then 100 on its own


def run(conn: sqlite3.Connection) -> None:
    formatter.title("Fighters signed")
    today = in_game_date(conn)
    fighters = [dict(r) for r in conn.execute(
        """
        SELECT f.*, c.name AS country_name, w.name AS division,
               r.wins, r.ko_wins, r.losses, r.draws
        FROM fighters f
        JOIN countries c ON c.a2 = f.country
        JOIN weight_classes w ON w.weight_class_id = f.weight_class_id
        LEFT JOIN records r ON r.fighter_id = f.fighter_id
        """
    )]
    if not fighters:
        formatter.note("No fighters signed yet.")
        return
    active = [f for f in fighters if f["retired_in_game_date"] is None]

    formatter.subtitle("Overview")
    debut = [f for f in active if (f["wins"] or 0) + (f["losses"] or 0) + (f["draws"] or 0) == 0]
    with_contract = conn.execute(
        "SELECT COUNT(DISTINCT fighter_id) FROM contracts WHERE terminated_in_game_date IS NULL AND expires_in_game_date > ?",
        (today.isoformat(),),
    ).fetchone()[0]
    formatter.note(f"In-game date          {today:%a %d %b %Y}")
    formatter.note(f"Signed (all time)     {len(fighters)}")
    formatter.note(f"Active                {len(active)}")
    formatter.note(f"Retired               {len(fighters) - len(active)}")
    formatter.note(f"Debut (0-0-0, active) {len(debut)} ({pct(len(debut), len(active))})")
    formatter.note(f"With a gym contract   {with_contract} ({pct(with_contract, len(active))})")
    formatter.note("Everything below counts active fighters only.")

    formatter.subtitle("Divisions")
    order = [w["name"] for w in weight_classes(conn)]
    formatter.histogram(counted([f["division"] for f in active], order), percent=True)

    formatter.subtitle(f"Countries (top {TOP_COUNTRIES})")
    countries = Counter(f"{f['country']} {f['country_name']}" for f in active)
    top = countries.most_common(TOP_COUNTRIES)
    rest = sum(countries.values()) - sum(n for _, n in top)
    formatter.histogram(top + ([(f"{len(countries) - len(top)} other countries", rest)] if rest else []), percent=True)
    formatter.note(f"{len(countries)} countries in all.")

    formatter.subtitle("Stance")
    formatter.histogram(counted([f["stance"] for f in active], list(STANCES)), percent=True)

    formatter.subtitle("Style")
    formatter.histogram(counted([f["style"] for f in active], list(STYLES)), percent=True)

    formatter.subtitle("Style by stance")
    grid = Counter((f["style"], f["stance"]) for f in active)
    formatter.table(["style"] + list(STANCES) + ["southpaw %"],
          [[s] + [grid[(s, st)] for st in STANCES]
           + [pct(grid[(s, "Southpaw")], sum(grid[(s, st)] for st in STANCES))] for s in STYLES])

    formatter.subtitle(f"Age at the in-game date (years, {AGE_BIN_YEARS}-year groups)")
    ages = [age_years(f["birthdate"], today) for f in active]
    formatter.table(DESCRIBE_HEADERS, [describe_row("age", ages)])
    groups = Counter(int(a // AGE_BIN_YEARS) * AGE_BIN_YEARS for a in ages)
    formatter.line()
    formatter.histogram([(f"{g}-{g + AGE_BIN_YEARS - 1}", groups[g]) for g in sorted(groups)], percent=True)

    formatter.subtitle("Weight and reach by division")
    by_division = defaultdict(list)
    for f in active:
        by_division[f["division"]].append(f)
    rows = []
    for name in order:
        group = by_division.get(name)
        if not group:
            continue
        weights = [f["weight_lbs"] for f in group]
        reaches = [f["reach_in"] for f in group]
        rows.append([name, len(group), min(weights), sum(weights) / len(weights), max(weights),
                     min(reaches), sum(reaches) / len(reaches), max(reaches)])
    formatter.table(["division", "n", "lbs min", "lbs avg", "lbs max", "reach min", "reach avg", "reach max"], rows)

    formatter.subtitle("Reach by style")
    formatter.table(DESCRIBE_HEADERS, [describe_row(s, [f["reach_in"] for f in active if f["style"] == s]) for s in STYLES])

    formatter.subtitle("Professional records")
    recorded = [f for f in active if f["wins"] is not None]
    experienced = [f for f in recorded if _bouts(f) > 0]
    winners = [f for f in experienced if f["wins"] > 0]

    bouts = [_bouts(f) for f in recorded]
    formatter.note(f"Number of pro bouts (all {len(bouts)} active fighters)")
    formatter.distribution(pd.Series(bouts, dtype=float), decimals=1)
    formatter.line()
    formatter.histogram(_binned(bouts, BOUT_BIN, separate_zero=True), percent=True)

    win_rates = [100 * f["wins"] / _bouts(f) for f in experienced]
    formatter.line()
    formatter.note(f"Win rate % ({len(win_rates)} fighters with 1+ bouts)")
    formatter.distribution(pd.Series(win_rates, dtype=float), decimals=1)
    formatter.line()
    formatter.histogram(_rate_bins(win_rates), percent=True)

    ko_rates = [100 * f["ko_wins"] / f["wins"] for f in winners]
    formatter.line()
    formatter.note(f"KO rate % of wins ({len(ko_rates)} fighters with 1+ wins)")
    formatter.distribution(pd.Series(ko_rates, dtype=float), decimals=1)
    formatter.line()
    formatter.histogram(_rate_bins(ko_rates), percent=True)

    unbeaten = sorted((f for f in experienced if f["losses"] == 0),
                      key=lambda f: (-_bouts(f), -_ko_rate(f), f["last_name"], f["first_name"]))
    formatter.subtitle(f"Undefeated active fighters ({len(unbeaten)}): most bouts first, then KO rate")
    formatter.table(["fighter", "division", "record", "bouts", "KO %"],
                    [[f"{f['first_name']} {f['last_name']}", f["division"],
                      f"{f['wins']}({f['ko_wins']})-{f['losses']}-{f['draws']}", _bouts(f),
                      pct(f["ko_wins"], f["wins"])] for f in unbeaten], right={2})
    formatter.note("Undefeated = no losses and 1+ bouts (draws allowed). Record is W(KO)-L-D.")

    formatter.subtitle(f"Most wins (top {TOP_RECORDS})")
    best = sorted(experienced, key=lambda f: (-f["wins"], f["losses"], -f["ko_wins"]))[:TOP_RECORDS]
    formatter.table(["fighter", "division", "W", "KO", "L", "D", "win %"],
          [[f"{f['first_name']} {f['last_name']}", f["division"], f["wins"], f["ko_wins"], f["losses"], f["draws"],
            pct(f["wins"], f["wins"] + f["losses"] + f["draws"])] for f in best])

    formatter.subtitle("Signings by in-game month")
    months = Counter(f["signed_in_game_date"][:7] for f in fighters)
    formatter.histogram([(month_label(int(m[:4]), int(m[5:])), months[m]) for m in sorted(months)], percent=True)


def _bouts(fighter: dict) -> int:
    return fighter["wins"] + fighter["losses"] + fighter["draws"]


def _ko_rate(fighter: dict) -> float:
    return fighter["ko_wins"] / fighter["wins"] if fighter["wins"] else 0.0


def _binned(values: list[int], width: int, separate_zero: bool = False) -> dict[str, int]:
    """Counts in groups of `width` (1-3, 4-6, ... when 0 stands alone; else 0-2, 3-5, ...), empty groups kept."""
    if not values:
        return {}
    counts: Counter = Counter()
    for v in values:
        counts["0" if separate_zero and v == 0 else _group(v, width, separate_zero)] += 1
    labels = (["0"] if separate_zero else []) + [_group(v, width, separate_zero)
                                                  for v in range(1 if separate_zero else 0, max(values) + 1, width)]
    return {label: counts[label] for label in labels}


def _group(value: int, width: int, offset: bool) -> str:
    start = ((value - offset) // width) * width + offset
    return f"{start}-{start + width - 1}"


def _rate_bins(rates: list[float]) -> dict[str, int]:
    """0-9, 10-19, ... 90-99 and 100 (a perfect rate gets its own row)."""
    if not rates:
        return {}
    labels = [f"{lo}-{lo + RATE_BIN - 1}" for lo in range(0, 100, RATE_BIN)] + ["100"]
    counts = Counter("100" if r >= 100 else labels[int(r // RATE_BIN)] for r in rates)
    return {label: counts[label] for label in labels}
