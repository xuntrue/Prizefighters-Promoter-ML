"""Tests for the CompuBox reader and analysis (analysis/compubox.py).

The reports here are invented (made-up fighters and numbers) in the layout of a compuboxdata.com PDF, so
no real report needs to be in the repository. Covers: parsing a stoppage (winner, date MM/DD/YY, place,
per-round tables, final report with body punches); a draw (no winner); a decision where the winner is
named second in the tables; rows wrapped onto a second line; the consistency checks; a file that isn't
a report; and the printed analysis, from text and (when reportlab is installed) from real PDF files.
Needs pypdf for the PDF tests; never touches data/.

    python tests/test_compubox.py            (add --quiet, or -k name)
"""

from __future__ import annotations
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path

import argparse
import importlib.util
import io
import re
import sys
import tempfile
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # so `analysis` and `api` can be imported

from analysis import compubox                                       # noqa: E402

VERBOSE = True


def say(text: str) -> None:
    if VERBOSE:
        print(f"  {text}")


def make_report(header: str, when: str, rows: dict[str, dict[str, list[tuple[int, int]]]],
                body: dict[str, tuple[int, int, int]] | None = None, wrap_after: int | None = None,
                scheduled: int | None = None, wrap_names: bool = False) -> str:
    """A report in CompuBox's text layout. rows: table name -> {'jab': [(l, t)...], 'power': [...]}; the total
    table is jab + power. body: name -> body landed (total, jab, power). wrap_after: split long rows there.
    scheduled: columns printed (rounds not fought show '-/-'). wrap_names: put each word of a two-word name on
    its own line in the final report (as CompuBox does for 'VALENZUELA JR')."""
    names = list(rows)
    fought = len(rows[names[0]]["jab"])
    n = scheduled or fought
    lines = [header, when]

    def cells(pairs):
        text = [f"{a}/{b}" for a, b in pairs] + ["-/-"] * (n - len(pairs))
        if wrap_after and len(text) > wrap_after:
            return " ".join(text[:wrap_after]) + "\n" + " ".join(text[wrap_after:])
        return " ".join(text)

    for title, kind in (("Total Punches Landed / Thrown", "total"), ("Jab Landed / Thrown", "jab"),
                        ("Power Punches Landed / Thrown", "power")):
        lines += [title, " ".join(str(r) for r in range(1, n + 1))]
        for name in names:
            pairs = ([(j[0] + p[0], j[1] + p[1]) for j, p in zip(rows[name]["jab"], rows[name]["power"])]
                     if kind == "total" else rows[name][kind])
            lines += [f"{name} {cells(pairs)}", " ".join([f"{100 * a / b:.1f}%" if b else "0%" for a, b in pairs]
                                                         + ["-"] * (n - len(pairs)))]
    lines += ["Final Punch Stat Report",
              "Total Punches (Body Landed) Total Jabs (Body Landed) Power Punches (Body Landed)"]
    for name in names:
        jab = tuple(map(sum, zip(*rows[name]["jab"])))
        power = tuple(map(sum, zip(*rows[name]["power"])))
        b_total, b_jab, b_power = (body or {}).get(name, (0, 0, 0))
        label = "\n".join(name.split()) if wrap_names else name
        lines += [f"{label}\n{jab[0] + power[0]} ({b_total})/{jab[1] + power[1]} {jab[0]} ({b_jab})/{jab[1]} "
                  f"{power[0]} ({b_power})/{power[1]}" if wrap_names else
                  f"{label} {jab[0] + power[0]} ({b_total})/{jab[1] + power[1]} {jab[0]} ({b_jab})/{jab[1]} "
                  f"{power[0]} ({b_power})/{power[1]}", "25% 15% 30%"]
    lines += ["Inside The Numbers", "Made-up commentary.", "Powered by TCPDF (www.tcpdf.org)"]
    return "\n".join(lines)


STOPPAGE = make_report(
    "ALEX STONE TKO 4 BEN RIVERS", "06/13/26 - TESTVILLE",
    {"STONE": {"jab": [(3, 15), (4, 16), (5, 14), (1, 3)], "power": [(6, 12), (7, 15), (9, 18), (4, 6)]},
     "RIVERS": {"jab": [(2, 12), (2, 10), (1, 9), (0, 2)], "power": [(3, 10), (4, 11), (2, 8), (0, 1)]}},
    body={"STONE": (8, 1, 7), "RIVERS": (3, 0, 3)},
)
DRAW = make_report(
    "CARL DUNN D 3 EVAN FROST", "01/02/26 - SOMEWHERE",
    {"DUNN": {"jab": [(5, 20), (5, 20), (5, 20)], "power": [(5, 10), (5, 10), (5, 10)]},
     "FROST": {"jab": [(4, 18), (4, 18), (4, 18)], "power": [(6, 12), (6, 12), (6, 12)]}},
)
SECOND_WINS = make_report(   # the winner is the second fighter in the tables
    "GARY HALL UD 12 IAN JONES", "11/21/25 - ARENA CITY",
    {"JONES": {"jab": [(2, 10)] * 12, "power": [(3, 10)] * 12},
     "HALL": {"jab": [(4, 12)] * 12, "power": [(5, 11)] * 12}},
    wrap_after=7,
)


