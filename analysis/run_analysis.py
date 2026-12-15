"""Master analysis script: runs the selected sub-analyses and prints the results to the terminal.

Pick what to run by commenting lines in or out of ANALYSES. Run it from main.py (swap run_application for
run_analysis there) or directly:

    python -m analysis.run_analysis
    python main.py > report.txt          (save the report instead of printing it)

The database is opened read-only, so an analysis can never change your data.
"""

from __future__ import annotations
from pathlib import Path

import sys
import traceback

from analysis import fighters, lineage, prefight, rankings, results
from analysis.common import connect, in_game_date

ANALYSES = [
    ("Fighters signed",       fighters.run),
    ("Bout results",          results.run),
    ("Rankings and fighters", rankings.run),
    ("Pre-fight data",        prefight.run),
    ("Championship lineage",  lineage.run),
]


def run_analysis(db_path: Path | str | None = None) -> int:
    """Run every analysis in ANALYSES; returns 0, or 1 if the database can't be read or an analysis failed."""
    try:
        conn = connect(db_path)
    except (FileNotFoundError, RuntimeError) as exc:
        print(f"Cannot run the analysis: {exc}")
        return 1
    if hasattr(sys.stdout, "reconfigure"):   # accented names never crash a report saved with `> report.txt`
        sys.stdout.reconfigure(errors="replace")
    failed = []
    with conn:
        print(f"Prizefighters 2 Promoter Tracker - analysis (in-game date {in_game_date(conn):%d %b %Y})")
        for name, analysis in ANALYSES:
            try:
                analysis(conn)
            except Exception:   # one broken analysis should not hide the others
                failed.append(name)
                print(f"\n!! {name} failed:")
                traceback.print_exc(file=sys.stdout)
    conn.close()
    print()
    print("Done." if not failed else f"Done, but these failed: {', '.join(failed)}.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(run_analysis())
