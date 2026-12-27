"""Save CompuBox stats pages (compuboxdata.com/stats/<id>) for the CompuBox analysis.

compuboxdata.com no longer publishes PDF reports: each bout is an HTML page whose numbers are drawn by
JavaScript after it loads, so a plain download gets no statistics. This opens each page in a real (headless)
browser, waits for it to finish loading, and keeps three things per bout in
data/real-world-data/compubox/pages/<id>/:

    page.html       the page as drawn (after JavaScript ran)
    page.txt        its visible text
    responses.json  every JSON response the page loaded (often the cleanest copy of the numbers)

Saving the raw page first and parsing it later means a parsing mistake never needs a second download, and a
bout already saved is skipped. Pages are fetched one at a time with a pause in between (`PAUSE_SECONDS`):
be gentle with the site, and check its terms of use.

Needs Playwright (once: `pip install playwright` then `playwright install chromium`).

    python -m analysis.compubox_fetch https://beta.compuboxdata.com/stats/17129 ...
    python -m analysis.compubox_fetch --file urls.txt          (one URL or stats id per line; # = comment)
"""

from __future__ import annotations
from datetime import datetime
from pathlib import Path

import argparse
import json
import re
import sys
import time

from api import database

PAGES_DIR = database.DATA_DIR / "real-world-data" / "compubox" / "pages"
BASE_URL = "https://beta.compuboxdata.com/stats/"
PAUSE_SECONDS = 5           # between pages
TIMEOUT_MS = 30_000         # per page load
SETTLE_MS = 2_000           # extra wait after the network goes quiet, for late drawing
_STATS_ID = re.compile(r"(?:/stats/)?(\d+)/?$")


def stats_id(text: str) -> str | None:
    """'https://beta.compuboxdata.com/stats/17129' or '17129' -> '17129'; None if neither."""
    match = _STATS_ID.search(text.strip().split("?")[0].split("#")[0])
    return match.group(1) if match else None


def read_targets(urls: list[str], file: str | None) -> tuple[list[str], list[str]]:
    """The stats ids to fetch, in order and without repeats, and the lines that weren't a URL or id."""
    lines = list(urls)
    if file:
        lines += [line.split("#")[0].strip() for line in Path(file).read_text(encoding="utf-8").splitlines()]
    ids, bad = [], []
    for line in filter(None, (line.strip() for line in lines)):
        found = stats_id(line)
        if found is None:
            bad.append(line)
        elif found not in ids:
            ids.append(found)
    return ids, bad


def fetch(ids: list[str], out_dir: Path = PAGES_DIR, refetch: bool = False) -> None:
    from playwright.sync_api import sync_playwright   # imported here so --help works without Playwright

    out_dir.mkdir(parents=True, exist_ok=True)
    todo = [i for i in ids if refetch or not (out_dir / i / "page.html").exists()]
    print(f"{len(ids)} bout(s), {len(ids) - len(todo)} already saved, {len(todo)} to fetch -> {out_dir}")
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            for n, bout in enumerate(todo, start=1):
                if n > 1:
                    time.sleep(PAUSE_SECONDS)
                try:
                    _save_one(browser, bout, out_dir / bout)
                    print(f"  [{n}/{len(todo)}] {bout}: saved")
                except Exception as exc:   # one bad page must not stop the rest
                    print(f"  [{n}/{len(todo)}] {bout}: FAILED ({type(exc).__name__}: {exc})")
        finally:
            browser.close()


def _save_one(browser, bout: str, folder: Path) -> None:
    page = browser.new_page()
    responses: list[dict] = []

    def keep_json(response) -> None:
        if "json" in (response.headers.get("content-type") or ""):
            try:
                responses.append({"url": response.url, "status": response.status, "body": response.json()})
            except Exception:   # not valid JSON after all, or the body is gone
                pass

    page.on("response", keep_json)
    try:
        url = BASE_URL + bout
        reply = page.goto(url, wait_until="networkidle", timeout=TIMEOUT_MS)
        if reply is not None and reply.status >= 400:
            raise RuntimeError(f"HTTP {reply.status}")
        page.wait_for_timeout(SETTLE_MS)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "page.html").write_text(page.content(), encoding="utf-8")
        (folder / "page.txt").write_text(page.inner_text("body"), encoding="utf-8")
        (folder / "responses.json").write_text(json.dumps(
            {"url": url, "saved": datetime.now().isoformat(timespec="seconds"), "responses": responses},
            indent=2, ensure_ascii=False), encoding="utf-8")
    finally:
        page.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Save CompuBox stats pages for the analysis")
    parser.add_argument("urls", nargs="*", help="stats page URLs or ids")
    parser.add_argument("--file", help="a text file with one URL or id per line")
    parser.add_argument("--refetch", action="store_true", help="download bouts that are already saved again")
    args = parser.parse_args()
    ids, bad = read_targets(args.urls, args.file)
    for line in bad:
        print(f"  skipped (not a stats URL or id): {line}")
    if not ids:
        parser.print_usage()
        return 1
    fetch(ids, refetch=args.refetch)
    return 0


if __name__ == "__main__":
    sys.exit(main())