EARLY_STOPPAGE = make_report(   # stopped in round 3 of 12: nine '-/-' columns; a two-word name wrapped
    "KARL LANE KO 3 MARK NOON JR", "12/05/26 - GLENDALE, AZ",
    {"LANE": {"jab": [(2, 20), (7, 25), (2, 7)], "power": [(7, 18), (12, 26), (17, 38)]},
     "NOON JR": {"jab": [(2, 18), (3, 19), (2, 13)], "power": [(10, 35), (7, 30), (7, 21)]}},
    body={"LANE": (18, 2, 16), "NOON JR": (17, 1, 16)}, scheduled=12, wrap_names=True,
)


# --------------------------------------------------------------------------- #
def test_early_stoppage_with_unfought_rounds_and_a_wrapped_name():
    """'-/-' marks scheduled rounds never fought; 'NOON' / 'JR' on separate lines is one fighter."""
    fight = compubox.parse_report(EARLY_STOPPAGE, "lane.pdf")
    say(f"{fight.label()}: fought {fight.rounds} of {fight.scheduled_rounds}; problems {fight.problems}")
    assert [c.name for c in fight.corners] == ["LANE", "NOON JR"] and fight.winner == 0
    assert (fight.rounds, fight.scheduled_rounds) == (3, 12) and fight.problems == []
    noon = fight.corners[1]
    assert noon.rounds["power"] == [(10, 35), (7, 30), (7, 21)]
    assert noon.totals("total") == (31, 136) and noon.body_landed == {"total": 17, "jab": 1, "power": 16}
    assert all(r["scheduled_rounds"] == 12 for r in compubox.fighter_rounds([fight]))
    late = EARLY_STOPPAGE.replace("LANE 9/38 19/51 19/45 -/- -/-", "LANE 9/38 19/51 19/45 -/- 5/9", 1)
    assert any("after a round marked '-/-'" in p for p in compubox.parse_report(late, "x.pdf").problems)


def test_final_report_without_a_body_count():
    """Nothing landed: CompuBox prints '0/4' rather than '0 (0)/4' in the final report."""
    text = EARLY_STOPPAGE.replace("NOON\nJR\n31 (17)/136 7 (1)/50", "NOON\nJR\n31 (17)/136 7/50", 1)
    assert "7/50 24" in text
    fight = compubox.parse_report(text, "lane.pdf")
    assert fight.problems == [], fight.problems
    assert fight.corners[1].final["jab"] == (7, 50) and fight.corners[1].body_landed["jab"] == 0


def test_wrapped_name_in_the_round_tables():
    text = EARLY_STOPPAGE.replace("NOON JR 12/53", "NOON\nJR\n12/53", 1)       # the total table's row
    fight = compubox.parse_report(text, "lane.pdf")
    assert [c.name for c in fight.corners] == ["LANE", "NOON JR"] and fight.problems == [], fight.problems


def test_parse_a_stoppage():
    fight = compubox.parse_report(STOPPAGE, "stone.pdf")
    say(f"{fight.label()}  {fight.method} {fight.end_round}  {fight.fight_date}  {fight.place}  problems={fight.problems}")
    assert (fight.first_name, fight.second_name, fight.method, fight.end_round) == ("ALEX STONE", "BEN RIVERS", "TKO", 4)
    assert fight.fight_date == date(2026, 6, 13) and fight.place == "Testville"      # MM/DD/YY
    assert [c.name for c in fight.corners] == ["STONE", "RIVERS"] and fight.winner == 0 and fight.stopped
    stone = fight.corners[0]
    assert stone.rounds["total"][0] == (9, 27) and stone.totals("total") == (39, 99)
    assert stone.totals("jab") == (13, 48) and stone.totals("power") == (26, 51)
    assert stone.body_landed == {"total": 8, "jab": 1, "power": 7}
    assert fight.rounds == 4 and fight.problems == []


def test_draw_has_no_winner():
    fight = compubox.parse_report(DRAW, "draw.pdf")
    assert fight.method == "D" and fight.winner is None and fight.problems == []
    assert fight.label() == "Dunn vs Frost"


def test_winner_named_second_in_the_tables_and_wrapped_rows():
    fight = compubox.parse_report(SECOND_WINS, "hall.pdf")
    say(f"{fight.label()}; rounds {fight.rounds}; problems {fight.problems}")
    assert [c.name for c in fight.corners] == ["JONES", "HALL"] and fight.winner == 1
    assert fight.rounds == 12 and len(fight.corners[1].rounds["jab"]) == 12   # rows wrapped after 7 cells
    assert fight.problems == []


