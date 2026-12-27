"""Real-world punch statistics: CompuBox fight reports from compuboxdata.com, as PDFs or saved web pages.

Reads every PDF in data/real-world-data/compubox/ and every stats page saved by analysis/compubox_fetch.py in
its pages/<id>/ folders, parses them, checks them, and prints how real fighters punch: output and accuracy, jabs
vs power punches, the body, how winners differ from losers, and the pace by round.

A saved stats page carries the whole bout as JSON in its `data-page` attribute (the page's own data, so no
tables are scraped): `parse_page` turns it into the same Fight a PDF gives. A bout that exists as both a PDF and
a page (the page's event name, e.g. OVEZIM12242026, is the PDF's file name) is counted once, from the PDF.

A CompuBox report holds, for both fighters: landed/thrown per round for total punches, jabs and power
punches ("-/-" for scheduled rounds a stoppage left unfought), then the whole-fight totals with body punches
landed (a long name may be wrapped over several lines there). The header gives the result ("AYTON TKO 10
WILLETTS": the first name is the winner, except for a draw or no contest) and the date (MM/DD/YY) and place.

Later, to compare with Prizefighters 2: CompuBox's jab = the game's jab; its power punches = the game's cross,
hooks and uppercuts; body landed = the game's body landed. `fighter_rounds()` gives one flat row per fighter
per round, ready for that comparison.

Needs pypdf (`pip install pypdf`) for the PDFs; the pages need nothing extra. Reading these files is the only
thing here that touches files; the database is not used.
"""

from __future__ import annotations
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import html
import importlib.util
import json
import logging
import re
import sqlite3
import statistics

from analysis import formatter
from analysis.common import DESCRIBE_HEADERS, EDGE_HEADERS, describe_row, edge_row, pct
from api import database

COMPUBOX_DIR = database.DATA_DIR / "real-world-data" / "compubox"
PAGES_SUBDIR = "pages"         # <COMPUBOX_DIR>/pages/<stats id>/page.html, written by analysis/compubox_fetch.py
PAGE_FILE = "page.html"
PUNCH_KINDS = ("total", "jab", "power")
SECTION_TITLES = {             # the per-round tables, by their title line
    "total punches landed / thrown": "total",
    "jab landed / thrown": "jab",
    "power punches landed / thrown": "power",
}
FINAL_TITLE = "final punch stat report"
NO_WINNER_METHODS = {"D", "DRAW", "MDRAW", "SDRAW", "NC"}   # results where the first name did not win
STOPPAGES = {"KO", "TKO", "RTD", "DQ"}
OUTPUT_BIN = 10                # punches thrown per round are grouped 0-9, 10-19, ...
ACCURACY_BIN = 5               # accuracy % grouped 0-4, 5-9, ...

_HEADER = re.compile(
    r"^(?P<first>.+?)\s+(?P<method>KO|TKO|RTD|UD|SD|MD|TD|PTS|DQ|DRAW|MDRAW|SDRAW|D|NC|W)\s*(?P<round>\d+)?\s+(?P<second>.+?)$"
)
_DATE_PLACE = re.compile(r"^(?P<m>\d{1,2})/(?P<d>\d{1,2})/(?P<y>\d{2}|\d{4})\s*-\s*(?P<place>.*)$")
# A round cell is landed/thrown, or "-/-" for a scheduled round that was never fought (a stoppage).
_CELL_TEXT = r"(?:\d+|-)\s*/\s*(?:\d+|-)"
_CELL = re.compile(r"(\d+|-)\s*/\s*(\d+|-)")
_ROW = re.compile(rf"^(?P<name>.*?[A-Za-z].*?)\s+(?P<cells>{_CELL_TEXT}(?:\s+{_CELL_TEXT})*)\s*$")
_CELLS_ONLY = re.compile(rf"^{_CELL_TEXT}(?:\s+{_CELL_TEXT})*\s*$")
# landed (body landed)/thrown; CompuBox leaves "(body)" out when nothing landed, e.g. "0/4"
_FINAL_NUMBERS = r"\s*(\d+)\s*(?:\((\d+)\))?\s*/\s*(\d+)" * 3 + r"\s*$"
_FINAL_ROW = re.compile(r"^(?P<name>.*?[A-Za-z].*?)\s" + _FINAL_NUMBERS)
_FINAL_NUMBERS_ONLY = re.compile(r"^" + _FINAL_NUMBERS)        # the name was wrapped onto the line(s) above
_NAME_ONLY = re.compile(r"^[^\d%/()]*[A-Za-z][^\d%/()]*$")       # e.g. "VALENZUELA" then "JR" on its own line
_DATA_PAGE = re.compile(r'\bdata-page="([^"]*)"')
PAGE_KEYS = {"total": "total", "jab": "jabs", "power": "power"}   # our kind -> the page's key prefix
DRAW_CODES = {"SD": "SDRAW", "MD": "MDRAW"}                       # a page's decision code when its name says draw


