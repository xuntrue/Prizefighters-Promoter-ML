# Prizefighters 2 Promoter Tracker

A desktop program (Python, PySide6, SQLite) that logs and tracks everything about a boxing promotion in the mobile game **Prizefighters 2** ("Be the Promoter" mode): fighters, gyms, bouts, cards, rankings, championships and career statistics. The goal is a clean, history-keeping dataset for **data analysis and a machine-learning model that predicts bout outcomes** (a public GitHub portfolio project).

Repository folder name: `Prizefighters-Promoter-ML`. The author works on Windows.

> **How to use this file.** It is written to be pasted as the first message of a new conversation with an AI assistant. Read it all, then do what the user asks next. The detailed API reference is in `api/documentation.md`.

---

## 0. For the AI assistant: ground rules

1. **The UI never touches SQLite.** Tabs call `api/PrizeFighterAPI.py` (the facade) and nothing else from `api/`. Note the casing: the **file/module** is `PrizeFighterAPI` (capital F, so imports are `from api.PrizeFighterAPI import ...`) while the **class** inside it is `PrizefighterAPI`; Linux and macOS are case-sensitive, so keep both exactly as they are. Business rules live in the API; the UI re-validates only for friendlier messages and disabled buttons.
2. **History is kept.** Do not overwrite things that should be history (career statistics, rankings, contracts, retirements). Stamp new records with both the **in-game date** and the **real date**.
3. **Never make a destructive migration.** The user's real database already holds 104 fighters. Any schema change needs a version bump, a migration step, and a test of upgrading from the previous version *and* from version 1 (checklist in `api/documentation.md` section 11).
4. **State your assumptions, then build.** The user usually ends a request with "Does that make sense?" or "Any questions?". Answer briefly, list the assumptions you are making, build the feature, and ask at most one real question at the end. Prefer a small, concrete question about a rule over a long list.
5. **Test before you hand work over, and say what was and wasn't tested.** You cannot run the real PySide6 UI in a sandbox (no display). Test the API against a throwaway database, and the UI logic with the stand-in in `tests/fake_qt` (section 9). Be honest that appearance and spacing are untested and ask the user to try it.
6. **The user edits files locally.** They have changed their own copies (for example `schedule_bouts_tab.py` with their own TODO notes and a reordered form, the default weight class list, country sorting). Before changing a UI file, ask for their current version, or give a precise patch and say which functions changed. When you deliver whole files, list exactly which ones to replace; changes usually span several files (API + UI + `main_window.py`).
7. **Confirmation pop-ups for anything hard to undo**: Confirm/Cancel (Cancel is the default button) for significant changes; typing the exact name for the most destructive (retiring a fighter, deleting a weight class). Show every `ValueError` message from the API in a warning box.
8. **Deliver files** into the project's folder structure and present them. Keep replies short enough to read on a phone; use bullets for lists of rules.

---

## 1. The game and the project

In Prizefighters 2 the player is a **boxing promoter**. They sign fighters, decide matchups, assemble boxing cards (events), pick venues, and watch fighters rise through weight-class rankings and win championship belts. The game has its own calendar, its own rankings (computed by an Elo system inside the game) and its own career statistics.

This program is the player's **logbook**. They enter what happens in the game; the tracker enforces the game's rules, remembers history, and builds a dataset. A later step will use the collected pre-fight data to predict outcomes.

Key vocabulary: a **fighter** signs with the promotion; a **gym** trains and promotes fighters through separate **contracts**; a **division** is a weight class; a **belt** is a division's championship; a **bout** is one fight; a **card** is one Saturday's event of several bouts; a **P4P** (pound-for-pound) ranking ranks fighters regardless of weight.

---

## 2. Current state

**Working** (all in one tabbed window; tab order in the app): Add Fighters, Edit Fighters, Gyms, Schedule Bouts, Cards, Pre-fight Data, Results, Rankings, P4P Rankings, Settings.

| Area | Status |
|---|---|
| Signing fighters, editing, retiring, vacating belts | Done |
| Weight classes (user-defined), belts, championships rules | Done. A title bout's result crowns its winner (v20); belts also change by vacating/retiring. Every belt change is logged in `belt_history` with both dates (and the bout, when won or lost in the ring); no vacating on a Saturday |
| Gyms and fighter-gym contracts (sign in Gyms tab, terminate in Edit Fighters) | Done |
| In-game calendar (Mon/Fri/Sat only, 28-day months) and in-game date setting | Done: **Next day** button top right (checked), any date in Settings (unchecked) |
| Scheduling bouts, assembling cards (order, headline, slogan, venue choice) | Done |
| Arenas from `arenas.csv`; venue selection algorithm | Done (21 hand-checked tests) |
| Career statistics (append-only history) | Done; refreshed on the pre-fight tab |
| Fighting tendencies (append-only history, 9 values of 0-100) | Done; entered on the pre-fight tab |
| Skills: level, XP and signature traits (append-only history) | Done; entered on the pre-fight tab |
| Attributes: 5 physical + 6 punch ratings, 0.5-10.0 (append-only history) | Done; entered on the pre-fight tab |
| Monthly division rankings (top 10) and P4P ranking (top 15) | Done |
| Pre-fight data tab | Done: navigator, all five sections (Profile, Attributes, Skills, Tendencies, Career statistics) with indicators, Clear and Save (all sections of both fighters in one transaction). The bout does not yet move to `meta` after saving (section 12). |
| Pre-fight profile (tale of the tape, per bout; append-only) | Done: read from the database and saved with the pre-fight data |
| Bout -> pre-fight link (`bout_prefight`) | Done: every saved bout points at the exact rows it used per fighter (new or reused) |
| Recording fight **results** (the `completed` stage) | Done: SPECTATE / TOTAL / SIMULATED, scorecards, punch statistics, aftermath; records updated. **a title bout crowns its winner** (a defence or a draw leaves the champion) |
| **Analysis** (`analysis/`, printed to the terminal, read-only) | Done: fighters signed, bout results, rankings vs fighters, pre-fight data, championship lineage, and **real-world CompuBox punch statistics** (PDF reports and saved stats pages in `data/real-world-data/compubox/`). Chosen in `main.py` and `analysis/run_analysis.py` (section 3) |

**The user's real database** has 104 fighters signed in earlier versions. Their career statistics were deliberately not back-filled, and some of their dates may not be valid game dates (the calendar rules came later). The code tolerates both.

---

## 3. Environment and commands