def test_checks_report_inconsistencies():
    broken = STOPPAGE.replace("STONE 9/27", "STONE 10/27", 1)             # total R1 isn't jab + power any more
    broken = broken.replace("ALEX STONE TKO 4", "ALEX STONE TKO 5")       # and the result's round disagrees
    fight = compubox.parse_report(broken, "broken.pdf")
    for p in fight.problems:
        say(p)
    assert any("R1" in p and "not jabs + power" in p for p in fight.problems)
    assert any("final total" in p for p in fight.problems)
    assert any("round 5" in p for p in fight.problems)
    unknown = compubox.parse_report(STOPPAGE.replace("ALEX STONE TKO 4 BEN RIVERS", "SOMEONE ELSE TKO 4 NOBODY"), "x.pdf")
    assert unknown.winner is None and any("winner unknown" in p for p in unknown.problems)


def test_not_a_report():
    try:
        compubox.parse_report("Hello\nThis is a menu, not a fight.", "menu.pdf")
    except ValueError as exc:
        say(f"refused: {exc}")
    else:
        raise AssertionError("a non-report was accepted")


def test_fighter_rounds_rows():
    rows = compubox.fighter_rounds([compubox.parse_report(STOPPAGE, "s.pdf")])
    assert len(rows) == 8
    last = [r for r in rows if r["fighter"] == "STONE" and r["round"] == 4][0]
    assert last["stopped_round"] and last["won"] is True and last["power_landed"] == 4 and last["total_thrown"] == 9


def test_analysis_prints_from_text():
    fights = [compubox.parse_report(t, n) for t, n in ((STOPPAGE, "s.pdf"), (DRAW, "d.pdf"), (SECOND_WINS, "h.pdf"))]
    out = io.StringIO()
    with redirect_stdout(out):
        compubox._fights_table(fights)
        compubox._output_and_accuracy(fights)
        compubox._winners_vs_losers(fights)
        compubox._by_round(fights)
    text = out.getvalue()
    if VERBOSE:
        print(text)
    rows = {line.split()[1]: line for line in text.splitlines()
            if re.match(r"  \d{4}-\d\d-\d\d ", line)}                                     # first name -> table row
    assert "Stone def.  Rivers" in rows["Stone"] and " TKO " in rows["Stone"] and " 4/ 4 " in rows["Stone"]
    assert "Hall  def.  Jones" in rows["Hall"] and " UD " in rows["Hall"] and "12/12" in rows["Hall"]
    assert "Dunn  drew. Frost" in rows["Dunn"] and " 3/ 3 " in rows["Dunn"]                 # a draw: report order
    assert list(rows) == ["Hall", "Dunn", "Stone"]                                          # sorted by date
    assert "Scheduled rounds" in text
    distribution = [line.split("|")[0].strip() for line in text.splitlines() if " rounds |" in line]
    assert distribution == ["3 rounds", "4 rounds", "12 rounds"], distribution                # shortest first
    assert "Bouts ended by KO / TKO: 1 of 3 (33.3%)" in text
    assert "6 fighter-fights" in text and "2 fights with a winner" in text
    assert "R12" in text and "R4" in text                                 # R4: the 12-round fight's, not Stone's partial


def _write_pdf(path: Path, text: str) -> None:
    from reportlab.pdfgen import canvas
    page = canvas.Canvas(str(path))
    y = 800
    for line in text.splitlines():
        page.drawString(30, y, line)
        y -= 14
    page.save()


def test_reads_pdf_files_and_skips_bad_ones():
    if importlib.util.find_spec("reportlab") is None or importlib.util.find_spec("pypdf") is None:
        say("skipped: needs reportlab (to make test PDFs) and pypdf")
        return
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        _write_pdf(folder / "STORIV06132026.pdf", STOPPAGE)
        _write_pdf(folder / "DUNFRO01022026.pdf", DRAW)
        _write_pdf(folder / "menu.pdf", "Not a fight report")
        (folder / "broken.pdf").write_bytes(b"%PDF-1.4 this is not really a pdf")
        fights, failed = compubox.load_fights(folder)
        say(f"read {[f.file for f in fights]}; failed {[n for n, _ in failed]}")
        assert [f.file for f in fights] == ["DUNFRO01022026.pdf", "STORIV06132026.pdf"]   # oldest first
        assert sorted(n for n, _ in failed) == ["broken.pdf", "menu.pdf"]
        out = io.StringIO()
        with redirect_stdout(out):
            compubox.run(None, folder)
        assert "4 PDF(s)" in out.getvalue() and "2 read, 2 not" in out.getvalue()  and "Rivers" in out.getvalue()


def test_missing_folder():
    out = io.StringIO()
    with redirect_stdout(out):
        compubox.run(None, Path(tempfile.gettempdir()) / "no-such-compubox-folder")
    assert "No folder" in out.getvalue()


# --------------------------------------------------------------------------- #
def main() -> int:
    global VERBOSE
    parser = argparse.ArgumentParser(description="Tests for the CompuBox reader")
    parser.add_argument("-k", dest="pattern", default="", help="only run tests whose name contains this text")
    parser.add_argument("--quiet", action="store_true", help="don't print details")
    args = parser.parse_args()
    VERBOSE = not args.quiet
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_") and callable(f) and args.pattern in n]
    failures = []
    for name, test in tests:
        print(f"\n{name}")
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