@dataclass
class Corner:
    """One fighter in one CompuBox report. Per-round lists hold (landed, thrown); round 1 first."""
    name: str                                   # as printed in the tables (usually the surname, upper case)
    rounds: dict[str, list[tuple[int, int]]] = field(default_factory=dict)     # kind -> per round
    final: dict[str, tuple[int, int]] = field(default_factory=dict)            # kind -> whole fight
    body_landed: dict[str, int] = field(default_factory=dict)                  # kind -> body punches landed
    columns: dict[str, int] = field(default_factory=dict)      # kind -> cells in the row, fought or "-/-"

    def totals(self, kind: str) -> tuple[int, int]:
        """Whole-fight (landed, thrown): the final report if present, else the rounds summed."""
        if kind in self.final:
            return self.final[kind]
        return tuple(map(sum, zip(*self.rounds.get(kind, [])))) or (0, 0)


@dataclass
class Fight:
    file: str
    first_name: str = ""                        # full names from the header, winner first (unless a draw / NC)
    second_name: str = ""
    method: str | None = None
    end_round: int | None = None
    fight_date: date | None = None
    place: str = ""
    corners: list[Corner] = field(default_factory=list)   # in table order
    scheduled_rounds: int = 0                   # columns in the round tables (a stoppage leaves some "-/-")
    winner: int | None = None                   # index into corners; None = draw, no contest or unknown
    problems: list[str] = field(default_factory=list)     # checks that failed (the fight is still used)

    @property
    def rounds(self) -> int:
        return max((len(r) for c in self.corners for r in c.rounds.values()), default=0)

    @property
    def stopped(self) -> bool:
        return self.method in STOPPAGES

    def label(self) -> str:
        if not self.corners:
            return self.file
        if self.winner is None:
            return f"{self.corners[0].name.title()} vs {self.corners[1].name.title()}"
        return f"{self.corners[self.winner].name.title()} def. {self.corners[1 - self.winner].name.title()}"


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #
def read_pdf_text(path: Path) -> str:
    from pypdf import PdfReader           # imported here so the rest of the analysis runs without pypdf
    logging.getLogger("pypdf").setLevel(logging.ERROR)   # a broken file is reported by load_fights, once
    return "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)