- Python 3.10+ (the code uses `X | None` annotations; the user's tracebacks look like Python 3.13), PySide6, SQLite 3.24+ (upserts). Install PySide6 for the tracker (`pip install PySide6`), and pandas and pypdf for the analysis (`pip install pandas pypdf`; pandas for `analysis/formatter.distribution`, pypdf to read the CompuBox PDFs).
- Run the program from the project folder: `python main.py`. At the bottom of `main.py`, keep exactly one of the two lines: `sys.exit(run_application())` (the tracker, to record data) or `sys.exit(run_analysis())` (print the analysis).
- **Analysis:** `analysis/run_analysis.py` lists the sub-analyses in `ANALYSES`; comment out the ones you don't want. Also runnable as `python -m analysis.run_analysis`; save a report with `python main.py > report.txt`. It reads `data/prizefighters.db` **read-only** and refuses a database at another schema version (open the tracker once to upgrade it first); then only the analyses that don't need it (CompuBox) run. **CompuBox:** put the PDF reports downloaded from compuboxdata.com in `data/real-world-data/compubox/`; every one is read each run (a file that isn't a readable report is listed and skipped, inconsistent numbers are listed as warnings). The header's date is read as MM/DD/YY and the first name in the result line as the winner (no winner for a draw or no contest). A stoppage's unfought rounds (`-/-`) are left out but counted as scheduled (rounds show as fought/scheduled, e.g. 3/12), and a name CompuBox wraps over two lines (`VALENZUELA` / `JR`) is joined. **Stats pages** (compuboxdata.com stopped publishing PDFs): `python -m analysis.compubox_fetch <url or id> ...` (or `--file urls.txt`) saves each page in a headless browser to `compubox/pages/<id>/` (`page.html`, `page.txt`, `responses.json`; needs `pip install playwright` + `playwright install chromium`; 5 s between pages; already-saved bouts are skipped). The analysis reads the bout from the JSON in `page.html`'s `data-page` attribute (no tables scraped) into the same record a PDF gives: names as the surname (everything after the first name), winner from `winner_id`, rounds fought/scheduled, totals with body punches. A bout saved as both (the page's event name, e.g. `OVEZIM12242026`, equals a PDF's file name) is counted once, from the PDF. Pages need no pypdf.
- The `data/` folder (user-owned) holds `countries.csv`, `country_flags/<A2>.png`, `arenas.csv` and the generated `prizefighters.db`. Suggest `data/*.db` in `.gitignore`.
- Tests (no PySide6, no display, never touch `data/`):

```
python tests/test_arena_selector.py            # 21 venue-selector cases (--quiet, -k name)
python tests/test_tendencies.py                # 12 tendencies cases: indicator rules, saving, upgrades (--quiet, -k name)
python tests/test_skills.py                    # 10 skills cases: XP and trait rules, indicator, saving, DB checks, upgrades
python tests/test_attributes.py                # 8 attributes cases: half steps, indicator, saving, DB check, upgrades
python tests/test_profiles.py                  # 12 profile cases: what is read, latest ranking, saving per bout, upgrades
python tests/test_bout_prefight.py             # 9 cases: linking a bout to the rows used, reuse, re-saving, back-fill
python tests/test_results.py                   # 21 cases: card verdicts, the three modes, clock speed, every rule, records, upgrades
python tests/test_advance.py                   # 6 cases: what blocks the Next day button
python tests/test_post_bout.py                 # 12 cases: career statistics, tendencies and skills (XP) written after a bout
python tests/test_analysis.py                  # 13 cases: builds a small league, runs every analysis, read-only, empty DB, stance test vs scipy
python tests/test_belt_history.py              # 12 cases: belt history, no vacating on a Saturday, reigns, title bouts crowning, upgrades from v19, v18 and v1
python tests/test_medical_suspension.py        # 5 cases: KO/TKO losses suspend until day 28, edits, last bout only, flag + days
python tests/test_update_bout.py               # 7 cases: changing a scheduled bout (date, rounds, corners, title slot, rules)
python tests/test_head_to_head.py              # 2 cases: earlier meetings of two fighters (order, results, booked, edited, cancelled)
python tests/test_undo_result.py               # 7 cases: undo on fight night (tables, records, KO/draw, belt, refusals), no-punches and no-prize-money guards
python tests/test_compubox.py                  # 16 cases: CompuBox reports and stats pages (invented ones): parsing, early stoppages ('-/-'), wrapped names, draws, checks, bad files, a bout in both counted once
PYTHONPATH=tests/fake_qt python tests/ui_smoke_test.py       # builds and refreshes every tab with a fake Qt
# Windows PowerShell:  $env:PYTHONPATH = "tests/fake_qt"; python tests/ui_smoke_test.py
```
  Never leave `tests/fake_qt` on `PYTHONPATH` when running the real program.

---

## 4. Project structure

```
Prizefighters-Promoter-ML/
├── main.py                  entry point: run_application() (builds PrizefighterAPI, shows MainWindow) or run_analysis()
├── analysis/                read-only analysis printed to the terminal
│   ├── run_analysis.py      MASTER: ANALYSES lists the sub-analyses (comment lines out to skip them)
│   ├── common.py            read-only connection + version check, shared queries (completed bouts, punch totals,
│   │                        pre-fight sheets), small statistics (describe, "did the higher value win" edges)
│   ├── formatter.py         printing: title, subtitle, note, histogram (optional %), table, distribution (pandas)
│   ├── fighters.py, results.py, stance.py, rankings.py, prefight.py, lineage.py      one sub-analysis each, run(conn)
│   ├── compubox.py          real-world CompuBox PDFs and saved pages: parse + check (parse_report, parse_page, load_fights), fighter_rounds()
│   └── compubox_fetch.py    saves compuboxdata.com stats pages (headless browser) into compubox/pages/<id>/
│                            (one row per fighter per round, for comparing with the game later), and run()
├── README.md                this file
├── api/                     everything except windows
│   ├── documentation.md     API reference (read it before changing the API)
│   ├── PrizeFighterAPI.py   THE FACADE: the only module the UI imports
│   ├── database.py          paths, connections, full schema, migrations (SCHEMA_VERSION = 21), seeds
│   ├── game_calendar.py     pure calendar rules
│   ├── game_state.py        the current in-game date
│   ├── countries.py, arenas.py        CSV loading and syncing
│   ├── weight_classes.py, fighters.py, records.py, career_statistics.py, tendencies.py, skills.py, attributes.py, profiles.py, bout_prefight.py, results.py, post_bout.py, advance.py
│   ├── champions.py, bouts.py, cards.py
│   ├── rankings.py, p4p_rankings.py
│   └── gyms.py, contracts.py
├── ui/
│   ├── main_window.py       QMainWindow with a QTabWidget (1320x780); calls tab.refresh() when a tab is shown;
│   │                        the in-game date and the Next day button in the tab bar's top-right corner
│   │                        every tab sits in a QScrollArea (window.pages: name -> tab) so small screens scroll
│   ├── dialogs.py           TypeToConfirmDialog (type the name to confirm), confirm_warning (Confirm/Cancel)
│   ├── widgets.py           make_table, record_text, GameDatePicker (year/month/week/day -> valid game date),
│   │                        ColumnFilterBar (filter boxes that sit above, and follow, chosen table columns)
│   └── tabs/                add_fighters_tab, edit_fighters_tab, gyms_tab, schedule_bouts_tab, cards_tab,
│                            prefight_data_tab, results_tab, rankings_tab, p4p_rankings_tab, settings_tab
├── tests/                   helpers.py, test_analysis.py, test_arena_selector.py, test_tendencies.py, test_skills.py, test_attributes.py, test_profiles.py, test_bout_prefight.py, test_results.py, test_post_bout.py, test_advance.py, ui_smoke_test.py, fake_qt/PySide6/ (stand-in)
└── data/                    the user's files (not produced by the assistant)
```

---

## 5. Architecture and code conventions

- **Layers:** `ui/tabs` -> `api/PrizeFighterAPI` (facade) -> `api/<area>.py` modules -> `api/database.py` -> SQLite. Area modules take an open `sqlite3.Connection` first; only the facade opens connections (one transaction per call: commit on success, roll back on any exception) and reads "today" (the in-game date).
- **Facade layout:** methods are grouped under `# --- section ---` comments; inputs are frozen dataclasses (`NewFighter`, `FighterRecord`, `NewBout`, `CareerStatistics`, `NewGym`); outputs are plain dicts. `__all__` lists what the UI may import (constants and a few pure helpers too).
- **Errors:** a broken rule raises `ValueError` with a user-ready message; several problems are collected and joined with newlines. Single lookups return `None` when nothing is found.
- **Dates** are real `date` objects in Python and ISO `YYYY-MM-DD` text in SQLite and in returned dicts.
- **Analysis is the one reader below the facade:** `analysis/` queries SQLite directly (ad-hoc joins the facade has no reason to offer) but only through a **read-only** connection (`common.connect`, `mode=ro`), so it can never write. It reuses the API's constants (punch fields, tendency pairs, traits) instead of copying them. Each sub-analysis is `run(conn)`, prints with `analysis/formatter.py`, and says so when there is no data yet; one failing analysis doesn't stop the others.
- **Schema versioning:** `PRAGMA user_version`; the full schema (new databases) and `_migrate` (upgrades) share the same SQL constants so both give identical schemas.
- **UI patterns** used by every tab: left/right panels; `make_table` for read-only selectable tables; each tab has `refresh()` (called when shown, must not wipe work in progress); a status/message label that sits *outside* any disabled container so it stays readable; searchable editable combo boxes for long fighter lists; `blockSignals` while refilling widgets; `QMessageBox.warning` for API errors.
- **Style:** `from __future__ import annotations`, type hints, short module docstrings explaining the rules, comments for *why*.

---

## 6. The game rules the program models

### The calendar
Game months have exactly 4 weeks and only three days per week exist: **Monday, Friday, Saturday**. They map onto real dates by anchoring on Mondays: the first four Mondays of a real month are weeks 1-4 of that game month; Friday = Monday + 4, Saturday = Monday + 5 (a Saturday can land in the next real month and still belongs to the earlier game month); a real month's **fifth Monday and its Friday/Saturday are skipped**. The in-game date can only be set to such valid dates. Details and helper functions: `api/documentation.md` section 4.

### Who does what, and when
- **Bouts only happen on Saturdays.** Bout **scheduling requests can only be made on a Monday or Friday**. **Rankings** are recorded on a Monday or Friday, once per game month. **Pre-fight data** is collected on the **Friday before** the bout.
- A bout moves through **four stages**: `scheduled` (two fighters matched) -> `evented` (placed on a card) -> `meta` (pre-fight data collected) -> `completed` (results recorded). `scheduled -> evented` (card) and `evented -> completed` (result) are implemented; `meta` is not set yet.

### Fighters
Signed with first/last name, optional nickname (placement Prefix/Middle/Suffix; shown in single quotes), hometown, country (A-2 code), birthdate, weight (100-400 lbs), reach (63-75 in), stance (Orthodox/Southpaw), style (In Fighter/Out Boxer/Brawler/Boxer Puncher) and a professional record (wins, KO wins, losses, draws; KO wins <= wins). The Add Fighters tab signs every fighter as a **debut fighter** (0-0-0) unless `ADD_RECORD = True` at the top of `ui/tabs/add_fighters_tab.py`; the API still accepts any valid record. Signing creates the record and an all-zero career statistics row. A fighter's weight class is derived from their weight at signing and kept; on edit it is re-derived only if the weight changes. Retiring (as of the in-game date) needs no pending bouts, vacates their belts and ends their gym contract; retired fighters stay in the database but are not offered anywhere and cannot be edited.

### Weight classes and championships
Defaults are the standard professional divisions from Minimumweight (105) to Heavyweight (no limit); the user edits them in Settings. Limits are inclusive; the minimum is derived (previous max + 1; floor 100). Names unique, maxima unique, at most one open-ended class. Each class has one belt (vacant at first). A bout can be for the title only if the belt is vacant or the champion is one of the two fighters, it is 12 rounds, and no other title bout is pending in that division. A champion may keep a belt after moving up a division; they lose it by vacating (or being stripped; not distinguished yet) or retiring. **No belt is vacated on a Saturday** (Vacate, retiring a champion and `set_champion(None)` are refused then; a title changing hands is fine). Every change is logged in **`belt_history`** (CROWNED, or VACATED with a reason: VACATED / RETIRED / REPLACED / DIVISION_DELETED) with the in-game and real date; `get_reigns` turns it into reigns with their length. Champions from before version 19 got one back-filled CROWNED row marked `inferred`, dated from the rankings.

### Bouts and cards
Scheduling needs: same division (the stored class), active fighters, a red and a blue corner (red-corner bias is real, so the corner is recorded), a future Saturday, rounds in {3,4,6,8,10,12}, and **one bout at a time**: a fighter with a bout that isn't completed (scheduled, on a card or awaiting its result) can't be booked again until it is completed or cancelled. A card is one per Saturday, with categories MAIN (exactly 1), COMAIN (0 or 1), UNDERCARD, PRELIMINARY in that running order, an auto headline (`Red last vs Blue last`, plus 2, 3... if the pair has met before), an optional slogan ("Rumble in the Jungle") and a venue. **Venue choice** offers up to five arenas: fan base = latest `total_fans` of the MAIN and CO-MAIN fighters; only arenas that can be sold out (capacity <= fans); closest to the fan base first; with one arena in the red fighter's country, one in the blue fighter's country and one in the US where possible; if none can be sold out (including fans = 0) the five smallest arenas. Saving a card asks the user to confirm the order and labels.

### Career statistics
Eight numbers per fighter (`punches_thrown, punches_landed, punches_taken, knockdowns, times_knocked_down, titles_won, titles_defended, total_fans`), stored as an **append-only history**: a new snapshot each time any value changes. All >= 0 and `punches_landed <= punches_thrown`. Cumulative totals may never decrease **except `total_fans`**.

### Tendencies
How a fighter tends to fight, as nine whole numbers from 0 to 100, each between two labels (**0 = pure A, 100 = pure B**, 50 = no preference): Body/Head, Single Punches/Combinations, Speed/Power, Inside/Outside, Block/Dodge, and Counter/Aggressive and Cautious/Reckless **twice**, for the first half and the second half of a bout (the game lets a fighter change approach after half time). Stored as an **append-only history** like career statistics: each save adds a full snapshot with the in-game and real dates. On the pre-fight tab the form loads the newest snapshot from the last in-game year (indicator **amber**); with none, every value starts at 50 (**red**); it turns **green** once the values differ from what was loaded.

### Skills
- **Experience:** level 0 (a debut fighter) to 10. XP is the progress *within* the level, 0 to `max_xp_for_level(level) = 100 x (level + 1)` (100 at level 0, 1000 at level 9; a full bar not yet levelled up is allowed). At **level 10** the bar does not reset: XP is fixed at **1000/1000**.
- **Signature traits:** four groups, at most one trait from each; a group can only be filled if the previous one is (no gaps). Group 1: Agile, Extra Padding, Heart, Invigorate, Rage, Recovery, Thick Skin, Warmed Up. Group 2: Body Blows, Combo Puncher, Counter Puncher, Evasive, Hard Core, Iron Jaw. Group 3: Breathing, Exhaust, Fan Favorite, Iron Fists, Show Stopper, Wolverine. Group 4: Rapid Jabs, Liver Shot, Powerful Hooks, Weaving Uppercut.
- Each trait has its own **level 1-5** and **XP 0-10** (the same bar at every level); at trait **level 5** the bar stays full at **10/10**.
- Append-only history like tendencies; the defaults are the minimums (level 0, 0 XP, no traits); same red/amber/green rules.

### Attributes
How physically fit a fighter is before a bout: **Strength, Speed, Stamina, Endurance, Chin** (physical) and **Jab, Cross, Lead Hook, Rear Hook, Lead Uppercut, Rear Uppercut** (punches), each **0.5 to 10.0 in steps of 0.5**. Append-only history, stored as REAL (halves are exact). No record from the last in-game year: every value starts at 0.5. Same red/amber/green rules. No floor: attributes may drop.

### Pre-fight profile (tale of the tape)
Nothing is typed: for each fighter of the bout the tracker reads the **record** (shown `W-L[-D], N KO`, wins green, losses red, draws blue and only if any; `debut` in light blue for 0-0-0), **weight** (lbs), **reach** (in), **age** at the in-game date (stored in **months**, shown as years and months) and **rank** in the bout division's **latest monthly ranking** (`CHAMPION` in gold if that snapshot's champion, `#n` if ranked, `-` and NULL if not). Belts change hands at most once a month, so the latest snapshot is trusted. These are saved per bout and fighter (append-only) with the pre-fight data, so the dataset keeps what was true before that bout. Indicator: green (will be saved), amber (already saved for this bout and unchanged), red (no professional record).

### Which pre-fight data a bout used
Career statistics, tendencies, skills and attributes belong to the **fighter** and are reused from bout to bout while recent: re-entering unchanged data for every fight would be tedious, so an unchanged (amber) section writes nothing. To still map every bout to exactly one set of pre-fight data, each save writes one **`bout_prefight`** row per bout and fighter pointing at the exact row of each section used, whether just written (green) or reused (amber), plus the bout's profile row. Saving the bout again updates that row; the rows it pointed at before stay as history. For analysis, join on `bout_id` (`get_bout_prefight`).

### Results
- Recorded **only on the day of the event** (in-game date = card date), for bouts on a card that have no result yet. One result per bout. **Undo result** (bottom row, fight night only, asks first) takes back exactly what saving added: the result, scorecards, punch statistics and aftermath, the win/loss/draw (and KO win) on both records, the career statistics, tendencies and skills rows dated fight night, and a belt change made by the bout (the previous holder, or a vacant belt, is restored, and its belt history rows go). The bout goes back on its card to record again. After fight night it is refused, because later days may depend on it.
- **Recording mode:** **SPECTATE** (watched: per-round scorecards and punch statistics + aftermath), **TOTAL** (watched: totals only + aftermath), **SIMULATED** (game simulation: result only).
- **Result:** winner by **UD, SD, MD, KO, TKO**, or a **draw**, which is always a decision of a kind: **UD** (unanimous draw: all cards even), **SD** (split draw: one card each way, one even) or **MD** (majority draw: two even, one card for a fighter); stored as `method = 'DRAW'` plus `draw_type`, required in every mode. KO/TKO: the round it ended in and (not SIMULATED) the stoppage time `0'00"00` (minutes'seconds"hundredths, within a 3-minute round; stored in hundredths). TKO may give a reason: 3 knockdown rule, referee stoppage, doctor stoppage.
- **Scorecards:** 3 judges, 10-point must (each round 0-10, one fighter scores 10). Only **completed** rounds: all for a decision, rounds 1..N-1 for a stoppage in round N (none for round 1). For decisions the cards must agree: UD 3-0, SD 2-1, MD 2-0 with one even, and for draws the kind of draw above. Stoppages don't need to agree. **Knockdowns decide a scored round** (SPECTATE): if one fighter went down n more times than the other in a round, every judge must score it 10-8 (n = 1) or 10-7 (n = 2) to the other fighter; equal numbers cancel out. The stopped round of a KO/TKO isn't scored, so it isn't checked, and TOTAL mode can't be checked round by round.
- **Punch statistics:** per fighter, every round reached (the stoppage round too): landed and thrown for jab, cross, lead hook, rear hook, lead uppercut, rear uppercut, head, body, counter (landed <= thrown, per round), and times **knocked down**. Every punch has one type and one target, so per round (or in the totals) **jab + cross + lead hook + rear hook + lead uppercut + rear uppercut = head + body**, for landed and for thrown; counter is in neither sum. The 3 knockdown rule needs the loser down 3+ times in the final round.
- **Clock time** (far right of the mode row; SPECTATE/TOTAL only, greyed out for SIMULATED): the game clock the bout was played at, **Double** (the game's default: a round shows 1:00 but lasts 30 real seconds) or **Normal** (60 seconds). Saved with the result (`bout_results.clock_speed`; none for SIMULATED). Results saved before version 21 were all played at Double and were marked so by the upgrade. The analysis splits punch output by clock speed and compares punches per real minute.
- **Empty-entry guards** (SPECTATE/TOTAL): a bout with **no punches thrown** (head + body thrown = 0 over every row) is refused, and so is a fighter with **0 prize money**. Both mean the page wasn't typed in.
- **Aftermath:** per fighter: prize money 1-1000 (0 is refused, see above), fans (the fighter's **new total** fan count, not the gain) and XP gained (>= 0), change of the five whole-bout tendencies (any whole number, default 0).
- **After saving (SPECTATE/TOTAL):** new career statistics, tendencies and **skills** records per fighter, each built on the fighter's newest record of that kind, **but only if it is current**: after an earlier recorded bout it must be dated from that bout up to the day before this one (a record the Friday pre-fight save reused unchanged counts as confirmed then); a fighter with no earlier recorded bout (debut, or signed before results were tracked) always gets them (a true debut with no record starts from zero; tendencies need a record). Skills get the XP gained: a full bar is allowed, XP past it levels the fighter up and carries over (level 2 with 50 XP + 300 -> level 3 with 50), level 10 stays at 1000/1000, traits are unchanged. Tendencies and skills are written even when nothing changed, so the next bout finds a current record. The save message lists what was written or skipped, and why.
- **Saving** updates both professional records (win + KO win for KO/TKO, loss, or a draw each) and completes the bout, in one transaction.
- **After the bout** (SPECTATE/TOTAL only), in the same transaction, each fighter gets a new **career statistics** record: thrown/landed + head + body, taken + the opponent's head + body landed, knockdowns + the opponent's knockdowns, times knocked down + his own, titles (title bouts, by the belt holder at the time: champion wins = defended + 1, challenger or vacant-belt winner = won + 1, draw = nothing), total fans = the aftermath's new total. And a new **tendencies** record: the five whole-bout tendencies + the aftermath changes, kept within 0-100 (no change, no new record). Only when the bout's pre-fight data was saved on the **Friday before** and the row confirmed then (written that day, or reused because unchanged) is still the fighter's newest; otherwise that update is skipped and the status line says why.

### Moving through the calendar
The **Next day** button (top right of the window) moves one game date (Mon -> Fri -> Sat -> next Monday) only when today's work is done:
- **Rankings:** on a Monday or Friday of a game month whose rankings aren't recorded, every division with at least one rankable fighter, and the P4P list, must be recorded (in practice: on week 1's Monday);
- **Pre-fight data:** on the Friday before a card, every bout on it needs its pre-fight data saved;
- **Results:** on the Saturday of a card, every bout on it needs a result.
Otherwise the button shows "Next day (n to do)" (the tooltip lists them) and clicking it lists them and offers to open the first one's tab. Settings can still set any date (time skips) without checks.

### Rankings
Per division, once per game month: the top 10 fighters (best first), restricted to active fighters whose **current weight is within the division's limits**. A snapshot freezes each fighter's record, the belts they held (a lower-division champion can appear in a higher division and keep his belt) and the division's champion. History survives a division being deleted. The workflow is "copy last month's list, edit, record". The **P4P** ranking is the same idea for the whole promotion: top 15, any active fighter, and each entry stores the division the fighter was in at the time.

### Gyms and contracts
Gyms have a name, country, one strength (Jab, Cross, Lead Hook, Rear Hook, Lead Uppercut, Rear Uppercut) and three 0-10 ratings (training coach, conditioning coach, fight promoter). The game's belief is that fighters with a gym do better; so far this is only recorded for analysis. A contract (fighter, gym, signed in-game + real date, expiration in-game date) is separate from signing with the promotion; one active contract per fighter; the fighter can terminate early (done in the Edit Fighters tab); expired and terminated contracts remain as history.

---

## 7. Data model at a glance

29 tables: `game_state`, `countries`, `weight_classes`, `fighters`, `records`, `champion`, `belt_history`, `bouts`, `career_statistics`, `rankings`, `ranking_entries`, `ranking_entry_belts`, `p4p_rankings`, `p4p_ranking_entries`, `p4p_entry_belts`, `arenas`, `cards`, `card_bouts`, `gyms`, `contracts`, `tendencies`, `skills`, `attributes`, `prefight_profiles`, `bout_prefight`, `bout_results`, `bout_scorecards`, `bout_punch_stats`, `bout_aftermath`. Columns, constraints, version history and the relationship diagram are in `api/documentation.md` section 7. Patterns: derived rather than stored (weight class minimum, contract status, "active"); snapshot tables copy names and numbers and have no foreign key to `weight_classes`; reference data from CSV files is upserted at startup and never deleted.

---

## 8. The UI, tab by tab

- **Add Fighters.** Left: the inputs (names, nickname + placement, hometown, country combo "A2 - Name" with flag icons sorted by code, birthday as month + day + year with a **Random day** button (day "—" means unset), weight, reach, stance, style; with `ADD_RECORD = True` also a record in a 2x2 grid whose KO box can never exceed wins, otherwise no record inputs and the fighter signs 0-0-0). Right: live preview (name, flag, hometown/country, age in years and months at the in-game date, weight class, reach, stance, style, record, shown `0-0-0 (0 KOs) — debut` when `ADD_RECORD` is off) and the **read-only** in-game date. "Sign fighter" lists every missing required field in one pop-up.
- **Edit Fighters.** Left: three live search boxes (ID, first name, last name) over a sortable table of **active** fighters. Right: the same fields for the chosen fighter; a module flag `EDIT_RECORD = True` controls whether the record fields are shown and written (meant to be switched off later). **Update fighter** shows a Confirm pop-up listing each change (old -> new, plus a weight class change). **Revert** reloads. **Retire fighter** asks to type the full name (mentions belts and contract that will end); for a champion on a Saturday it explains why it can't, before asking. **Vacate belt** (pick one if several; greyed out on a Saturday, with the reason as its tooltip) and **Terminate gym contract** use Confirm pop-ups. The header shows the fighter's belts and gym.
- **Gyms.** Left: gym table (with a "Fighters" count of active contracts) and a form to add/save/delete. Right: the selected gym's contracts (checkbox for past ones), and a form to sign a fighter (searchable picker of fighters without a contract; expiration chosen with the `GameDatePicker`, default one year ahead).
- **Schedule Bouts.** A banner says whether scheduling is open (Mon/Fri). Choose weight class, one of the next 26 Saturdays, rounds (default 10); the Championship checkbox sits above the corners with the reason it is or isn't allowed on the same row, right-aligned. Corner pickers list fighters A-Z by the name shown, with flags; fighters already booked are left out (not listed by name). Above the compare rows, a **Rating** of up to six gold stars from the fighter's latest attributes record (`star_rating`: the 11 attributes summed / 17.5, capped at 6; the last star is filled by the fraction reached, the exact figure in its tooltip; empty stars and "no attributes yet" without a record). Compare rows: **Weight** (right under the stars: the fighter's current weight; with **`SHOW_WEIGHT_GAP = True`** (top of the file, off by default) the heavier one also shows the gap in grey, e.g. `150 lbs (+3 lbs)`), **Age**, **Record** `W(KO)-L-D` (wins and KOs green, losses red, draws blue), **Rank** in the chosen division's latest ranking (`#n`, `-`, or **Champion** in gold) and **Gym**: the gym's flag and name from the fighter's active contract, plus its end date in grey when it ends within `GYM_ENDING_MONTHS` (3) of the in-game date, `-` without a contract. Under the pickers, a note says when both fighters have active contracts with the same gym; with **`GYM_POLICY = True`** (top of the file) it is red and **Schedule bout** is disabled (the reason in its tooltip), whatever the contracts' end dates (the pickers are not filtered). The API itself does not check gyms. The same note shows a **medical suspension** (a fighter stopped by KO/TKO in their last bout; grey before a date is chosen, red when the date is too soon, gone once the date is clear); while it is red, **Schedule bout** / **Save changes** is disabled with the reason in its tooltip, and the API refuses such a bout anyway (below). **Rematch:** when the two corners have met before (a recorded bout or one still booked; a cancelled bout is deleted, so it doesn't count; the bout being edited doesn't count itself), the note says so in amber, "Rematch: these two have met before, so this would be fight II" (III, IV, ...), then one line per earlier meeting: `I: 17 Nov 1990, Pérez won by MD` (a stoppage adds the round, a draw reads `draw (SD)`, a booked one `booked (no result yet)`). It is a warning only (`get_head_to_head`). Under them: each corner's **last `RECENT_BOUTS` (3) recorded bouts**, newest first: W (green) / L (red) / D, method with rounds lasted / scheduled (e.g. `KO 7/12`, `UD 6/6`, `MD 10/10` for a majority draw), opponent with flag, date. Only results recorded in the tracker count. Red and blue corner pickers sit **side by side** with stats rows below for comparing the two (weight, age, record, rank, gym). The Championship checkbox only enables when allowed (with the reason shown) and locks rounds to 12. A table lists the bouts not yet completed (soonest first); "Cancel selected bout" works for `scheduled` ones. **Edit selected bout** (a `scheduled` bout, on a Monday or Friday) loads it into the left form, titled "Edit bout #n": change the date, rounds, Championship or either corner (the division is locked), then **Save changes** (a Confirm pop-up lists old -> new) or **Discard changes**. The bout's own fighters stay pickable and its own title slot doesn't block it. **Swap corners** works in both modes. An edit overwrites the bout: scheduled bouts keep no change history (by choice). **Filters:** one box directly above each of the **Date** (dates that have bouts), **Weight class** (every division), **Title** (All/Yes/No) and **Status** (stages present) columns; they combine, survive a refresh, and **Show all** (next to the count) resets them. The count reads "Showing n of m bout(s)" while filtered.
- **Cards.** Left: date picker and that date's scheduled bouts (most rounds first, then bout id). Middle buttons: **Main ->**, **Co-main ->**, **Undercard ->**, **Preliminary ->**, **<- Remove**. Right: the card (running order, Move up/down within a category, swapping main/co-main by selecting an on-card bout and pressing the other slot), headline, slogan box, fan base summary, the five venue options with the reason for each, **Save card** (review pop-up) and **Delete card**. An existing card for a date loads for editing.
- **Pre-fight Data.** Top: bout navigator (only **tomorrow's** bouts that are on a card, i.e. it fills on the Friday before a card and is empty on any other day; in the card's running order, labelled Main/Co-main/Undercard/Prelim, with Previous/Next; changing bout resets the status line). Left/right: red and blue panels, each with five small tabs (Profile, Attributes, Skills, Tendencies, Career statistics). Bottom: ten indicators (5 per fighter), **Clear** and **Save**. All five tabs work:
  - **Profile** (read-only): Record, Age and Rank in large text, Weight and Reach as **disabled spin boxes** (they can be changed, but in Edit Fighters) (`ProfileView`), the ranking it came from underneath, and a note. Re-read every time the tab is shown.
  - **Attributes**: label | `QDoubleSpinBox` (0.5-10.0, step 0.5; a typed off-step value such as 7.3 snaps to the nearest half when editing finishes) | `AttributeBar` (ticks every 1.0; red below 4.0, amber 4.0-7.0, green 7.5-9.5, dark green at 10.0; no caption since the value is beside it). The five physical attributes, a gap, then the six punches.
  - **Skills**: Level and XP spin boxes with an XP bar (`XpBar`, which like `AttributeBar` is a hand-painted `TickBar`: filled, a tick every tenth, "250 / 400"; gold when full at the top level), then four trait rows: group combo ("(none)" first), Lv and XP spin boxes and a bar. XP's range follows the level; level 10 and trait level 5 lock their XP at full. A group is disabled until the previous one has a trait, and clearing a group clears the ones after it.
  - **Tendencies**: nine rows of `spin box | label A | slider | label B` (the spin box is for exact values; it and the slider always agree), the five whole-bout tendencies, then a spaced **First half** group and a **Second half** group (Counter/Aggressive, Cautious/Reckless), and a note saying what was loaded.
  - **Career statistics**: the eight numbers and a note.
  Save (enabled when no indicator is red) sends everything on the form for both fighters to `save_bout_prefight`, which writes the **green** sections, reuses the **amber** ones (no new row) and links the bout to the exact rows used, all in one transaction. The status line says what was written for each fighter.
- **Results.** Top: event picker (cards, newest first, "(today)" and how many bouts are left to record) and bout picker (running order, "[recorded]" once done) with Previous/Next; a banner says whether today is the event. Then three mode buttons, **SPECTATE / TOTAL / SIMULATED** (enabled only on the event day for a bout without a result; switching mode asks first). Pages: **Result** (result, method (for a decision draw: UD/SD/MD only), round, stoppage time with an input mask, TKO reason, and a note on which rounds the grids cover), **Scorecards** (rounds across, judges down as `Judge n Red-last` / `Judge n Blue-last`, row totals, a live verdict that turns red when the cards don't match a decision, plus a line naming any round whose scores don't match its knockdowns), **Punch statistics** (a sub-tab per fighter; one row per field, grouped as the six punch types, head/body, counter, knocked down; each round has two inputs, **L** then **T**, and knocked down one; row totals as `L / T`; a live warning for landed > thrown and for types that don't add up to head + body), **Aftermath** (two columns). Grids are created row by row so TAB goes left to right, top to bottom, and are rebuilt when the rounds change, keeping typed numbers. TOTAL shows one column; SIMULATED disables the three detail pages. **Save result** validates everything (all problems in one pop-up), asks for confirmation, saves, then moves to the next bout to record. **Clear** asks first. **Undo result** (left of Clear) is enabled only for a recorded bout on fight night; it asks first, then opens the bout to record again.
- **Rankings and P4P Rankings tables** show each fighter's **country flag** before the name and a **Chg** column after Rank (display only, never saved): ▲n green (up n places), ▼n red (down), NEW green (not in the previous ranking), - (same place). The working list compares with the ranking it was copied from (updates live while reordering); the history compares each month with that division's (or the P4P list's) previous recorded month.
- **Rankings.** Choose a division (shown with its weight range and "(recorded)" when done), start from last month's list (retired or out-of-range fighters dropped and named), Move up/down/Remove, add from a searchable picker limited to eligible fighters, **Record rankings**. The right side browses history (filter by division, including deleted divisions) and can delete a snapshot to redo that month.
- **P4P Rankings.** The same for the top 15 across all divisions, with a Division column that is saved with each entry.
- **Window corner.** The in-game date (tooltip: week and game day) and **Next day** ("Next day (n to do)" while something blocks it). Re-checked when a tab is shown, after advancing, and when Settings changes the date (`SettingsTab.on_date_changed`); after work on the same tab, clicking the button re-checks.
- **Settings.** In-game date via year/month/week/weekday pickers (only valid game dates) with a Confirm pop-up that warns about data gaps (and louder when going backwards). Weight classes: table of name, minimum, maximum; add/save/delete; deleting needs the class name typed and names the champion who will lose the belt.

---

## 9. Testing and its limits

- **API:** exercised with throwaway databases in a sandbox: rule violations, atomicity (a failed call changes nothing), and migrations (every schema change was tested from the previous version and from version 1, comparing the new tables' SQL with a fresh database's).
- **UI logic:** exercised by running the real tab code against `tests/fake_qt` (signals fire; labels, spin boxes, combos, tables and message boxes behave like Qt) with a real throwaway database. This found real bugs during development. **It cannot show what the windows look like.** Appearance and spacing have only ever been judged by the user running the real app; ask for screenshots or descriptions when layout matters.
- `tests/test_arena_selector.py` was also validated by breaking the selector on purpose in four ways and confirming the tests failed.
- The assistant's sandbox has no display, but `pip install PySide6-Essentials` works there, and tabs can be rendered offscreen (`QT_QPA_PLATFORM=offscreen`, then `window.grab().save(...)`) to check layout in a screenshot. This was first done for the five pre-fight tabs, including on a copy of the user's real database. Screenshots use Qt's default Linux style and fonts, so the user's Windows look still needs the real app.

---

## 10. Decisions and assumptions already made (so you don't re-ask)

- Gym strength "Read Hook" in the original request was taken as a typo for **"Rear Hook"**.
- **One card per Saturday**; saving again replaces it. Cards list a date's scheduled bouts with the **most rounds first**.
- "Can be sold out" means capacity **<=** the fan base (equal counts).
- A weight class that has ever had a fighter or bout cannot be deleted (fighters are never re-homed automatically).
- Division rankings can be recorded **any Monday or Friday** of a game month (not only week 1), once per division per month.
- Retiring a fighter requires cancelling their pending bouts first; it vacates belts (logged in `belt_history`; not on a Saturday) and ends their gym contract.
- A contract is active while the in-game date is before its expiration; one contract at a time; gym names are unique ignoring case.
- Career statistics: no back-fill for fighters signed earlier (no row = zeros). In the pre-fight tab, with no record in the last in-game year the form starts at 0 and turns **green once valid numbers are entered** (otherwise that fighter could never be saved); totals may not fall below the newest record of any age (except `total_fans`).
- Tendencies: a record older than an in-game year is ignored (values start at 50, as with no record), but its date is shown. "Changed" compares values, so moving a slider away and back is not a change. With no recent record the indicator stays red until a value differs from 50 (a fighter whose true tendencies are all exactly 50 can't be saved; deemed unrealistic). The 50 default lives only in the form, not in the table.
- Skills: XP may equal the bar's length (e.g. 400/400 at level 3) in case the game shows a full bar before levelling up. Trait names are in a database CHECK (like stances and styles), so if the game adds a trait the `skills` table needs a rebuild migration. A **debut fighter** really is level 0 / 0 XP / no traits, which is the unchanged default and therefore red: see open question 8.
- The pre-fight navigator lists only evented bouts on the day after the in-game date (the Friday before a card); other days it is empty and the banner says why. The filter is in the tab; `save_bout_prefight` itself does not check the day.
- Weight class ids are never reused if they appear in ranking history; history tables copy names.
- The bout status stays `evented` after a pre-fight save for now.
- Results: the decision rules for the cards, the 10-point must check, a 3-minute round, and the 3 knockdown rule meaning 3 knockdowns in the final round are the tracker's assumptions about the game. Draws are only decision draws, each with its kind (UD/SD/MD). Draws saved before version 18 got their kind from their cards on upgrade; a simulated one (no cards) has `draw_type` NULL. Rounds reached is stored for every result (the scheduled rounds for a decision).
- `bout_prefight` has one row per (bout, fighter), updated on a re-save, so a bout always maps to its latest pre-fight save. Pre-fight data saved with version 15 was linked by the upgrade to the newest row of each section recorded on or before its profile's in-game date (bouts missing a section were left unlinked).
- **Debut fighters** (record 0-0-0): their real skills are level 0, 0 XP, no traits, and their career statistics are all 0, so for them the unchanged Skills and Career statistics forms are **green** (and can be saved). Any win, loss or draw ends the exception.
- Profile: age is stored in completed **months** (`age_months`) at the in-game date of the save; the rank and champion come from the latest ranking snapshot of the **bout's** division (the snapshot's id is stored too), not from the live `champion` table. Saving again for the same bout adds a row only if something changed (e.g. the fighter got a month older); cancelling a bout deletes its profiles.

---

## 11. How the user likes to work

- Describes features in prose and bullet lists, often as a stream of related rules, usually ending with "Any questions?" / "Does that make sense?". Wants brief confirmation of understanding, then working code.
- Likes **skeleton-first** for big screens (layout only, then behaviour in later steps) and builds features in small increments.
- Values data quality: validation with clear messages, history kept, both dates stamped, nothing silently changed. Wants confirmation steps on risky actions.
- Wants tests that are independent of the main program (the `tests/` folder) and to *see the results* of test runs.
- Wants to keep editing the code himself, so keep files readable, comments explaining the rules, and say what changed.
- Career goal: data analyst / data science; the project doubles as a portfolio piece, so clean structure and documentation matter.

---

## 12. Open questions and roadmap

**Unanswered questions (ask again only if the work depends on them):**
1. ~~Should vacating a belt be logged?~~ Done in version 19 (`belt_history`). Still open: should "stripped" be told apart from "vacated"?
2. Should the Cards tab list scheduled bouts with the **fewest** rounds first instead?
3. Should division rankings also record each ranked fighter's home division (already done for P4P)?
4. Does the game offer fixed contract lengths (e.g. 1-5 years)? If so, replace the expiry pickers with a length choice.
5. Should deleting a weight class re-home its fighters into the class that now covers their weight, instead of being blocked?
6. *(Answered: all five pre-fight sections are defined and built.)*
7. Confirm: with no record from the last in-game year, the career statistics indicator goes green once valid numbers are entered (the current behaviour).
8. Should skills have a floor (level, XP or traits can't go backwards from the newest record)? (The debut-fighter part of this question is settled: see section 10.)
9. Should a successful pre-fight save move the bout `evented -> meta`? It would drop the bout from the pre-fight navigator and lock its card.
10. ~~What should a title bout's result do to the belt?~~ Done in version 20: the winner is crowned (any mode, SIMULATED too), a champion who wins keeps it, a draw changes nothing; title winners from before v20 were crowned by the upgrade.

**Next steps, roughly in order:**
1. Move the bout `evented -> meta` after a pre-fight save (question 9). New pre-fight sections, if any, go into `save_prefight_data` so a save stays one transaction.
2. **Title bouts and belts** (question 10): crown champions from title-bout results (`set_champion` exists but is unused), keep title lineage. Then: a view of recorded results. (Undo on fight night now exists; correcting a result after fight night does not.) (Career statistics and tendencies are now written after each bout: see Results.)
3. A retired-fighters view and a way to reinstate (`reinstate_fighter` exists, no UI; it does not give belts back). A belt-history view in the UI (the API has `get_belt_history` / `get_reigns`; `analysis/lineage.py` already uses it).
4. More analysis as data grows (`analysis/stance.py` tests whether southpaws win more: an **exact one-sided binomial test** on the decided orthodox-vs-southpaw bouts, H0 p = 0.5 vs H1 p > 0.5, with a Wilson 95% interval, the bouts needed to detect a 55%/60% edge, and an ability check comparing the two sides' attribute totals; pure Python, no scipy; the "edge" tables in `analysis/prefight.py` are a first look at model features), then the outcome-prediction model. Once results crown champions (step 2), `analysis/lineage.py` can drop its inference.

---

## 13. Gotchas

- The 104 existing fighters: their in-game dates may not be valid game dates, and they have no career statistics rows. The saved in-game date itself may be invalid; Settings flags it and offers the next valid one.
- `set_champion`, `reinstate_fighter` and `create_record`/`delete_record` exist in the API but have no UI. `advance_in_game_date` is the Next day button and refuses while something is due; `set_in_game_date` (Settings) never checks.
- SQLite: foreign keys are only enforced because each connection runs `PRAGMA foreign_keys = ON`; `ALTER TABLE` cannot add a table-level CHECK (rebuild the table, as migration 6 does); `INTEGER PRIMARY KEY` ids can be reused after deleting the highest row (hence the explicit weight-class id allocation).
- **Screen size:** the user's display is 1920x1080 at 150% Windows scaling, i.e. about **1280x720** for Qt (less the taskbar). Every tab sits in a scroll area and the window opens at 1320x780 only if it fits, so a tall or wide tab can't force the window past the screen (Qt's "Unable to set geometry" warning). Pre-fight sections scroll on their own so the indicators and Save stay in view. Check new screens at 1280x672. In the Results grids a spin box never shrinks below what its largest number needs in the current font (`_spin`), so wide grids (12 rounds of punches) scroll sideways instead of squeezing; to check that, render with a 1.5x font.
- Python `date` vs ISO text: dicts from the API hold text dates; convert with `date.fromisoformat`.
- Because of how SQLite sorts text, ISO dates compare correctly as strings; keep it that way.
- When several files change together (API, UI, `main_window.py`), the user must replace the whole set; list them.

---

## 14. Glossary

**Belt / title**: a division's championship (one holder or vacant).
**Bout**: one fight.
**Card / event**: one Saturday's set of bouts at one venue.
**Category**: MAIN, COMAIN, UNDERCARD, PRELIMINARY.
**Division / weight class**: a weight range with its own belt and rankings.
**Evented**: a bout placed on a saved card.
**Facade**: `PrizefighterAPI`, the one API entry point for the UI.
**Game date**: a valid in-game date (Mon/Fri/Sat of weeks 1-4).
**Game month**: the real month of a week's Monday.
**Meta**: the stage after pre-fight data is collected.
**P4P**: pound-for-pound. 
**Snapshot**: a stored copy of how things stood at a moment (ranking, career statistics row, tendencies row).
**Signature trait**: a special ability from one of four ordered groups, with its own level (1-5) and XP (0-10).
**Tendency**: a 0-100 value between two fighting habits (0 = all A, 100 = all B).
**Stored class**: the weight class saved on a fighter (not recomputed from weight).