def parse_report(text: str, file: str = "") -> Fight:
    """Parse the text of one CompuBox report. Raises ValueError when it isn't one (missing tables)."""
    fight = Fight(file)
    lines = [" ".join(line.split()) for line in text.splitlines()]
    lines = [line for line in lines if line]
    corners: dict[str, Corner] = {}
    section: str | None = None
    pending: tuple[Corner, str] | None = None     # a row that may continue on the next line (long fights)
    name_parts: list[str] = []                    # a fighter's name wrapped over lines of its own

    def corner_for(name: str) -> Corner:
        key = " ".join(name.split()).upper()
        return corners.setdefault(key, Corner(key))

    def round_cells(corner: Corner, kind: str, text: str, append: bool = False) -> None:
        """Store the fought rounds; '-/-' (never fought) ends them. Numbers after a '-/-' are a problem."""
        cells = _CELL.findall(text)
        fought = corner.rounds[kind] if append else []
        before = corner.columns.get(kind, 0) if append else 0
        stopped = len(fought) < before            # the part before the wrap already hit a "-/-"
        for landed, thrown in cells:
            if landed == "-" or thrown == "-":
                stopped = True
            elif stopped:
                fight.problems.append(f"{corner.name}: numbers after a round marked '-/-' in the {kind} table (ignored).")
            else:
                fought.append((int(landed), int(thrown)))
        corner.columns[kind] = before + len(cells)
        corner.rounds[kind] = fought
        fight.scheduled_rounds = max(fight.scheduled_rounds, corner.columns[kind])

    for n, line in enumerate(lines):
        lower = line.lower()
        if n < 3 and fight.method is None and (m := _HEADER.match(line)) and not _CELLS_ONLY.match(line):
            fight.first_name, fight.second_name = m["first"].strip(), m["second"].strip()
            fight.method = m["method"]
            fight.end_round = int(m["round"]) if m["round"] else None
            continue
        if fight.fight_date is None and (m := _DATE_PLACE.match(line)):
            year = int(m["y"]) + (2000 if len(m["y"]) == 2 else 0)
            try:
                fight.fight_date = date(year, int(m["m"]), int(m["d"]))
            except ValueError:
                fight.problems.append(f"Unreadable date '{line}'.")
            fight.place = " ".join(w if len(w.strip(",")) <= 2 else w.title() for w in m["place"].split())  # "GLENDALE, AZ" -> "Glendale, AZ"
            continue
        if lower in SECTION_TITLES:
            section, pending, name_parts = SECTION_TITLES[lower], None, []
            continue
        if lower.startswith(FINAL_TITLE):
            section, pending, name_parts = "final", None, []
            continue
        if lower.startswith("inside the numbers"):
            break
        if section in PUNCH_KINDS:
            if re.fullmatch(r"\d+(?: \d+)*", line):                  # the round numbers
                continue
            if name_parts and _CELLS_ONLY.match(line):               # cells under a wrapped name
                corner = corner_for(" ".join(name_parts))
                round_cells(corner, section, line)
                pending, name_parts = (corner, section), []
                continue
            if pending and _CELLS_ONLY.match(line):                  # a row wrapped onto the next line
                round_cells(*pending, line, append=True)
                continue
            if (m := _ROW.match(line)) and "%" not in line:
                corner = corner_for(m["name"])
                round_cells(corner, section, m["cells"])
                pending, name_parts = (corner, section), []
                continue
            pending = None
            name_parts = name_parts + [line] if _NAME_ONLY.match(line) else []
        elif section == "final":
            if (m := _FINAL_ROW.match(line)) or (name_parts and (m := _FINAL_NUMBERS_ONLY.match(line))):
                name = m["name"] if "name" in m.groupdict() else " ".join(name_parts)
                values = [int(v or 0) for v in m.groups()[-9:]]   # a missing "(body)" is 0
                corner = corner_for(name)
                for i, kind in enumerate(PUNCH_KINDS):
                    landed, body, thrown = values[3 * i: 3 * i + 3]
                    corner.final[kind] = (landed, thrown)
                    corner.body_landed[kind] = body
                name_parts = []
            elif _NAME_ONLY.match(line) and "(" not in line and not lower.startswith("total punches"):
                name_parts.append(line)
            else:
                name_parts = []

    fight.corners = list(corners.values())
    missing = [k for k in PUNCH_KINDS if not all(k in c.rounds for c in fight.corners)]
    if len(fight.corners) != 2 or missing:
        raise ValueError(f"not a CompuBox report I can read (fighters found: {len(fight.corners)}; "
                         f"tables missing: {', '.join(missing) or 'none'})")
    _find_winner(fight)
    _check(fight)
    return fight


def _find_winner(fight: Fight) -> None:
    if fight.method is None:
        fight.problems.append("No result line (e.g. 'AYTON TKO 10 WILLETTS'): winner unknown.")
        return
    if fight.method in NO_WINNER_METHODS:
        return
    first = fight.first_name.upper()
    matches = [i for i, c in enumerate(fight.corners) if first.endswith(c.name) or c.name in first.split()]
    if len(matches) == 1:
        fight.winner = matches[0]
    else:
        fight.problems.append(f"Couldn't tell which table fighter is '{fight.first_name}': winner unknown.")


def _check(fight: Fight) -> None:
    """Consistency checks; problems are reported but the fight is still used."""
    for c in fight.corners:
        lengths = {kind: len(c.rounds[kind]) for kind in PUNCH_KINDS}
        if len(set(lengths.values())) > 1:
            fight.problems.append(f"{c.name}: tables have different numbers of rounds {lengths}.")
            continue
        for r, (tot, jab, power) in enumerate(zip(*(c.rounds[k] for k in PUNCH_KINDS)), start=1):
            if (tot[0], tot[1]) != (jab[0] + power[0], jab[1] + power[1]):
                fight.problems.append(f"{c.name} R{r}: total {tot[0]}/{tot[1]} is not jabs + power punches.")
            for kind, (landed, thrown) in zip(PUNCH_KINDS, (tot, jab, power)):
                if landed > thrown:
                    fight.problems.append(f"{c.name} R{r}: {kind} landed {landed} > thrown {thrown}.")
        for kind in PUNCH_KINDS:
            summed = tuple(map(sum, zip(*c.rounds[kind])))
            if kind in c.final and c.final[kind] != summed:
                fight.problems.append(f"{c.name}: final {kind} {c.final[kind]} differs from the rounds summed {summed}.")
        if not c.final:
            fight.problems.append(f"{c.name}: no final report (body punches unknown).")
    if fight.end_round and fight.rounds and fight.end_round != fight.rounds:
        fight.problems.append(f"The result says round {fight.end_round} but the tables have {fight.rounds} rounds.")


def page_files(directory: Path = COMPUBOX_DIR) -> list[Path]:
    """The saved stats pages: <directory>/pages/<id>/page.html."""
    return sorted((directory / PAGES_SUBDIR).glob(f"*/{PAGE_FILE}"), key=lambda p: p.parent.name)


def load_fights(directory: Path = COMPUBOX_DIR, read_pdfs: bool = True) -> tuple[list[Fight], list[tuple[str, str]]]:
    """Every readable report in `directory`, PDFs and saved pages (oldest first), and (file, reason) for those that
    couldn't be read. A page whose bout is also a PDF is left out (the PDF counts). `read_pdfs=False`: pages only."""
    fights, failed = [], []
    pdfs = sorted(directory.glob("*.pdf"), key=lambda p: p.name.lower()) if read_pdfs else []
    for path in pdfs:
        try:
            fights.append(parse_report(read_pdf_text(path), path.name))
        except Exception as exc:   # a broken or unexpected file must not stop the others
            failed.append((path.name, str(exc) or type(exc).__name__))
    have = {p.stem.upper() for p in pdfs}
    for path in page_files(directory):
        name = f"{PAGES_SUBDIR}/{path.parent.name}"
        try:
            fight, event_name = parse_page(path.read_text(encoding="utf-8"), name)
        except Exception as exc:
            failed.append((name, str(exc) or type(exc).__name__))
            continue
        if event_name.upper() not in have:
            fights.append(fight)
    fights.sort(key=lambda f: (f.fight_date or date.max, f.file))
    return fights, failed


def parse_page(page_html: str, file: str = "") -> tuple[Fight, str]:
    """A saved compuboxdata.com stats page -> (Fight, the event name, e.g. 'OVEZIM12242026'). Raises ValueError when
    the page has no bout data. Fighters keep the page's order (red, then blue); names are the surname as in the PDFs
    (everything after the first name), the full names go in first_name/second_name, winner first."""
    found = _DATA_PAGE.search(page_html)
    if not found:
        raise ValueError("no bout data in the page (no data-page attribute): save it again with compubox_fetch")
    report = json.loads(html.unescape(found.group(1))).get("props", {}).get("report") or {}
    event = report.get("event") or {}
    if not report.get("roundByRound") or not event:
        raise ValueError("the page has no round-by-round statistics")
    fight = Fight(file)
    fight.method = (event.get("decision_abv") or "").upper() or None
    if event.get("winner_id") is None and "draw" in (event.get("decision") or "").lower() \
            and fight.method not in NO_WINNER_METHODS:                  # e.g. 'SD' + 'Split Draw' -> SDRAW
        fight.method = DRAW_CODES.get(fight.method, "DRAW")
    fight.end_round = event.get("rounds_fought")
    fight.scheduled_rounds = event.get("rounds_scheduled") or 0
    try:
        fight.fight_date = datetime.strptime(event.get("event_date", ""), "%B %d, %Y").date()
    except ValueError:
        fight.problems.append(f"Unreadable date '{event.get('event_date')}'.")
    fight.place = " ".join(w if len(w.strip(",")) <= 2 else w.title() for w in (event.get("city") or "").split())

    sides = ("fighter1", "fighter2")
    full = [" ".join((report.get(side) or {}).get("name", "").split()).upper() for side in sides]
    rounds = sorted(report["roundByRound"], key=lambda r: r["round"])
    if fight.end_round and len(rounds) > fight.end_round:     # never fought: nothing to count
        rounds = rounds[:fight.end_round]
    totals = report.get("totals") or {}
    for side, name in zip(sides, full):
        corner = Corner(name.split(" ", 1)[1] if " " in name else name)
        for kind, key in PAGE_KEYS.items():
            corner.rounds[kind] = [(r[side][f"{key}_landed"], r[side][f"{key}_thrown"]) for r in rounds]
            corner.columns[kind] = fight.scheduled_rounds or len(rounds)
            if side in totals:
                corner.final[kind] = (totals[side][f"{key}_landed"], totals[side][f"{key}_thrown"])
                corner.body_landed[kind] = totals[side]["body_landed" if kind == "total" else f"{key}_body_landed"]
        fight.corners.append(corner)

    winner_id = event.get("winner_id")
    ids = [(report.get(side) or {}).get("fighter_id") for side in sides]
    if winner_id is not None and winner_id in ids:
        fight.winner = ids.index(winner_id)
    elif fight.method not in NO_WINNER_METHODS and fight.method != "NC":
        fight.problems.append(f"Result '{report.get('result')}' names no fighter of this bout: winner unknown.")
    order = [fight.winner, 1 - fight.winner] if fight.winner is not None else [0, 1]
    fight.first_name, fight.second_name = full[order[0]], full[order[1]]
    _check(fight)
    return fight, event.get("event_name") or ""


def fighter_rounds(fights: list[Fight]) -> list[dict]:
    """One row per fighter per round: file, round, scheduled_rounds, fighter, opponent, won (True/False/None), stopped_round
    (the partial last round of a stoppage) and '<kind>_landed' / '<kind>_thrown' for total, jab and power."""
    rows = []
    for f in fights:
        for i, c in enumerate(f.corners):
            for r in range(len(c.rounds["total"])):
                row = {"file": f.file, "round": r + 1, "scheduled_rounds": f.scheduled_rounds or f.rounds,
                       "fighter": c.name, "opponent": f.corners[1 - i].name,
                       "won": None if f.winner is None else f.winner == i,
                       "stopped_round": f.stopped and r + 1 == f.rounds}
                for kind in PUNCH_KINDS:
                    row[f"{kind}_landed"], row[f"{kind}_thrown"] = c.rounds[kind][r]
                rows.append(row)
    return rows


# --------------------------------------------------------------------------- #
# Analysis
# --------------------------------------------------------------------------- #
def run(conn: sqlite3.Connection | None = None, directory: Path = COMPUBOX_DIR) -> None:
    """Print the CompuBox analysis (`conn` is unused: this reads the PDFs only)."""
    formatter.title("Real-world punch statistics (CompuBox)")
    if not directory.exists():
        formatter.note(f"No folder {directory}. Put CompuBox PDF reports there.")
        return
    read_pdfs = importlib.util.find_spec("pypdf") is not None
    if not read_pdfs:
        formatter.note("pypdf is not installed: run `pip install pypdf` to read the CompuBox PDFs (pages only for now).")
    fights, failed = load_fights(directory, read_pdfs)
    _files(directory, fights, failed)
    if not fights:
        return
    _fights_table(fights)
    _output_and_accuracy(fights)
    _winners_vs_losers(fights)
    _by_round(fights)


def _files(directory: Path, fights: list[Fight], failed: list[tuple[str, str]]) -> None:
    formatter.subtitle("Files")
    pages = sum(f.file.startswith(f"{PAGES_SUBDIR}/") for f in fights)
    formatter.note(f"{len(fights) + len(failed)} report(s) in {directory}: {len(fights)} read "
                   f"({len(fights) - pages} PDF, {pages} saved page), {len(failed)} not.")
    for name, reason in failed:
        formatter.note(f"  not read: {name}: {reason}")
    flagged = [f for f in fights if f.problems]
    if flagged:
        formatter.note(f"{len(flagged)} report(s) read with warnings (still used):")
        for f in flagged:
            for problem in f.problems:
                formatter.note(f"  {f.file}: {problem}")


KO_TKO = {"KO", "TKO", "RTD"}   # counted as "ended by KO / TKO" (a retirement is a TKO; a DQ is not)


def _fights_table(fights: list[Fight]) -> None:
    """Date, fight ('Ayton     def. Willetts', aligned), result, rounds fought/scheduled and place; sorted by date,
    then place, then scheduled rounds (shortest first, so a card reads undercard to main event)."""
    formatter.subtitle(f"Fights ({len(fights)})")
    ordered = sorted(fights, key=lambda f: (f.fight_date or date.max, f.place, f.scheduled_rounds or f.rounds))
    width = max(len(_first_last(f)[0]) for f in ordered)      # so "def." / "drew." line up
    formatter.table(["date", "fight", "result", "rounds", "place"],
                    [[f.fight_date.isoformat() if f.fight_date else "-", _fight_text(f, width), f.method or "?",
                      f"{f.rounds:>2}/{f.scheduled_rounds or f.rounds:>2}", f.place or "-"]
                     for f in ordered], right={3})
    formatter.note("Rounds = fought/scheduled.")
    formatter.line()
    formatter.histogram(Counter(f.method or "?" for f in fights).most_common(), percent=True)
    formatter.line()
    formatter.note("Scheduled rounds")
    scheduled = Counter(f.scheduled_rounds or f.rounds for f in fights)
    formatter.histogram({f"{n} rounds": scheduled[n] for n in sorted(scheduled)}, percent=True)
    stopped = [f for f in fights if f.method in KO_TKO and f.scheduled_rounds]
    if stopped:
        share = statistics.fmean(100 * f.rounds / f.scheduled_rounds for f in stopped)
        formatter.note(f"Bouts ended by KO / TKO: {len(stopped)} of {len(fights)} ({pct(len(stopped), len(fights))})")
        formatter.note(f"Stoppages came on average {share:.2f}% of the way through the scheduled distance.")


def _first_last(f: Fight) -> tuple[str, str]:
    """The winner then the loser; with no winner, the fighters in the order the report lists them."""
    names = [c.name.title() for c in f.corners]
    if f.winner is None:
        return names[0], names[1]
    return names[f.winner], names[1 - f.winner]


def _fight_text(f: Fight, width: int) -> str:
    """'Ayton     def. Willetts'; a draw reads 'Dunn      drew. Frost'; a no contest (or an unknown winner) 'vs.'."""
    first, second = _first_last(f)
    if f.winner is not None:
        word = "def."
    elif f.method in NO_WINNER_METHODS - {"NC"}:
        word = "drew."
    else:
        word = "vs."
    return f"{first:<{width}} {word:<5} {second}"


def _appearances(fights: list[Fight]) -> list[tuple[Fight, int]]:
    return [(f, i) for f in fights for i in range(len(f.corners))]


def _output_and_accuracy(fights: list[Fight]) -> None:
    apps = _appearances(fights)
    formatter.subtitle(f"Output and accuracy per fighter per fight ({len(apps)} fighter-fights)")

    def per_round(kind: str, which: int):
        return [f.corners[i].totals(kind)[which] / f.rounds for f, i in apps if f.rounds]

    def accuracy(kind: str):
        return [100 * landed / thrown for f, i in apps for landed, thrown in [f.corners[i].totals(kind)] if thrown]

    rows = [
        describe_row("thrown per round", per_round("total", 1)),
        describe_row("landed per round", per_round("total", 0)),
        describe_row("jabs thrown per round", per_round("jab", 1)),
        describe_row("power thrown per round", per_round("power", 1)),
        describe_row("accuracy % (all)", accuracy("total")),
        describe_row("accuracy % (jab)", accuracy("jab")),
        describe_row("accuracy % (power)", accuracy("power")),
        describe_row("jabs as % of thrown", [100 * f.corners[i].totals("jab")[1] / f.corners[i].totals("total")[1]
                                            for f, i in apps if f.corners[i].totals("total")[1]]),
        describe_row("body as % of landed", [100 * f.corners[i].body_landed["total"] / f.corners[i].totals("total")[0]
                                            for f, i in apps if f.corners[i].body_landed and f.corners[i].totals("total")[0]]),
    ]
    formatter.table(DESCRIBE_HEADERS, rows)
    formatter.note("Per round = whole-fight count / rounds fought (a stopped last round counts as one).")

    formatter.line()
    formatter.note(f"Punches thrown per round (groups of {OUTPUT_BIN})")
    formatter.histogram(_groups(per_round("total", 1), OUTPUT_BIN), percent=True)
    formatter.line()
    formatter.note(f"Accuracy %, all punches (groups of {ACCURACY_BIN})")
    formatter.histogram(_groups(accuracy("total"), ACCURACY_BIN), percent=True)

    landed = Counter()
    thrown = Counter()
    body = Counter()
    for f, i in apps:
        for kind in PUNCH_KINDS:
            l, t = f.corners[i].totals(kind)
            landed[kind] += l
            thrown[kind] += t
            body[kind] += f.corners[i].body_landed.get(kind, 0)
    formatter.line()
    formatter.note("All fights pooled")
    formatter.table(["punches", "landed", "thrown", "accuracy", "body landed", "body % of landed"],
                    [[kind, landed[kind], thrown[kind], pct(landed[kind], thrown[kind]), body[kind],
                      pct(body[kind], landed[kind])] for kind in PUNCH_KINDS])


def _winners_vs_losers(fights: list[Fight]) -> None:
    decided = [f for f in fights if f.winner is not None]
    formatter.subtitle(f"Winners vs losers ({len(decided)} fights with a winner)")
    if not decided:
        formatter.note("No fight with a known winner yet.")
        return

    def pairs(value) -> list[tuple[float, float]]:
        out = []
        for f in decided:
            w, l = value(f.corners[f.winner], f), value(f.corners[1 - f.winner], f)
            if w is not None and l is not None:
                out.append((w, l))
        return out

    def acc(kind):
        return lambda c, f: 100 * c.totals(kind)[0] / c.totals(kind)[1] if c.totals(kind)[1] else None

    formatter.table(EDGE_HEADERS, [
        edge_row("landed", pairs(lambda c, f: c.totals("total")[0])),
        edge_row("thrown", pairs(lambda c, f: c.totals("total")[1])),
        edge_row("accuracy %", pairs(acc("total"))),
        edge_row("jabs landed", pairs(lambda c, f: c.totals("jab")[0])),
        edge_row("power landed", pairs(lambda c, f: c.totals("power")[0])),
        edge_row("power accuracy %", pairs(acc("power"))),
        edge_row("body landed", pairs(lambda c, f: c.body_landed.get("total") if c.body_landed else None)),
    ])
    rounds_won = []
    for f in decided:
        w, l = f.corners[f.winner].rounds["total"], f.corners[1 - f.winner].rounds["total"]
        rounds_won += [(a[0], b[0]) for a, b in zip(w, l)]
    higher = sum(1 for a, b in rounds_won if a > b)
    lower = sum(1 for a, b in rounds_won if a < b)
    formatter.note(f"Rounds where the eventual winner landed more: {higher} of {len(rounds_won)} "
                   f"({pct(higher, higher + lower)} of rounds with a difference).")


def _by_round(fights: list[Fight]) -> None:
    formatter.subtitle("Pace by round (all fighters; the partial last round of a stoppage left out)")
    groups = defaultdict(list)
    for row in fighter_rounds(fights):
        if not row["stopped_round"]:
            groups[row["round"]].append(row)
    rows = []
    for r in sorted(groups):
        g = groups[r]
        thrown = sum(x["total_thrown"] for x in g)
        landed = sum(x["total_landed"] for x in g)
        jabs = sum(x["jab_thrown"] for x in g)
        rows.append([f"R{r}", len(g), statistics.fmean(x["total_thrown"] for x in g),
                     statistics.fmean(x["total_landed"] for x in g), pct(landed, thrown), pct(jabs, thrown)])
    formatter.table(["round", "fighter-rounds", "avg thrown", "avg landed", "accuracy", "jab share"], rows)


def _groups(values: list[float], width: int) -> dict[str, int]:
    """Counts in groups of `width` (0-9, 10-19, ...), empty groups between kept."""
    if not values:
        return {}
    counts = Counter(int(v // width) for v in values)
    return {f"{g * width}-{g * width + width - 1}": counts[g] for g in range(min(counts), max(counts) + 1)}
