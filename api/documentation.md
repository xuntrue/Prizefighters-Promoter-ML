# Prizefighters 2 Promoter Tracker: API documentation

This document explains how the API layer of the tracker works: what it offers, the rules it enforces, how it stores data, and how to extend it. It describes the code in `api/`. For the project as a whole (game background, UI tabs, decisions, roadmap) read the top-level `README.md`.

## Contents

1. [Overview](#1-overview)
2. [Getting started](#2-getting-started)
3. [Conventions](#3-conventions)
4. [The in-game calendar](#4-the-in-game-calendar)
5. [Reference by area](#5-reference-by-area)
6. [Return shapes](#6-return-shapes)
7. [Database](#7-database)
8. [Data files](#8-data-files)
9. [Module map](#9-module-map)
10. [Testing](#10-testing)
11. [Adding a feature: checklist](#11-adding-a-feature-checklist)
12. [Not built yet](#12-not-built-yet)

---

## 1. Overview

The tracker logs and analyses data from the mobile game **Prizefighters 2** ("Be the Promoter" mode). The player signs fighters, schedules bouts, assembles boxing cards, records rankings and so on. This program mirrors that in a single SQLite database so the data can later be analysed and used to predict fight outcomes.

The code has three layers, and each layer only talks to the one below it:

```
 ui/ (PySide6 tabs)            never touches SQLite
        |
        v
 api/PrizeFighterAPI.py        the FACADE: the only thing the UI imports
        |
        v
 api/<area>.py modules         the rules for one area each (fighters.py, bouts.py, cards.py, ...)
        |
        v
 api/database.py               connections, schema, migrations, seed data  ->  data/prizefighters.db
```

Design principles:

- **The facade is the contract.** The UI calls `PrizefighterAPI` methods and imports a few constants and data classes from the same module. Everything below the facade can change without the UI noticing.
- **Rules live in the API, not the UI.** The UI also validates (friendlier messages, disabled buttons), but the API re-checks everything, so no other caller can break the data.
- **History is kept.** Most records are never overwritten: contracts, career statistics, rankings and card snapshots keep what was true at the time. Retiring a fighter fills in dates instead of deleting.
- **Everything is dated twice.** Anything the user "adds" is stamped with the in-game date and the real-life date.
- **The database enforces what it can** (CHECK constraints, foreign keys, unique and partial unique indexes) as a second line of defence behind the Python checks.

---

## 2. Getting started

```python
from datetime import date
from pathlib import Path
from api.PrizeFighterAPI import PrizefighterAPI, NewFighter, NewBout, CareerStatistics

api = PrizefighterAPI()                      # uses <project>/data; or PrizefighterAPI(Path("some/other/data_dir"))

api.set_in_game_date(date(2026, 12, 7))      # a Monday, week 1 of December 2026
fighter_id = api.sign_fighter(NewFighter(
    first_name="Ali", last_name="Khan", hometown="Manila", country="PH",
    birthdate=date(1998, 3, 17), weight_lbs=147, reach_in=68, stance="Orthodox", style="Brawler",
))
print(api.get_fighter(fighter_id)["weight_class"])    # 'Welterweight'
```

**What the constructor does** (`PrizefighterAPI(data_dir=<project>/data)`), in this order:

1. Creates `data_dir/prizefighters.db` if it does not exist, builds the full schema, seeds the default weight classes, one vacant belt per class and a placeholder in-game date (the first valid game date on or after today's real date).
2. If the database already exists it is **migrated** step by step to the current schema version (`api/database.py: SCHEMA_VERSION`), inside one transaction. A database from a newer version of the code is refused (`RuntimeError`).
3. Reads `data_dir/countries.csv` and upserts it into the `countries` table.
4. Reads `data_dir/arenas.csv`, validates every row against the country list and upserts it into `arenas`.
5. Logs one warning (logger `api.PrizeFighterAPI`) listing countries that have no `data_dir/country_flags/<A2>.png`.

Startup failures raise: `FileNotFoundError` (a CSV is missing), `ValueError` (a CSV has bad rows; the message lists every problem with its line number), `RuntimeError` (database newer than the code). `main.py` shows these in an error dialog.

The facade holds no state except the data folder's paths. Every method opens its own connection, so a `PrizefighterAPI` object is cheap to share between tabs.

---

## 3. Conventions

### Dates

- In Python the API accepts and returns `datetime.date` objects (for example `get_in_game_date()`, `get_upcoming_bout_days()`, the `bout_date` argument of `get_scheduled_bouts_for_date()`).
- In the database every date is an ISO 8601 text `YYYY-MM-DD`, which sorts correctly as text. **Rows returned as dicts contain these ISO strings** (`bout_date`, `birthdate`, `recorded_in_game_date`, ...). Convert with `date.fromisoformat(...)` when you need a date.
- Records carry two stamps: an **in-game** date (the simulation's own calendar) and a **real** date (when the row was added). Fields are named `*_in_game_date` and `*_real_date`.
- **"Today" is the current in-game date**, stored in the single-row `game_state` table. Methods that depend on it (signing, scheduling, retiring, rankings, contracts, ...) read it inside their own transaction. It changes through `set_in_game_date` (the Settings tab, behind a confirmation pop-up; any valid date, no checks) or `advance_in_game_date` (the Next day button; one step, only when today's work is done).
- In-game dates are restricted to the game's calendar (section 4). Older data entered before that rule existed can contain dates that are not valid game dates; the API tolerates reading them but will not write new ones.

### Transactions

Each facade method is one transaction: the connection is opened with `PRAGMA foreign_keys = ON`, committed if the method returns, rolled back if anything raises, and closed. Multi-step operations are therefore atomic: signing a fighter inserts the fighter, their record and their first career statistics row together or not at all; saving a card changes the card, its bouts and the bouts' statuses together; `save_prefight_career_statistics` saves every fighter's new record or none.

### Errors

| Exception | When | What to do |
|---|---|---|
| `ValueError` | A business rule is broken (missing field, duplicate, not allowed today, ...). | The message is written for the user. When several problems are found they are joined with `\n`. Show it as is (the UI uses `QMessageBox.warning`). |
| `FileNotFoundError` | A required CSV is missing at startup. | Show and stop. |
| `RuntimeError` | The database is newer than the code, or the schema and `CAREER_STAT_FIELDS` disagree. | A programming/setup problem. |
| `sqlite3.IntegrityError` | Should never escape: the API checks the same rules first and converts the common ones to `ValueError`. | Treat as a bug if you see it. |

Reading something that does not exist returns `None` (single items) or `[]` (lists); it does not raise.

### Input and output objects

- **Inputs** are frozen dataclasses: `NewFighter`, `FighterRecord`, `NewBout`, `CareerStatistics`, `Tendencies`, `Skills` (with `SignatureTrait`), `Attributes`, `NewGym`. Build one and pass it to the matching method.
- **Outputs** are plain `dict`s (one per row, keys listed in section 6) and lists of dicts, except `get_career_statistics` (a `CareerStatistics`), `get_prefight_career_baseline` (a `PrefightBaseline`), `get_tendencies` (a `Tendencies` or `None`) `get_prefight_tendency_baseline` (a `TendencyBaseline`), `get_skills` (a `Skills` or `None`), `get_prefight_skills_baseline` (a `SkillsBaseline`), `get_attributes` (an `Attributes` or `None`), `get_prefight_attributes_baseline` (an `AttributesBaseline`) and `get_prefight_profile_baseline` (a `ProfileBaseline`).
- Booleans stored as integers (`is_championship`, `is_active`) come back as `0`/`1`.

### What the UI may import

(The read-only `analysis/` package is the one exception below the UI: it opens the database with `mode=ro` and runs its own SELECTs; see the README, sections 3 and 5. It never writes.)

Only `api.PrizeFighterAPI` (module name with a capital F; the class inside it is `PrizefighterAPI` with a lower-case f, and case matters outside Windows). Besides the class it re-exports: the input dataclasses, `PrefightBaseline`, `TendencyBaseline`, `SkillsBaseline`, `AttributesBaseline`, `FighterProfile`, `ProfileBaseline`, `PrefightSheet`, `BoutResult`, `ScoreCard`, `PunchStats`, `Aftermath`, the constants (`STANCES`, `STYLES`, `NICKNAME_PLACEMENTS`, `MIN_WEIGHT_LBS`, `MAX_WEIGHT_LBS`, `MIN_REACH_IN`, `MAX_REACH_IN`, `WEIGHT_FLOOR_LBS`, `MAX_CLASS_LIMIT_LBS`, `ROUND_OPTIONS`, `CHAMPIONSHIP_ROUNDS`, `CARD_CATEGORIES`, `MAX_VENUES`, `MAX_RANKED`, `MAX_P4P`, `GYM_STRENGTHS`, `CAREER_STAT_FIELDS`, `TENDENCY_FIELDS`, `TENDENCY_PAIRS`, `TENDENCY_MIN`, `TENDENCY_MAX`, `TENDENCY_DEFAULT`, `SIGNATURE_TRAIT_GROUPS`, `MIN_LEVEL`, `MAX_LEVEL`, `MIN_XP`, `MIN_TRAIT_LEVEL`, `MAX_TRAIT_LEVEL`, `MIN_TRAIT_XP`, `MAX_TRAIT_XP`, `ATTRIBUTE_FIELDS`, `PHYSICAL_ATTRIBUTE_FIELDS`, `PUNCH_ATTRIBUTE_FIELDS`, `MIN_ATTRIBUTE`, `MAX_ATTRIBUTE`, `ATTRIBUTE_STEP`) and a few pure helpers (`knockdown_score`, `decision_from_cards`, `describe_decision`, `card_totals`, `parse_stoppage_time`, `format_stoppage_time`, `format_age`, `attribute_field`, `max_xp_for_level`, `xp_bar_length`, `format_fighter_name`, `age_years_months`, `comparison_stats`, and the calendar helpers below). The exact list is `api.PrizeFighterAPI.__all__`.

---

## 4. The in-game calendar

The game's months have exactly 28 days, and only three days of each week exist:

| Week | Monday | Friday | Saturday |
|---|---|---|---|
| 1 | day 1 | day 6 | day 7 |
| 2 | day 8 | day 13 | day 14 |
| 3 | day 15 | day 20 | day 21 |
| 4 | day 22 | day 27 | day 28 |

The tracker maps this onto the real calendar by anchoring on **Mondays**:

- A real month's **first four Mondays** are weeks 1-4 of that **game month**. The Friday and Saturday of a week are the Monday + 4 and + 5 days.
- A Saturday can fall in the *next* real month (for example the Monday 28 Dec 2026 week ends on Friday 1 Jan and Saturday 2 Jan 2027). It still belongs to the game month of its Monday.
- If a real month has a **fifth Monday**, that whole week (its Monday, Friday and Saturday) is **skipped**: there is no such game date and no bout can happen on it. Example: Monday 30 Nov 2026 is a fifth Monday, so 30 Nov, 4 Dec and 5 Dec 2026 do not exist; after Saturday 28 Nov the next game date is Monday 7 Dec.
- The **game month** of a date is the real month of its week's Monday, and the game year is that Monday's year.
- Next date after a Saturday = the following Monday, jumping over a skipped week. A game year (12 game months) corresponds to a calendar year.

Rules that build on it:

| Rule | Where it applies |
|---|---|
| Bouts only take place on a **Saturday**. | `schedule_bout`, `save_card` |
| Bouts can only be **scheduled** (requested) on a **Monday or Friday**. | `schedule_bout`, `get_scheduling_status` |
| **Rankings** can only be recorded on a Monday or Friday, once per game month (per division; one P4P per month). | `record_ranking`, `record_p4p` |
| **Pre-fight data** is collected on the Friday before the bout. | pre-fight tab (not enforced so far) |
| "Within the last in-game year" means on or after the **same game date one year earlier**. | career statistics baseline |

Helpers re-exported by the facade (all pure, in `api/game_calendar.py`):

| Helper | Meaning |
|---|---|
| `is_valid_game_date(d)` | Is `d` a real game date? |
| `game_date_parts(d)` | `(year, month, week 1-4, weekday)` of the game month a valid date belongs to. |
| `game_date_from_parts(year, month, week, weekday)` | The real date; weekday is `GAME_WEEKDAYS["Monday"/"Friday"/"Saturday"]` (0, 4, 5). |
| `game_day_number(d)` | The game's own day of the month, 1-28. |
| `describe_game_date(d)` | e.g. `Saturday, week 4 of December 2026 (game day 28)`. |
| `game_dates_in_month(year, month)` | The 12 real dates of a game month, in order. |
| `next_game_date(d)` | The next game date (Mon -> Fri -> Sat -> next Monday). |
| `snap_forward(d)` | `d` if valid, otherwise the first valid date after it. |
| `can_request_bout(d)` / `is_bout_day(d)` | Monday-or-Friday / Saturday of a non-skipped week. |

`one_year_before(d)` and `upcoming_bout_days(after, count)` live in `game_calendar.py` and are used internally.


---

## 5. Reference by area

Each area below gives the rules the API enforces, followed by the facade methods for it. Method signatures and one-line descriptions are generated from the code. Return shapes are in section 6.

### 5.1 Countries, flags and arenas

- `data/countries.csv` (header `A-2,CountryName`) is the source of truth for countries. It is upserted into the `countries` table at every startup; rows are never deleted. Country codes are upper-case two-letter codes and are used as foreign keys by fighters, arenas and gyms.
- `data/country_flags/<A2>.png` is the flag image for each country. Missing images only produce one startup warning; `get_flag_path` returns `None` for them.
- `data/arenas.csv` (header `arena_id,arena_name,country,city,capacity,founded`; header names are matched ignoring case and spaces; a leading byte-order mark is fine) is the source of truth for venues, upserted by `arena_id` at startup. Every row is validated and **all** problems are reported together, with line numbers (at most 15 shown): `arena_id` a whole number >= 1 and unique, name and city not empty, `country` a code from `countries.csv` (any case), `capacity` a whole number >= 1 (digits only, no thousands separators), `founded` a year between 1000 and 2100. Arenas that disappear from the CSV stay in the database (cards refer to them by id); the log mentions them.

| Method | What it does |
|---|---|
| `get_countries() -> list[dict]` | All countries from `countries.csv` as `{a2, name}`, ordered by A-2 code. |
| `get_flag_path(code: str) -> Path \| None` | Path to `data/country_flags/<A2>.png`, or `None` if that image is missing. |

| Method | What it does |
|---|---|
| `get_arenas(country: str \| None=None) -> list[dict]` | All arenas by name, or only those in one country (A-2 code, any case). |
| `get_arena(arena_id: int) -> dict \| None` | One arena (same keys as `get_arenas`), or `None`. |

### 5.2 Weight classes

- Seeded when a database is first created (editable later in the Settings tab; the defaults are only used when the table is empty): Minimumweight 105, Light Flyweight 108, Flyweight 112, Super Flyweight 115, Bantamweight 118, Super Bantamweight 122, Featherweight 126, Super Featherweight 130, Lightweight 135, Super Lightweight 140, Welterweight 147, Super Welterweight 154, Middleweight 160, Super Middleweight 168, Light Heavyweight 175, Cruiserweight 200, Heavyweight (no upper limit). Limits are in pounds and **inclusive**.
- A class's **minimum is derived**, never stored: the previous class's maximum + 1, or `WEIGHT_FLOOR_LBS` (100) for the lightest. Changing or deleting a class therefore moves its neighbour's minimum.
- Rules when adding/updating: name required and unique ignoring case; no two classes may have the same maximum; at most one class may have no maximum; a maximum is between 100 and 999 lbs.
- Adding a class creates its **vacant belt**. Deleting a class deletes its belt (the champion loses it; logged as `VACATED`/`DIVISION_DELETED`, and the history keeps the class name). Deleting is refused while any fighter (even a retired one) or any bout belongs to the class.
- A fighter keeps the class they were given; editing class limits does not move fighters. New class ids are chosen so that they never reuse an id that appears in ranking history (SQLite would otherwise reuse the highest id after a delete).

| Method | What it does |
|---|---|
| `get_weight_classes() -> list[dict]` | All classes, lightest first. `min_weight_lbs` is derived (previous class's max + 1, or 100 for the lightest); `max_weight_lbs` is `None` for the open-ended class; `fighter_count` counts every fighter assigned to it. |
| `get_weight_class_for(weight_lbs: int) -> dict \| None` | The lightest class whose limit covers a weight in lbs, or `None` if no class does. |
| `add_weight_class(name: str, max_weight_lbs: int \| None) -> int` | Create a class (and its vacant belt); returns its id. Names unique ignoring case, no two classes share a max, at most one class without a max, max between 100 and 999. |
| `update_weight_class(weight_class_id: int, name: str, max_weight_lbs: int \| None) -> None` | Rename a class or change its max (same rules as adding). Fighters already in it are NOT moved. |
| `delete_weight_class(weight_class_id: int) -> None` | Delete a class and its belt. Refused while any fighter (even retired) or bout belongs to it. |

### 5.3 The in-game date

- Stored in the single-row `game_state` table (`id` is always 1). A brand-new database starts on the first valid game date on or after today's real date, as a placeholder until the user sets the real one.
- `set_in_game_date` rejects dates that are not valid game dates and names the nearest valid one. Changing it can leave gaps in the recorded data, so the Settings tab asks for confirmation and warns extra loudly when going backwards.
- `advance_in_game_date` moves one step and refuses (a `ValueError` listing everything) while something is due today (`api/advance.py`):
  - **rankings**: on a Monday or Friday of a game month whose rankings aren't recorded, each division with at least one rankable fighter, and the P4P list if anyone is active;
  - **pre-fight data**: on the Friday before a card, every bout on it needs a `bout_prefight` row for both fighters;
  - **results**: on the Saturday of a card, every bout on it needs a result;
  - and the stored date must be a valid game date (old data: fix it in Settings).
- `get_advance_status()` returns `{today, today_label, next_date, next_label, blockers}`, each blocker `{tab, message}`, for the window's corner.

| Method | What it does |
|---|---|
| `get_in_game_date() -> date` | The current in-game date (a real `date`). |
| `set_in_game_date(new_date: date) -> None` | Set the current in-game date. Only valid in-game dates are accepted (Monday/Friday/Saturday of weeks 1-4). |
| `get_advance_status() -> dict` | Today, the next game date (with labels) and what blocks moving on (`blockers`: list of `{tab, message}`). |
| `advance_in_game_date() -> date` | Move to the next in-game date (Mon -> Fri -> Sat -> next Monday, skipping 5th-Monday weeks) and return it; refuses while rankings, pre-fight data or results are due (above). |

### 5.4 Fighters and their professional records

**Signing** (`sign_fighter`, input `NewFighter`): first name, last name and hometown required; nickname optional, and if present it needs a placement (`Prefix`, `Middle` or `Suffix`); country must exist; birthdate must be before the signing date; weight 100-400 lbs (`MIN_WEIGHT_LBS`/`MAX_WEIGHT_LBS`); reach 63-75 in (`MIN_REACH_IN`/`MAX_REACH_IN`); stance `Orthodox` or `Southpaw`; style `In Fighter`, `Out Boxer`, `Brawler` or `Boxer Puncher`; the same first name + last name + birthdate cannot exist twice. The weight class is derived from the weight; if no class covers it you get "No weight class covers N lbs. Define one in Settings." One transaction also creates the fighter's **record** (`NewFighter.record`, a `FighterRecord`, default 0-0-0 with 0 KOs; `ko_wins <= wins`) and an **all-zero career statistics row** dated the signing date.

**Editing** (`update_fighter`): same validation, but the birthday must be before the date the fighter was **signed**; the signing dates never change; the stored weight class is re-derived **only if the weight changed**; retired fighters cannot be edited; the record is only written when `update_record=True` (otherwise the record carried in the `NewFighter` is ignored; if the record row was deleted it is recreated).

**Retiring** (`retire_fighter`): as of the current in-game date, with the real date stamped too. Refused if already retired, if the in-game date is earlier than the signing date, if the fighter has any bout that is not completed (cancel those bouts first), or on a Saturday if they hold a belt. Retiring also **vacates every belt** the fighter holds (each logged `VACATED`/`RETIRED` in the belt history) and **ends their active gym contract**. Retired fighters are skipped by pickers and by `list_fighters(active_only=True)`; they stay in the database (their ids are referenced by history).

**Names:** `format_fighter_name(first, last, nickname, placement)` builds the display name: `'Nick' First Last`, `First 'Nick' Last` or `First Last 'Nick'`.

| Method | What it does |
|---|---|
| `sign_fighter(fighter: NewFighter) -> int` | Sign a fighter as of the current in-game date. Also creates their `records` row and an all-zero career statistics row, in one transaction. Returns the FighterID. |
| `update_fighter(fighter_id: int, fighter: NewFighter, update_record: bool=False) -> None` | Overwrite a fighter's editable data. Signing dates never change; the weight class is re-derived only if the weight changed; retired fighters can't be edited; the record is only touched if `update_record=True`. |
| `search_fighters(fighter_id: str='', first_name: str='', last_name: str='', status: str='all') -> list[dict]` | Light rows for a search list. `fighter_id` matches the start of the id, names match anywhere (case-insensitive). `status` is `"active"`, `"retired"` or `"all"`. |
| `get_fighter(fighter_id: int) -> dict \| None` | One fighter with joined data (division name, country name, record, `is_active`). `None` if not found. |
| `list_fighters(active_only: bool=False) -> list[dict]` | All fighters (or only active ones) in the same shape as `get_fighter`. |
| `retire_fighter(fighter_id: int) -> None` | Retire as of the current in-game date. Refused if the fighter has bouts that aren't completed, or on a Saturday while they hold a belt. Also vacates their belts (logged) and ends their active gym contract. |
| `reinstate_fighter(fighter_id: int) -> None` | Undo a retirement. (No UI yet.) |

| Method | What it does |
|---|---|
| `create_record(fighter_id: int, record: FighterRecord \| None=None) -> int` | Create the (single) record row for a fighter; normally done automatically when signing. |
| `get_record(record_id: int) -> dict \| None` | One record row by `record_id`, or `None`. |
| `get_record_for_fighter(fighter_id: int) -> dict \| None` | A fighter's record row, or `None` if it was deleted. |
| `list_records() -> list[dict]` | All record rows. |
| `update_record(record_id: int, record: FighterRecord) -> None` | Replace wins, KO wins, losses and draws (all >= 0, KO wins <= wins). |
| `delete_record(record_id: int) -> None` | Delete a record row (the fighter then has none). |

### 5.5 Championships

- One belt per weight class lives in the `champion` table (`fighter_id` empty = vacant). A fighter may hold several belts (a champion can move up a division and keep the old belt until it is vacated or lost).
- A bout may be for the title only if the belt is vacant or the champion is one of the two fighters, it is scheduled for 12 rounds, and the division has no other title bout still pending (see 5.6).
- A belt becomes vacant when its champion is retired, or via `vacate_belt` (voluntarily, or stripped by the organisation; not distinguished). Saving a **title bout's result** (`record_bout_result`, any mode) crowns the winner (`crown_title_winner`, after the post-bout records, which judge defences by the holder at fight time): a champion who wins keeps the belt; a challenger who wins, or the winner of a vacant belt, is crowned via `set_champion(..., bout_id)`; a draw changes nothing. The summary gets a `title` sentence ("X is the new Welterweight champion." / "X defends the ... title." / "Draw: ..."), shown first in the Results tab's save message.
- **No belt is vacated on a Saturday** (fight night): `vacate_belt`, `set_champion(..., None)` and retiring a fighter who holds a belt are refused then (`get_vacate_status()` says so in advance). A title changing hands on a Saturday (`set_champion` to another fighter) is allowed, and deleting a division (a settings change) is allowed any day.
- **Belt history** (`belt_history`, version 19): every change is logged with the in-game and real date. `CROWNED` when a fighter gets a belt (`set_champion`); `VACATED` with a reason: `VACATED` (`vacate_belt`, `set_champion(None)`), `RETIRED` (`retire_fighter`, one row per belt), `REPLACED` (`set_champion` crowned someone else: by hand, or the holder lost a title bout), `DIVISION_DELETED` (`delete_weight_class`). `bout_id` (version 20) links a change made by a title bout (the CROWNED winner and the REPLACED holder); NULL for a change made by hand. Champions who held a belt before version 19 have one back-filled `CROWNED` row marked `inferred` (see the version table). `get_reigns` pairs each crowning with the vacating that ended it.

| Method | What it does |
|---|---|
| `get_champions() -> list[dict]` | Every division's belt: `weight_class_id, weight_class, fighter_id, fighter_name` (`None` = vacant), lightest division first. |
| `get_champion(weight_class_id: int) -> dict \| None` | The belt of one division, or `None` if the division has no belt row. |
| `get_belts_held(fighter_id: int) -> list[dict]` | The belts one fighter currently holds (a fighter can hold several). |
| `get_vacate_status() -> tuple[bool, str]` | (allowed?, message) for today: False on a Saturday. |
| `vacate_belt(weight_class_id: int, fighter_id: int) -> None` | The fighter gives up (or is stripped of) this belt as of the in-game date; it becomes vacant and a `VACATED` (`VACATED`) row is logged. Refused unless that fighter holds it right now, and on a Saturday. |
| `set_champion(weight_class_id: int, fighter_id: int \| None) -> None` | Crown a fighter (or `None` = vacant, refused on a Saturday) as of the in-game date; logs the old holder `VACATED` (`REPLACED`, or `VACATED` for None) and the new one `CROWNED`; no change, no rows. Meant for recording title-fight results; no UI uses it yet. |
| `get_belt_history(weight_class_id=None, fighter_id=None) -> list[dict]` | Belt changes, oldest first: `belt_event_id, weight_class_id (n), weight_class_name, fighter_id, fighter_name, event, reason (n), in_game_date, real_date, inferred (bool), bout_id (n)`. |
| `get_reigns(weight_class_id=None, fighter_id=None) -> list[dict]` | One per `CROWNED`, oldest first: `weight_class_id (n), weight_class_name, fighter_id, fighter_name, started_in_game_date, started_real_date, start_inferred, ended_in_game_date (n), ended_real_date (n), end_reason (n = current), days` (in-game calendar days to the end, or to today's in-game date). |

### 5.6 Bouts

A bout moves through four stages, stored in `bouts.status`: **`scheduled`** (two fighters matched) -> **`evented`** (put on a card, order and venue chosen) -> **`meta`** (pre-fight data collected on the Friday before) -> **`completed`** (results recorded). Implemented transitions: `schedule_bout`, `save_card` (-> `evented`) and `record_bout_result` (-> `completed`, see 5.17); nothing sets `meta` yet.

`schedule_bout(NewBout(weight_class_id, red_fighter_id, blue_fighter_id, bout_date, scheduled_rounds, is_championship))` checks, and reports every problem at once:

- the current in-game date is a valid game date and a **Monday or Friday**;
- the weight class exists; red and blue are different people; both exist, are **active** and have **that weight class stored**;
- `bout_date` is a **Saturday** of a non-skipped week and after today;
- `scheduled_rounds` is one of `ROUND_OPTIONS` = 3, 4, 6, 8, 10, 12;
- for a title bout: 12 rounds, and `get_championship_status` allows it (belt vacant or champion among the two; no other non-completed title bout in that division);
- **one bout at a time**: neither fighter may already have a bout that isn't completed (scheduled, evented or meta), on any date; cancel or complete it first.
- **medical suspension** (`MEDICAL_SUSPENSION = True`, `MEDICAL_SUSPENSION_DAYS = 28` at the top of `api/bouts.py`): a fighter whose last recorded bout was a loss by KO or TKO (any mode) can't have a bout dated before that bout's date + the days (stopped on Sat 12 Dec: 9 Jan is the first allowed date). The bout's date counts, not the booking day. Applies to `schedule_bout` and `update_bout`.

The red/blue corner is stored and matters (real-life bias toward the red corner). `cancel_bout` only works while the bout is `scheduled`.

| Method | What it does |
|---|---|
| `get_scheduling_status() -> tuple[bool, str]` | `(open, message)`: bouts can only be scheduled while the in-game date is a Monday or Friday. |
| `get_upcoming_bout_days(count: int) -> list[date]` | The next `count` bout Saturdays after the current in-game date (skipped weeks excluded). |
| `get_eligible_fighters(weight_class_id: int) -> list[dict]` | Active fighters whose STORED weight class is this one, with their record and current `weight_lbs`, for picking corners. |
| `get_championship_status(weight_class_id: int, red_id: int \| None, blue_id: int \| None, exclude_bout_id: int \| None = None) -> dict` | Could a bout between these two be for the title? `{allowed, reason, champion_id, champion_name}`. `exclude_bout_id`: the bout being edited, so it doesn't block its own title slot. |
| `schedule_bout(bout: NewBout) -> int` | Schedule a bout as of the current in-game date; returns the bout_id. See the scheduling rules below. |
| `get_pending_bouts() -> list[dict]` | Every bout that isn't completed, soonest first (status `scheduled`, `evented` or `meta`). Keys: `bout_id, status, bout_date, scheduled_rounds, is_championship, weight_class_id, weight_class, red_fighter_id, blue_fighter_id, red_name, blue_name`. |
| `get_head_to_head(fighter_a: int, fighter_b: int, exclude_bout_id: int \| None = None) -> list[dict]` | Every bout between the two, oldest first, recorded or still booked (either corner order): `bout_id, bout_date, status, scheduled_rounds, winner_fighter_id, method, draw_type, end_round` (the last four None until recorded). A new bout would be meeting `len + 1`. `exclude_bout_id`: the bout being edited. |
| `get_medical_suspension(fighter_id: int) -> dict \| None` | The suspension from the fighter's **last** recorded bout, if it was a loss by KO or TKO (any mode): `{bout_id, bout_date, method, cleared_on}`, `cleared_on` = that bout's date + `MEDICAL_SUSPENSION_DAYS` (the first date they may fight again). None otherwise, or when `MEDICAL_SUSPENSION` is off. |
| `update_bout(bout_id: int, bout: NewBout) -> None` | Change a `scheduled` bout as of the in-game date (Monday/Friday only): date, rounds, title flag, either corner. The division can't change. Every `schedule_bout` rule applies, except that the bout itself doesn't count as a booking clash or as "another" pending title bout. Overwrites the row (no history); the scheduled-on dates stay. Refused for `evented`/`meta` bouts ("take it off its card first"). |
| `cancel_bout(bout_id: int) -> None` | Delete a bout that is still `scheduled` (an evented bout must come off its card first). |

### 5.7 Boxing cards (the `evented` stage)

A card is one Saturday's event: one headline, an optional slogan, one venue, and an ordered list of bouts.

- **One card per date.** Saving a card for a date that already has one **replaces** it.
- **Categories**, in running order: `MAIN`, `COMAIN`, `UNDERCARD`, `PRELIMINARY` (`CARD_CATEGORIES`). Exactly one `MAIN`, at most one `COMAIN`, any number of the others. `entries` must already be in running order (categories non-decreasing); the stored `card_position` is 1 = main event. Within a category the order is whatever the caller passes. The database backs the one-MAIN / one-COMAIN rule with partial unique indexes.
- Every bout must be on the card's date and `scheduled` (or already `evented` on this same card). Saving sets the card's bouts to `evented`; bouts taken off the card on an edit go back to `scheduled`.
- A card can be edited or deleted **only while every one of its bouts is still `evented`**.
- **Headline** (stored when saving, also available as `get_headline`): `"<red last name> vs <blue last name>"` for the MAIN bout, plus a number when the pair has fought before: 1 + the count of other bouts between the same two fighters (either corner order) with an earlier `bout_date`; the number is shown only when above 1 (`Smith vs Jones 2`).
- The `get_scheduled_bouts_for_date` list is ordered by scheduled rounds **descending**, then `bout_id`.

**Venue algorithm** (`get_venue_options(main_bout_id, comain_bout_id=None, keep_arena_id=None)`):

1. **Fan base** = sum of the latest `total_fans` (career statistics) of every distinct fighter in the MAIN and CO-MAIN bouts; a fighter with no record counts as 0.
2. **Candidates** are arenas that can be sold out: `capacity <= fan base`. If there are none (this includes a fan base of 0) the **five smallest arenas** are offered (`mode = "smallest"`).
3. Otherwise candidates are ranked **closest to the fan base first** (capacity descending, ties by lower `arena_id`). The option list takes, in this order, the best candidate in the **red** fighter's country, the best in the **blue** fighter's country and the best in the **US** (a condition already met by a chosen arena is skipped), then fills up with the best remaining candidates to **five** (`MAX_VENUES`). A country with no arena in the database, or none that can sell out, just gets no slot. The result is sorted by capacity descending.
4. Each option has a `why` list: which of "Red corner's country", "Blue corner's country", "United States" it satisfies, else "Closest fit" (or "Smallest arenas" in the fallback).
5. `keep_arena_id` appends an already-booked venue as "Currently booked" if it is not among the options (used when editing a saved card).

`save_card` itself only requires that the arena exists; it does not re-check that it was one of the five.

| Method | What it does |
|---|---|
| `get_card_dates() -> list[dict]` | Dates that have bouts waiting for a card, or a card that can still be edited. |
| `get_scheduled_bouts_for_date(bout_date: date) -> list[dict]` | Bouts of that date still waiting for a card: most scheduled rounds first, then bout_id. |
| `get_card_for_date(card_date: date) -> dict \| None` | The saved card for a date with its bouts in running order, or `None`. |
| `get_headline(bout_id: int) -> str` | The headline a bout would give a card as its main event, e.g. `Smith vs Jones 2`. |
| `get_venue_options(main_bout_id: int, comain_bout_id: int \| None=None, keep_arena_id: int \| None=None) -> dict` | Up to five venues for a card from the main fighters' countries and the main + co-main fan base (see the venue algorithm below). |
| `save_card(card_date: date, entries: list[tuple[int, str]], arena_id: int, slogan: str \| None=None) -> int` | Create (or replace) the card for a date; `entries` is the running order, main event first, as `(bout_id, category)`. Its bouts become `evented`. |
| `delete_card(card_id: int) -> None` | Disband a card; its bouts go back to `scheduled`. Only while every bout on it is still `evented`. |

### 5.8 Career statistics

`career_statistics` is an **append-only history**: every time any number changes a new row (a full snapshot) is added, never edited. The eight tracked numbers are `CAREER_STAT_FIELDS`: `punches_thrown`, `punches_landed`, `punches_taken`, `knockdowns`, `times_knocked_down`, `titles_won`, `titles_defended`, `total_fans`. Rules: each is a whole number >= 0, and `punches_landed <= punches_thrown` (enforced in the API and by a CHECK). Signing a fighter writes an all-zero row; fighters signed before this table existed have **no rows** (they were deliberately not back-filled) and are treated as all zeros by `get_career_statistics`.

**Pre-fight refresh** (used by the pre-fight data tab):

- `get_prefight_career_baseline(fighter_id)` returns a `PrefightBaseline(loaded, latest, has_recent_record, latest_recorded_on)`: `loaded` is what the form starts with (the newest record if it is from within the last in-game year, otherwise zeros); `latest` is the newest record of any age (a floor: totals may not fall below it); `has_recent_record` says whether the loaded values came from a record.
- `evaluate_career_update(baseline, current)` returns `{state, reason}`:
  - **red**: some number other than `total_fans` is below `latest`; or a number is invalid (negative, landed above thrown); or there is no recent record and nothing was changed, unless the fighter is a **debut** (record 0-0-0, `PrefightBaseline.is_debut`): then all zeros is green;
  - **amber**: a recent record is loaded and unchanged (nothing to save);
  - **green**: the numbers were changed and are allowed (a new record will be saved). `total_fans` may go up, down or stay.
- `save_prefight_career_statistics([(fighter_id, numbers), ...])` re-evaluates each pair, requires **green** for all of them, then inserts one new row per pair stamped with the current in-game date and today's real date, atomically.

| Method | What it does |
|---|---|
| `add_career_statistics(fighter_id: int, stats: CareerStatistics) -> int` | Append a snapshot stamped with the current in-game date and today's real date; returns `career_stat_id`. |
| `get_career_statistics(fighter_id: int) -> CareerStatistics` | Current totals: the newest snapshot, or all zeros for a fighter with none. |
| `get_prefight_career_baseline(fighter_id: int) -> PrefightBaseline` | What the pre-fight form starts from: the record from the last in-game year (else zeros), plus the newest record of any age as a floor. |
| `evaluate_career_update(baseline: PrefightBaseline, current: CareerStatistics) -> dict` | The red/amber/green verdict for numbers on the pre-fight form: `{state, reason}`. Pure; touches no database. |
| `save_prefight_career_statistics(updates: list[tuple[int, CareerStatistics]]) -> list[int]` | Save a new record for each `(fighter_id, numbers)` pair, all or none; every pair must evaluate to green. Returns the new ids. |
| `get_career_statistics_history(fighter_id: int) -> list[dict]` | Every snapshot of one fighter, oldest first. |

### 5.9 Division rankings

One snapshot per **division per game month**, recorded on a Monday or Friday, listing up to ten fighters best first. A snapshot freezes: each fighter's professional record, the belts they held (with each belt's division, so a champion who has moved up shows the belt of their old division), and who held the division's own belt. It is stored without foreign keys to `weight_classes`, with the division's name copied, so history survives the division being deleted.

`record_ranking(weight_class_id, fighter_ids)` rules: recording is open (Monday/Friday of a valid date); the division exists and is not already recorded for this game month; 1-10 fighters (`MAX_RANKED`), no duplicates; every fighter exists, is **active** and has a **current weight inside the division's limits** (a fighter's stored class is not what counts, their weight is; `get_ranking_eligible_fighters` is the list to offer). `get_previous_ranking` returns the last snapshot with each entry flagged `is_active` and `in_division` so the UI can drop retired fighters and those who have since left the weight range. A division added during a month is tracked from its next recording; a deleted one stops being offered, but its snapshots remain (`get_ranking_divisions` still lists it).

| Method | What it does |
|---|---|
| `get_ranking_overview() -> dict` | Can rankings be recorded today (Monday/Friday), for which game month, and which divisions are already done. |
| `get_division_standing(weight_class_id: int, fighter_id: int) -> dict` | A fighter's place in the division's latest ranking: `{rank (or None), is_champion, ranking_id (None = none yet), month_label}` (same rule as the pre-fight profile). |
| `get_ranking_eligible_fighters(weight_class_id: int) -> list[dict]` | Active fighters whose CURRENT weight is within the division's limits (who may be ranked there). |
| `get_previous_ranking(weight_class_id: int) -> dict \| None` | The division's most recent snapshot, to copy forward; entries are flagged `is_active` and `in_division`. |
| `record_ranking(weight_class_id: int, fighter_ids: list[int]) -> int` | Save a division's ranking (best first, 1-10 fighters) for the current game month; returns `ranking_id`. |
| `get_rankings(weight_class_id: int \| None=None) -> list[dict]` | Snapshot headers, newest month first (optionally one division). |
| `get_ranking(ranking_id: int) -> dict \| None` | One snapshot with its entries (rank, record then, belts then). |
| `get_ranking_divisions() -> list[dict]` | Every division that appears in the history, including deleted ones, under its latest name. |
| `delete_ranking(ranking_id: int) -> None` | Delete a whole snapshot (so that month can be recorded again). |

### 5.10 Pound-for-pound (P4P) ranking

One snapshot per game month for the whole promotion, top **15** (`MAX_P4P`), independent of weight: every active fighter qualifies. Same recording days and freezing as 5.9, plus each entry stores the **division the fighter was in at the time** (id and name) so later analysis can see which divisions the P4P fighters came from.

| Method | What it does |
|---|---|
| `get_p4p_overview() -> dict` | Can the P4P ranking be recorded today, for which game month, and is it already done. |
| `get_previous_p4p() -> dict \| None` | The most recent P4P snapshot, to copy forward (entries flagged `is_active`). |
| `record_p4p(fighter_ids: list[int]) -> int` | Save the P4P ranking (best first, 1-15 fighters, any division) for the current game month; returns its id. |
| `get_p4p_rankings() -> list[dict]` | Snapshot headers, newest month first. |
| `get_p4p_ranking(p4p_ranking_id: int) -> dict \| None` | One snapshot with entries (division then, record then, belts then). |
| `delete_p4p_ranking(p4p_ranking_id: int) -> None` | Delete a whole P4P snapshot. |

### 5.11 Gyms and gym contracts

A **gym** has a name (unique ignoring case), a country, one **strength** (`Jab`, `Cross`, `Lead Hook`, `Rear Hook`, `Lead Uppercut`, `Rear Uppercut`; `GYM_STRENGTHS`) and three ratings from 0 to 10: training coach, conditioning coach, fight promoter. Gyms are created and edited freely; a gym that has ever had a contract cannot be deleted.

A **contract** links a fighter to a gym, separately from signing with the promotion. It records the signing date (in-game and real) and an expiration date (in-game). Rules: the fighter must be active; the expiration must be a valid game date after today; a fighter can have **one contract at a time** (an overlapping one is refused; signing again the same day a contract was terminated is fine). The `status` is derived, never stored: **`terminated`** if the fighter ended it early (`terminate_contract`, stamped with in-game and real dates), else **`expired`** once the in-game date reaches the expiration date, else **`active`**. Rows are kept as history. Retiring a fighter terminates their active contract. Gym attributes do not influence anything in the program yet (they exist for later analysis).

| Method | What it does |
|---|---|
| `get_gyms() -> list[dict]` | All gyms by name, each with `active_contracts` (fighters under contract today). |
| `get_gym(gym_id: int) -> dict \| None` | One gym (same keys), or `None`. |
| `create_gym(gym: NewGym) -> int` | Create a gym; returns `gym_id`. Name unique ignoring case; ratings 0-10. |
| `update_gym(gym_id: int, gym: NewGym) -> None` | Change any gym attribute (same rules). |
| `delete_gym(gym_id: int) -> None` | Delete a gym. Refused if it has ever had a contract (contracts are history). |
| `sign_contract(fighter_id: int, gym_id: int, expires_on: date) -> int` | Sign a fighter with a gym as of the current in-game date; returns `contract_id`. Expiry must be a valid in-game date after today; one active contract per fighter. |
| `terminate_contract(contract_id: int) -> None` | The fighter ends an active contract early, as of the current in-game date. The row is kept as history. |
| `get_contracts(gym_id: int \| None=None, fighter_id: int \| None=None, include_past: bool=True) -> list[dict]` | Contracts newest first with a derived `status` (`active`, `expired`, `terminated`), optionally for one gym or fighter. |
| `get_active_contract(fighter_id: int) -> dict \| None` | A fighter's active contract, or `None`. |
| `get_contractable_fighters() -> list[dict]` | Active fighters who are not under contract with any gym today. |

### 5.12 Fighting tendencies (pre-fight data)

`tendencies` is an **append-only history** like career statistics: each save adds a full snapshot, stamped with the in-game and real dates. A snapshot (`Tendencies`) holds nine whole numbers from 0 to 100 (`TENDENCY_MIN`/`TENDENCY_MAX`), each between two labels, **0 = pure A, 100 = pure B**:

| Field (`TENDENCY_FIELDS`) | A (0) | B (100) | |
|---|---|---|---|
| `body_head` | Body | Head | |
| `single_combinations` | Single Punches | Combinations | |
| `speed_power` | Speed | Power | |
| `inside_outside` | Inside | Outside | |
| `block_dodge` | Block | Dodge | |
| `counter_aggressive_first_half` | Counter | Aggressive | first half of the bout |
| `cautious_reckless_first_half` | Cautious | Reckless | first half |
| `counter_aggressive_second_half` | Counter | Aggressive | second half |
| `cautious_reckless_second_half` | Cautious | Reckless | second half |

`TENDENCY_PAIRS` gives the same list for the UI as `(field, label A, label B, group)` tuples, in display order (group `""`, `"First half"` or `"Second half"`). The dataclass defaults every value to `TENDENCY_DEFAULT` (50), but the table has no default: 50 means "unknown", so every value must be given. Nothing was back-filled: fighters have no rows until their first pre-fight save.

**Pre-fight refresh:**

- `get_prefight_tendency_baseline(fighter_id)` returns a `TendencyBaseline(loaded, has_recent_record, latest_recorded_on)`: `loaded` is the newest snapshot if it is from the last in-game year, otherwise all 50; `latest_recorded_on` is the date of the newest snapshot of any age (so the UI can say an old one was ignored).
- `evaluate_tendency_update(baseline, current)` returns `{state, reason}`:
  - **red**: a value is not a whole number from 0 to 100; or there is no recent snapshot and the values are unchanged (all 50);
  - **amber**: a recent snapshot is loaded and unchanged (nothing to save);
  - **green**: the values differ from `loaded` and are valid. "Changed" compares values: moving a slider away and back is not a change.
- There is no "floor" (unlike career totals, tendencies may move either way).

**Saving the pre-fight form:** the tab uses `save_bout_prefight` (5.16). The lower-level `save_prefight_data(career_updates, tendency_updates, skill_updates, attribute_updates, profile_updates)` saves every changed section of both fighters in **one transaction**: each pair is re-evaluated and must be green, otherwise nothing at all is saved. `save_prefight_career_statistics` still exists for career statistics alone. New pre-fight sections should be added to `save_prefight_data`.

| Method | What it does |
|---|---|
| `add_tendencies(fighter_id: int, values: Tendencies) -> int` | Append a snapshot stamped with the current in-game date and today's real date; returns `tendency_id`. Every value 0-100. |
| `get_tendencies(fighter_id: int) -> Tendencies \| None` | The newest snapshot, or `None` if none was ever recorded. |
| `get_prefight_tendency_baseline(fighter_id: int) -> TendencyBaseline` | What the pre-fight form starts from: the snapshot from the last in-game year, else all 50. |
| `evaluate_tendency_update(baseline: TendencyBaseline, current: Tendencies) -> dict` | The red/amber/green verdict: `{state, reason}`. Pure; touches no database. |
| `get_tendency_history(fighter_id: int) -> list[dict]` | Every snapshot of one fighter, oldest first. |
| `save_prefight_data(career_updates=None, tendency_updates=None, skill_updates=None, attribute_updates=None, profile_updates=None) -> dict` | Save every green pre-fight section in one transaction, all or none. `profile_updates` are `(bout_id, fighter_id)` pairs (the profile is read by the API). Returns `{career_statistics, tendencies, skills, attributes, profiles}`, each a list of new ids. |

### 5.13 Skills: level, XP and signature traits (pre-fight data)

A `Skills` snapshot holds the fighter's experience and up to four signature traits:

- **`level`** 0-10 (`MIN_LEVEL`/`MAX_LEVEL`; a debut fighter is 0) and **`xp`**, the progress within that level: from 0 up to `max_xp_for_level(level)` = 100 x (level + 1), inclusive (100 at level 0 ... 1000 at level 9). Level 10 is the top and its bar does not reset: XP must be exactly `xp_bar_length(10)` = 1000. `xp_bar_length(level)` is the bar to show at any level.
- **`traits`**: a tuple of four slots, one per group of `SIGNATURE_TRAIT_GROUPS` (`group_1` ... `group_4`, in order); each slot is `None` or a `SignatureTrait(name, level, xp)`. Rules: the name must belong to that slot's group; a slot can only be filled if the previous one is (no gaps); trait `level` 1-5 and `xp` 0-10; at trait level 5 the bar stays full, so XP must be 10.

`skills_errors(values)` lists every broken rule (pure). The defaults (`Skills()`) are the minimums: level 0, 0 XP, no traits.

**Debut fighters:** a fighter whose record is 0-0-0 really is at the minimums, so `SkillsBaseline.is_debut` is set and an unchanged form with no recent record is **green** for them (instead of red). Any win, loss or draw ends the exception.

Storage and pre-fight rules are the same as tendencies (5.12): an **append-only history**, a baseline from the last in-game year (`SkillsBaseline(loaded, has_recent_record, latest_recorded_on)`, else the minimums), **red** for invalid values or an unchanged form with no recent record, **amber** for an unchanged recent record, **green** for a valid change. No floor yet (a level could go down). The table stores each trait as three columns (`trait_n`, `trait_n_level`, `trait_n_xp`, all NULL when the slot is empty) and repeats every rule as a CHECK, including the trait names: a trait added by the game later needs a rebuild migration (see version 6).

| Method | What it does |
|---|---|
| `add_skills(fighter_id: int, values: Skills) -> int` | Append a snapshot stamped with the current in-game date and today's real date; returns `skill_id`. |
| `get_skills(fighter_id: int) -> Skills \| None` | The newest snapshot, or `None` if none was ever recorded. |
| `get_prefight_skills_baseline(fighter_id: int) -> SkillsBaseline` | What the pre-fight form starts from: the snapshot from the last in-game year, else the minimums. |
| `evaluate_skills_update(baseline: SkillsBaseline, current: Skills) -> dict` | The red/amber/green verdict: `{state, reason}`. Pure. |
| `skills_errors(values: Skills) -> list[str]` | Every rule a snapshot breaks (empty = allowed). Pure. |
| `get_skills_history(fighter_id: int) -> list[dict]` | Every snapshot of one fighter, oldest first, as flat rows. |

### 5.14 Attributes (pre-fight data)

How physically fit a fighter is before a bout. An `Attributes` snapshot holds eleven ratings, each **0.5 to 10.0 in steps of 0.5** (`MIN_ATTRIBUTE`, `MAX_ATTRIBUTE`, `ATTRIBUTE_STEP`): the physical `strength, speed, stamina, endurance, chin` (labels in `PHYSICAL_ATTRIBUTE_FIELDS`) and the punches `jab, cross, lead_hook, rear_hook, lead_uppercut, rear_uppercut` (`PUNCH_ATTRIBUTE_FIELDS`). `attribute_field(label)` turns a label into its field name (`"Lead Hook"` -> `lead_hook`). Whole numbers are accepted (7 means 7.0); values are stored as REAL, which is exact for halves.

Storage and pre-fight rules are the same as tendencies (5.12): an **append-only history**; a baseline from the last in-game year (`AttributesBaseline(loaded, has_recent_record, latest_recorded_on)`, else every value 0.5); **red** for a value outside the range or off the half steps, or an unchanged form with no recent record; **amber** for an unchanged recent record; **green** for a valid change. No floor: attributes may go down. The table repeats the rule in a CHECK (`x BETWEEN 0.5 AND 10.0 AND x / 0.5 = CAST(x / 0.5 AS INTEGER)`).

The UI's bar colours (red below 4.0, amber 4.0 to 7.0, green 7.5 to 9.5, dark green at 10.0) are display only and live in `prefight_data_tab.py` (`ATTRIBUTE_BANDS`).

| Method | What it does |
|---|---|
| `add_attributes(fighter_id: int, values: Attributes) -> int` | Append a snapshot stamped with the current in-game date and today's real date; returns `attribute_id`. |
| `get_attributes(fighter_id: int) -> Attributes \| None` | The newest snapshot, or `None` if none was ever recorded. |
| `star_rating(attributes: Attributes) -> float` (module function) | Matchmaking stars: the 11 attributes summed, divided by `STAR_DIVISOR` (17.5), capped at `MAX_STARS` (6); fractional (3.6 = three stars and 60% of the fourth). 105 points (an average of 9.5) is the full six. |
| `get_prefight_attributes_baseline(fighter_id: int) -> AttributesBaseline` | What the pre-fight form starts from: the snapshot from the last in-game year, else all 0.5. |
| `evaluate_attributes_update(baseline: AttributesBaseline, current: Attributes) -> dict` | The red/amber/green verdict: `{state, reason}`. Pure. |
| `get_attributes_history(fighter_id: int) -> list[dict]` | Every snapshot of one fighter, oldest first. |

### 5.15 Pre-fight profile: the tale of the tape

Nothing is entered: for a bout and one of its fighters the API reads a `FighterProfile`:

- `wins, losses, draws, ko_wins` from the fighter's record (`is_debut` is true for 0-0-0);
- `weight_lbs`, `reach_in` from the fighter;
- `age_months`: completed months between the birthdate and the current in-game date (`format_age(months)` gives "31 years, 8 months");
- `rank` (1-10, or `None`), `is_champion` and `ranking_id` from the **latest ranking snapshot of the bout's division** (by game year and month). Belts change hands at most once a month, so that snapshot is trusted; the live `champion` table is not used.

`get_prefight_profile_baseline(bout_id, fighter_id)` returns a `ProfileBaseline(bout_id, fighter_id, current, problems, saved, saved_on, division_label)`: `current` as read now (or `None`, with `problems`), the newest profile already saved for this bout and fighter, and a label such as "Welterweight rankings, January 1990". `evaluate_profile(baseline)`: **red** if `current` can't be read (no record row, fighter not in the bout); **amber** if the saved profile equals `current`; otherwise **green**. Saving (through `save_prefight_data(..., profile_updates=[(bout_id, fighter_id), ...])`) re-reads the profile inside the transaction and appends a row to `prefight_profiles`, stamped with both dates. Profiles belong to the bout: cancelling the bout deletes them.

| Method | What it does |
|---|---|
| `get_prefight_profile_baseline(bout_id: int, fighter_id: int) -> ProfileBaseline` | The profile as read now, and the newest one saved for this bout. |
| `evaluate_profile(baseline: ProfileBaseline) -> dict` | The red/amber/green verdict: `{state, reason}`. Pure. |
| `get_bout_profiles(bout_id: int) -> list[dict]` | Every profile saved for a bout, oldest first. |
| `get_fighter_profiles(fighter_id: int) -> list[dict]` | Every profile saved for a fighter, oldest first. |

### 5.16 A bout's pre-fight data (`bout_prefight`)

Career statistics, tendencies, skills and attributes are kept per **fighter** and reused while recent (amber writes no row), so on their own they don't say which bout they belong to. `bout_prefight` maps each (bout, fighter) to the exact rows used: `profile_id, attribute_id, skill_id, tendency_id, career_stat_id`, stamped with the in-game and real date of the save. One row per bout and fighter (UNIQUE); saving the bout again updates it, and the rows it pointed at before stay in their tables. It cascades with the bout (cancelling a bout removes its links and profiles; the fighters' section rows stay).

`save_bout_prefight(bout_id, sheets)` is what the pre-fight tab's Save calls. `sheets` maps **both** fighters of the bout (and only them) to a `PrefightSheet(career, tendencies, skills, attributes)` with everything on the form. In one transaction it:

1. checks the bout is on a card (status `evented`, or `meta` later);
2. evaluates every section of both fighters with its own rules (including the profile); **any red refuses the whole save**, listing each problem with its corner;
3. writes the **green** sections; for **amber** ones reuses the fighter's newest row (amber guarantees it is the recent, unchanged one); writes the profile if it changed;
4. creates or updates the link rows.

It returns `{changed, fighters: {fighter_id: {written: [sections], reused: [sections], bout_prefight_id}}}`; `changed` is False when everything was amber and the bout was already linked to those rows.

| Method | What it does |
|---|---|
| `get_prefight_bouts() -> list[dict]` | Bouts waiting for pre-fight data (`evented`), card by card (soonest first), each card in running order; keys as `get_card_for_date`'s bouts (with `category`). |
| `save_bout_prefight(bout_id: int, sheets: dict[int, PrefightSheet]) -> dict` | Save a bout's pre-fight data for both fighters and link the bout to the rows used (above). |
| `get_bout_prefight(bout_id: int) -> list[dict]` | One dict per fighter (red corner first): the link row's columns, `corner`, and the linked rows under `profile`, `attributes`, `skills`, `tendencies`, `career_statistics`. Empty if never saved. |



### 5.17 Results (the `completed` stage)

A result is recorded **on the day of the bout only** (in-game date = `bout_date`), for a bout that is on a card (`evented` or `meta`) and not completed. `record_bout_result(bout_id, BoutResult)` validates everything (every problem joined in one `ValueError`), then in one transaction stores the result and its details, updates both fighters' **records** (winner +1 win and +1 KO win for KO/TKO, loser +1 loss, or +1 draw each; a deleted record row is recreated), writes the **post-bout career statistics, tendencies and skills** (below) and sets the bout to `completed`. It returns `{career_statistics: {fighter_id: new id or skip reason}, tendencies: {...}, skills: {...}}`. One result per bout; there is no undo yet.

**Input** (`BoutResult`): `mode` (`RECORDING_MODES`: SPECTATE, TOTAL, SIMULATED), `clock_speed` (`CLOCK_SPEEDS`: NORMAL or DOUBLE, default `DEFAULT_CLOCK_SPEED` = DOUBLE; required for SPECTATE/TOTAL, saved as none for SIMULATED; `ROUND_SECONDS` = 60 / 30 real seconds per round), `winner_fighter_id` (None for a draw), `method` (`WIN_METHODS` UD/SD/MD/KO/TKO, or `DRAW`), `draw_type` (DRAW only and required, in every mode: `DECISIONS` UD = unanimous draw, SD = split draw, MD = majority draw), `end_round` (KO/TKO), `stoppage_time_cs` (KO/TKO, not SIMULATED; hundredths of a second within the round, 0 to `ROUND_LENGTH_CS` = 3 minutes; `parse_stoppage_time("1'42\"05")` / `format_stoppage_time`), `tko_reason` (`TKO_REASONS`, optional), `scorecards` (`ScoreCard(judge, round, red, blue)`, round None = a judge's totals), `punches` (`PunchStats(fighter_id, round, counts={field: (landed, thrown)}, knockdowns)`), `aftermath` (`Aftermath(fighter_id, prize_money, fans, xp, tendency_changes)`; `fans` is the fighter's new total fan count after the bout, not the gain).

**Rules** (`validate_bout_result` lists them without saving):

| Part | SPECTATE | TOTAL | SIMULATED |
|---|---|---|---|
| Result | winner or draw; method; KO/TKO round 1..scheduled **and** stoppage time; decisions go the distance | same | same, but **no** stoppage time |
| Scorecards | judges 1-3 x every completed round (decision: all; stoppage in N: 1..N-1); 0-10, one fighter 10 | one totals row per judge, each 0..10 x completed rounds | none |
| Decision vs cards | must agree: `decision_from_cards` returns `(decision, side)`: wins UD 3-0, SD 2-1, MD 2-0 + one even; draws (side None) UD all even, SD 1-1 + one even, MD two even + one | same | not checked |
| Punches | both fighters x rounds 1..reached; landed <= thrown per field; the six `PUNCH_TYPES` add up to the two `PUNCH_TARGETS` (head + body), for landed and for thrown; knockdowns >= 0 | one totals row per fighter, same sums | none |
| Knockdowns vs cards | every scored round where one fighter went down n more times: every judge scores it 10-(9-n) to the other fighter (10-8, 10-7; `knockdown_score(red_down, blue_down)`); equal numbers cancel out; the stopped round has no scores | not checked (no rounds) | not checked |
| 3 knockdown rule | loser down 3+ times in the final round | 3+ in total | not checked |
| Aftermath | both fighters; prize money 0-`MAX_PRIZE_MONEY` (1000); fans, XP >= 0; a change for each of `AFTERMATH_TENDENCIES` | same | none |

`PUNCH_FIELDS` = jab, cross, lead_hook, rear_hook, lead_uppercut, rear_uppercut, head, body, counter. `PUNCH_TYPES` are the first six, `PUNCH_TARGETS` head and body; counter is in neither sum (it is how a punch was thrown). `card_totals(scorecards)` gives `{judge: (red, blue)}`.

**Post-bout records** (`api/post_bout.py`; SPECTATE and TOTAL only). Each fighter gets three new rows, dated fight night, each built on the fighter's **newest** row of that kind: **career statistics** = that row plus `punches_thrown`/`punches_landed` + head + body thrown/landed (summed over the rounds); `punches_taken` + the opponent's head + body landed; `knockdowns` + the opponent's `knockdowns` (times the opponent went down); `times_knocked_down` + his own; for a title bout, judged by the belt holder at the time (`champion` table): champion wins -> `titles_defended` + 1, challenger wins or the belt was vacant -> the winner's `titles_won` + 1, a draw -> nothing; `total_fans` = the aftermath's `fans` (a new total). **Tendencies** = that row with the five `AFTERMATH_TENDENCIES` moved by the aftermath changes, clamped to 0-100 (the half-specific ones carry over). **Skills** = that row plus the aftermath's `xp` (`gain_xp`): XP may fill the bar exactly (`max_xp_for_level(level)`), XP past it moves the fighter up one level and carries the rest over (repeating for big gains; level 0 with 80 XP + 50 -> level 1 with 30), reaching level 10 leaves the bar full at 1000 (the extra is lost); signature traits carry over. Tendencies and skills rows are written **even when nothing changes** (0 XP, no tendency moved, level 10), so the next bout finds a current row. **Which newest row counts** (each kind judged on its own): if the fighter has an earlier recorded bout (any mode, before this bout's date), the newest row must be dated from that **last fight date up to the day before** this bout; a row this bout's pre-fight save reused as unchanged (amber) counts as dated on that save. Older: skipped ("the newest record (date) is older than the last fight (date), so it may be out of date"); added on fight day: skipped. With **no earlier recorded bout** (a debut, or a fighter signed with a record before results were tracked) the newest row counts whatever its date; with no row at all, career statistics and skills start from zero / level 0 for a true debut (0-0-0 before this bout), otherwise (and tendencies always) that part is skipped ("no earlier ... record to start from"). Signing writes an all-zero career statistics row, so career statistics always have one. Pre-fight data is not required. SIMULATED: nothing ("a simulated bout records no fight data").

| Method | What it does |
|---|---|
| `get_result_cards() -> list[dict]` | Every card, newest first: `card_date, headline, bout_count, open_count` (bouts without a result). |
| `get_results_status(card_date: date) -> tuple[bool, str]` | `(open, message)`: open only when the in-game date is the card date. |
| `validate_bout_result(bout_id: int, result: BoutResult) -> list[str]` | Every problem with a result, without saving (the day rule is checked only when saving). |
| `record_bout_result(bout_id: int, result: BoutResult) -> dict` | Save the result, update both records, write the post-bout career statistics, tendencies and skills, complete the bout (one transaction); returns what was written or skipped per fighter. |
| `get_recent_results(fighter_id: int, limit: int=3) -> list[dict]` | A fighter's last `limit` recorded results, newest first (W/L/D, method, opponent, date). Fights from before results were recorded aren't known one by one. |
| `get_bout_result(bout_id: int) -> dict \| None` | The result row plus `scorecards`, `punches` and `aftermath` (lists of rows), or `None`. |

---

## 6. Return shapes

Every method returns plain dicts (or lists of them) with exactly these keys. Dates inside dicts are ISO strings. "(n)" marks a value that can be `None`.

**Fighter** (`get_fighter`, `list_fighters`): `fighter_id, first_name, last_name, nickname (n), nickname_placement (n), hometown, country, country_name, birthdate, weight_lbs, weight_class_id, weight_class, reach_in, stance, style, signed_in_game_date, created_real_date, retired_in_game_date (n), retired_real_date (n), is_active (0/1), record_id (n), wins (n), ko_wins (n), losses (n), draws (n)`. The record fields are `None` if the record row was deleted.

**Fighter search row** (`search_fighters`): `fighter_id, first_name, last_name, retired_in_game_date (n)`.

**Weight class**: `weight_class_id, name, max_weight_lbs (n), min_weight_lbs, fighter_count`; `get_weight_class_for` returns just `weight_class_id, name, max_weight_lbs (n)`.

**Country**: `a2, name`. **Arena**: `arena_id, arena_name, country, country_name, city, capacity, founded`.

**Belt** (`get_champions`, `get_champion`, `get_belts_held`): `weight_class_id, weight_class, fighter_id (n), fighter_name (n)`.

**Fighter record row**: `record_id, fighter_id, wins, ko_wins, losses, draws`.

**Pending bout** (`get_pending_bouts`): `bout_id, status, bout_date, scheduled_rounds, is_championship (0/1), weight_class, red_fighter_id, blue_fighter_id, red_name, blue_name`.

**Bout eligible for a corner** (`get_eligible_fighters`): `fighter_id, first_name, last_name, nickname (n), nickname_placement (n), birthdate, country, booked_bout_date (n: the date of a bout not yet completed; None = free to book), wins, ko_wins, losses, draws`. **Recent result** (`get_recent_results`): `bout_id, bout_date, outcome ('W'/'L'/'D'), method, draw_type (n), end_round, scheduled_rounds, opponent_id, opponent_name, opponent_country`.

**Championship status**: `allowed, reason, champion_id (n), champion_name (n)`.

**Career statistics row** (`get_career_statistics_history`): `career_stat_id, fighter_id, punches_thrown, punches_landed, punches_taken, knockdowns, times_knocked_down, titles_won, titles_defended, total_fans, recorded_in_game_date, recorded_real_date`. `get_career_statistics` returns a `CareerStatistics` with the eight numbers instead.

**Pre-fight career statistics**: `PrefightBaseline(loaded: CareerStatistics, latest: CareerStatistics, has_recent_record: bool, latest_recorded_on: str | None, is_debut: bool)`; `evaluate_career_update` returns `{state, reason}`.

**Tendencies row** (`get_tendency_history`): `tendency_id, fighter_id`, the nine `TENDENCY_FIELDS`, `recorded_in_game_date, recorded_real_date`. **Pre-fight tendencies**: `TendencyBaseline(loaded: Tendencies, has_recent_record: bool, latest_recorded_on: str | None)`; `evaluate_tendency_update` returns `{state, reason}`.

**Skills row** (`get_skills_history`): `skill_id, fighter_id, level, xp, trait_1, trait_1_level, trait_1_xp, ... trait_4_xp` (`None` for an empty slot), `recorded_in_game_date, recorded_real_date`. **Pre-fight skills**: `SkillsBaseline(loaded: Skills, has_recent_record: bool, latest_recorded_on: str | None)`.

**Attributes row** (`get_attributes_history`): `attribute_id, fighter_id`, the eleven `ATTRIBUTE_FIELDS` (floats), `recorded_in_game_date, recorded_real_date`. **Pre-fight attributes**: `AttributesBaseline(loaded: Attributes, has_recent_record: bool, latest_recorded_on: str | None)`.

**Profile row** (`get_bout_profiles`, `get_fighter_profiles`): `profile_id, bout_id, fighter_id, wins, losses, draws, ko_wins, weight_lbs, reach_in, age_months, rank (n), is_champion (0/1), ranking_id (n), recorded_in_game_date, recorded_real_date`. **Pre-fight profile**: `FighterProfile(wins, losses, draws, ko_wins, weight_lbs, reach_in, age_months, rank, is_champion, ranking_id)` and `ProfileBaseline` (see 5.15).

**Bout pre-fight** (`get_bout_prefight`): `bout_prefight_id, bout_id, fighter_id, corner ('red'/'blue'), profile_id, attribute_id, skill_id, tendency_id, career_stat_id, recorded_in_game_date, recorded_real_date`, plus `profile`, `attributes`, `skills`, `tendencies`, `career_statistics` (each the linked row as a dict). **Save result** (`save_bout_prefight`): `changed`, `fighters: {fighter_id: {written, reused, bout_prefight_id}}`.

**Bout result** (`get_bout_result`): `bout_id, recording_mode, winner_fighter_id (n), method, end_round, stoppage_time_cs (n), tko_reason (n), recorded_in_game_date, recorded_real_date, draw_type (n)`, plus `scorecards` (rows: `scorecard_id, bout_id, judge, round (n = totals), red_score, blue_score`), `punches` (rows: `punch_stat_id, bout_id, fighter_id, round (n = totals)`, `<field>_landed` and `<field>_thrown` for each of `PUNCH_FIELDS`, `knockdowns`) and `aftermath` (rows: `aftermath_id, bout_id, fighter_id, prize_money, fans, xp`, `<tendency>_change` for each of `AFTERMATH_TENDENCIES`). **Result cards** (`get_result_cards`): `card_date, headline, bout_count, open_count`.

**Card dates** (`get_card_dates`): `bout_date, scheduled_count, has_card`. **Scheduled bout for a date** (`get_scheduled_bouts_for_date`): `bout_id, status, bout_date, scheduled_rounds, is_championship, weight_class_id, weight_class, red_fighter_id, blue_fighter_id, red_name, blue_name, red_last_name, blue_last_name`.

**Card** (`get_card_for_date`): `card_id, card_date, headline, slogan (n), arena_id, arena_name, city, country, capacity, bouts` where each bout has the scheduled-bout keys above plus `category, card_position`, in running order.

**Venue options** (`get_venue_options`): `total_fans, fans (list of {fighter_id, fighter_name, fans}), mode ("sellout" or "smallest"), options (list), red_country, blue_country`; each option is an arena (`arena_id, arena_name, city, country, country_name, capacity, founded`) plus `why` (list of strings).

**Ranking overview** (`get_ranking_overview`): `open, message, year (n), month (n), month_label, divisions (list of {weight_class_id, name, recorded})`. **Ranking header** (`get_rankings`): `ranking_id, weight_class_id, weight_class_name, game_year, game_month, month_label, recorded_in_game_date, recorded_real_date, champion_fighter_id (n), champion_name (n)`. **Ranking** (`get_ranking`): the header keys plus `entries`, each `rank, fighter_id, fighter_name, wins, ko_wins, losses, draws, belts` (belts = list of division names). **Previous ranking** (`get_previous_ranking`): `ranking_id, month_label, entries`, each `rank, fighter_id, fighter_name, is_active, in_division, weight_lbs`. **Rankable fighter** (`get_ranking_eligible_fighters`): `fighter_id, first_name, last_name, nickname (n), nickname_placement (n), weight_lbs, weight_class, wins, ko_wins, losses, draws`. **Ranking division** (`get_ranking_divisions`): `weight_class_id, weight_class_name`.

**P4P overview**: `open, message, year (n), month (n), month_label, recorded`. **P4P header** (`get_p4p_rankings`): `p4p_ranking_id, game_year, game_month, month_label, recorded_in_game_date, recorded_real_date`. **P4P ranking** (`get_p4p_ranking`): header keys plus `entries`, each `rank, fighter_id, fighter_name, weight_class_id, weight_class_name, wins, ko_wins, losses, draws, belts`. **Previous P4P**: `p4p_ranking_id, month_label, entries` (each `rank, fighter_id, fighter_name, is_active`).

**Gym** (`get_gyms`, `get_gym`): `gym_id, gym_name, country, country_name, strength, training_coach, conditioning_coach, fight_promoter, active_contracts`. **Contract** (`get_contracts`, `get_active_contract`): `contract_id, fighter_id, fighter_name, gym_id, gym_name, gym_country, signed_in_game_date, signed_real_date, expires_in_game_date, terminated_in_game_date (n), terminated_real_date (n), status`. **Contractable fighter**: `fighter_id, first_name, last_name, nickname (n), nickname_placement (n), weight_class`.

**Comparison stats** (`comparison_stats(eligible_fighter_row, today)`): `age_years, age_months, wins, ko_wins, ko_pct, losses, draws`.

---

## 7. Database

The whole program stores its data in one SQLite file, `data/prizefighters.db`, created by `api/database.py`. Opening a connection always sets `PRAGMA foreign_keys = ON`.

### Tables

| Table | Holds | Notable rules (in the schema itself) |
|---|---|---|
| `game_state` | The single row with the current in-game date. | `id` is always 1. |
| `countries` | Mirror of `countries.csv`. | `a2` has length 2. |
| `weight_classes` | Divisions: `weight_class_id, name, max_weight_lbs`. | `name` unique; `max_weight_lbs` unique (NULL = no limit). Minimum is not stored. |
| `fighters` | Every fighter, active or retired. | Unique (first name, last name, birthdate); stance/style/placement lists; nickname and placement both set or both NULL; retirement dates both set or both NULL; foreign keys to `countries` and `weight_classes`. |
| `records` | One professional record per fighter (`wins, ko_wins, losses, draws`). | `fighter_id` unique (one-to-one); all >= 0; `ko_wins <= wins`; cascades with the fighter. |
| `champion` | One belt per weight class; `fighter_id` NULL = vacant. | Primary key is the weight class; cascades when the class is deleted. |
| `belt_history` | Append-only log of every belt change: `weight_class_id` (NULL once the class is deleted), `weight_class_name` (copied), `fighter_id`, `event` (`CROWNED`/`VACATED`), `reason`, `in_game_date`, `real_date`, `inferred`. | `reason` NULL for CROWNED, one of `VACATE_REASONS` for VACATED; `inferred` 0/1. Index on (weight_class_id, belt_event_id). |
| `bouts` | Every bout and its stage. | `status` in (`scheduled`, `evented`, `meta`, `completed`); rounds in (3,4,6,8,10,12); red != blue; a title bout must be 12 rounds. |
| `career_statistics` | Append-only snapshots of the eight career numbers. | All >= 0; `punches_landed <= punches_thrown`; cascades with the fighter. |
| `rankings`, `ranking_entries`, `ranking_entry_belts` | Monthly division snapshots (header, ranked fighters with the record then, belts held then). | One per (division id, game year, game month); rank 1-10, unique per ranking and fighter; **no foreign key to `weight_classes`** and the names are copied. |
| `p4p_rankings`, `p4p_ranking_entries`, `p4p_entry_belts` | Monthly pound-for-pound snapshots. | One per (game year, game month); rank 1-15; each entry stores the fighter's division (id + name) at the time, no foreign key to `weight_classes`. |
| `arenas` | Mirror of `arenas.csv`. | `arena_id` comes from the CSV; capacity > 0; founded 1000-2100; country is a foreign key. |
| `cards`, `card_bouts` | An event (one per date) and the bouts on it. | `card_date` unique; a bout is on at most one card; positions unique per card; partial unique indexes allow only one `MAIN` and one `COMAIN` per card. |
| `tendencies` | Append-only snapshots of the nine fighting tendencies. | Each value 0-100 (no default); cascades with the fighter. |
| `skills` | Append-only snapshots of level, XP and the four signature-trait slots. | XP within the level's bar, 1000 at level 10; trait names per group; no gaps; trait level 1-5, XP 0-10, 10 at level 5; a slot's three columns all set or all NULL; cascades with the fighter. |
| `attributes` | Append-only snapshots of the eleven physical and punch ratings. | Each REAL value 0.5-10.0 on a half step; cascades with the fighter. |
| `bout_results` | One result per bout: mode, winner (NULL = draw), method, end round, stoppage time (hundredths), TKO reason, both dates, draw type. | Draw <-> no winner; time only for KO/TKO; reason only for TKO; draw type (UD/SD/MD) only for a draw; cascades with the bout. |
| `bout_scorecards` | Judge x round scores (round NULL = totals). | Judges 1-3; per-round scores <= 10; one row per judge and round, one totals row per judge (partial unique indexes). |
| `bout_punch_stats` | Fighter x round punches (round NULL = totals): landed/thrown per field, knockdowns. | Every value >= 0 and landed <= thrown per field; one row per fighter and round (partial unique indexes). |
| `bout_aftermath` | Per fighter: prize money, fans, XP, five tendency changes. | Prize money 0-1000; fans, XP >= 0; one row per bout and fighter. |
| `bout_prefight` | Which exact pre-fight rows each bout used, per fighter. | One row per (bout, fighter); foreign keys to the five section tables; cascades with the bout. |
| `prefight_profiles` | The tale of the tape per bout and fighter, copied at the pre-fight save. | Record numbers >= 0, KO <= wins, age in months >= 0, rank 1-10 or NULL, `ranking_id` without a foreign key (snapshots can be deleted); cascades with the bout. |
| `gyms` | Boxing gyms. | `gym_name` unique; strength list; three ratings 0-10. |
| `contracts` | Fighter-gym contracts (kept as history). | Expiry after signing; termination dates both set or both NULL and within the contract's life. `status` is derived at query time. |

### How they connect

```
countries --< fighters >-- weight_classes --< bouts >-- (red/blue) fighters
    |            |  \                  |                          |
    |            |   `-- records       `-- champion (one row per class, fighter_id may be NULL)
    |            |   `-- career_statistics (many rows per fighter)
    |            |   `-- tendencies (many rows per fighter)
    |            |   `-- skills (many rows per fighter)
    |            |   `-- attributes (many rows per fighter)
    |            |   `-- prefight_profiles (per bout) >-- bouts
    |            |   `-- bout_prefight (per bout: points at the profile, attributes, skills, tendencies and career rows used) >-- bouts
    |            `-- contracts >-- gyms >-- countries
    `--< arenas >-- cards --< card_bouts >-- bouts
rankings --< ranking_entries --< ranking_entry_belts      (history: no FK to weight_classes)
p4p_rankings --< p4p_ranking_entries --< p4p_entry_belts  (history: no FK to weight_classes)
```

### Patterns used

- **Derived, not stored**: a weight class's minimum; a contract's status; whether a fighter is active (`retired_in_game_date IS NULL`).
- **Append-only history**: `career_statistics`, and the snapshot tables (a snapshot can only be deleted whole, to record a month again).
- **Snapshots copy what mattered at the time** (records, belts, divisions, names) so later changes never rewrite the past.
- **Two dates everywhere**: `*_in_game_date` and `*_real_date`.
- **CSV-synced reference data**: countries and arenas are upserted from files at startup and never deleted by the sync.
- **Partial unique indexes** express "at most one MAIN per card" in the schema.

### Schema versions and migrations

`PRAGMA user_version` stores the schema version. `api/database.py` holds the current version (`SCHEMA_VERSION`, now **18**), the full current schema (used only for brand-new databases) and `_migrate(conn, version)` for upgrades.

| Version | Added |
|---|---|
| 1 | `fighters`, `countries`, `weight_classes`, `game_state` |
| 2 | `records` (existing fighters got an all-zero record) |
| 3 | `fighters.retired_in_game_date`, `retired_real_date` (existing fighters are all active) |
| 4 | `champion` (a vacant belt per class), `bouts` |
| 5 | `career_statistics` (no back-fill on purpose) |
| 6 | CHECK `punches_landed <= punches_thrown` (table rebuilt; refuses to upgrade if a row already breaks it) |
| 7 | `rankings`, `ranking_entries`, `ranking_entry_belts` |
| 8 | `p4p_rankings`, `p4p_ranking_entries`, `p4p_entry_belts` |
| 9 | `arenas` |
| 10 | `cards`, `card_bouts` |
| 11 | `gyms`, `contracts` |
| 12 | `tendencies` (no back-fill) |
| 13 | `skills` (no back-fill) |
| 14 | `attributes` (no back-fill) |
| 15 | `prefight_profiles` (no back-fill) |
| 16 | `bout_prefight`, back-filled from saved profiles: each linked to the newest row of each section recorded on or before the profile's in-game date (skipped if a section has none) |
| 17 | `bout_results`, `bout_scorecards`, `bout_punch_stats`, `bout_aftermath` (no back-fill) |
| 18 | `bout_results.draw_type` (added by `ALTER TABLE` in new databases too, so both schemas match); earlier draws get their kind from their judges' totals, a simulated draw stays NULL |
| 19 | `belt_history`; back-fill: one `CROWNED` row (`inferred` = 1) per current champion, dated by the first of the newest unbroken run of monthly ranking snapshots naming them champion (that snapshot's in-game and real dates), else the in-game date and real date of the upgrade. No earlier changes are invented. |
| 20 | `belt_history.bout_id` (added by `ALTER TABLE` in new databases too, so both schemas match). Repair: before v20 a title bout's result didn't crown its winner, so for each division whose belt is vacant and has no belt history, its completed title bouts are replayed in date order: each new winner `CROWNED` (the holder they beat `VACATED`/`REPLACED`), linked to the bout, dated the bout day with the real date the result was saved; draws change nothing; the last winner becomes champion unless they have retired since (then `VACATED`/`RETIRED` on their retirement date, belt vacant). Adds rows only. |
| 21 | `bout_results.clock_speed` (`NORMAL` / `DOUBLE`, NULL for SIMULATED; added by `ALTER TABLE` in new databases too). Back-fill: every SPECTATE/TOTAL result saved before is `DOUBLE` (the game's default, which all of them were played at); SIMULATED stays NULL. |

How `initialize()` works: version 0 (new file) runs the full schema; a lower version runs `_migrate`, which opens one transaction (`BEGIN`), applies each `if version < n:` step in order, sets `user_version`, and commits with the rest. A failure rolls the whole upgrade back. After migrating it makes sure every weight class has a belt and the `game_state` row exists. A **fresh database and a migrated one must end up with identical schemas**: the table SQL for each step is shared between the full schema and `_migrate` (constants such as `_GYMS_SQL`), and this has been checked by comparing `sqlite_master` text. SQLite cannot add a table-level CHECK with `ALTER TABLE`; version 6 shows the pattern for that (rename, recreate, copy, drop, re-index, with a pre-check of the data). `_check_columns` stops startup with a clear message if `CAREER_STAT_FIELDS`, `TENDENCY_FIELDS`, `SKILL_COLUMNS` or `ATTRIBUTE_FIELDS` gains a field its table does not have.

---

## 8. Data files

All in `data/` (the folder is the `data_dir` argument of `PrizefighterAPI`).

| File | Required | Format |
|---|---|---|
| `countries.csv` | yes | Header row, then `A-2 code,Country name` (only the first two columns are read). |
| `country_flags/<A2>.png` | no | One image per country code; missing ones only log a warning. |
| `arenas.csv` | yes | `arena_id,arena_name,country,city,capacity,founded`, e.g. `1,Madison Square Garden,US,New York,20789,1968`. |
| `prizefighters.db` | created | The SQLite database. Keep it out of git (`data/*.db` in `.gitignore`) unless you mean to publish your data. |

---

## 9. Module map

| File | Responsibility |
|---|---|
| `PrizeFighterAPI.py` | The facade (section 1) and the list of things the UI may import (`__all__`). |
| `database.py` | Paths, connections (`connection(path)`), the full schema, migrations, seed data. |
| `game_calendar.py` | Pure calendar rules (section 4). No database. |
| `game_state.py` | Reading/writing/advancing the in-game date. |
| `countries.py`, `arenas.py` | The two CSV files: loading, validating, syncing, listing. |
| `weight_classes.py` | Class lookup, derived minimums, add/update/delete rules. |
| `fighters.py` | `NewFighter`, validation, sign/update/retire/reinstate, name and age helpers, search. |
| `records.py` | `FighterRecord` and record CRUD. |
| `career_statistics.py` | `CareerStatistics`, snapshots, the pre-fight baseline, indicator rules and save. |
| `tendencies.py` | `Tendencies`, `TENDENCY_PAIRS`, snapshots, the pre-fight baseline, indicator rules and save. |
| `attributes.py` | `Attributes`, the two label lists, the half-step rule, snapshots, the pre-fight baseline, indicator rules and save. |
| `advance.py` | What must be done before leaving today (rankings, pre-fight data, results), and the checked one-step advance. |
| `post_bout.py` | The career statistics, tendencies and skills (XP) written after a bout, and when they are skipped. |
| `results.py` | `BoutResult` and its parts, every result rule, the card verdict, stoppage times, saving (records, `completed`) and reading results. |
| `bout_prefight.py` | `PrefightSheet`, saving a bout's pre-fight data for both fighters (write green, reuse amber) and linking the bout to the rows used. |
| `profiles.py` | `FighterProfile`, `format_age`, reading the tale of the tape, the latest-ranking rule, saving per bout. |
| `skills.py` | `Skills`, `SignatureTrait`, `SIGNATURE_TRAIT_GROUPS`, the XP rules, snapshots, the pre-fight baseline, indicator rules and save. |
| `champions.py` | Belts: list, vacate, set, vacate-on-retirement. |
| `bouts.py` | `NewBout`, scheduling rules, title eligibility, pending list, cancel, comparison stats. |
| `cards.py` | Cards: dates, scheduled lists, headline, venue algorithm, save/delete. |
| `rankings.py`, `p4p_rankings.py` | Monthly snapshots (division and pound-for-pound). |
| `gyms.py`, `contracts.py` | Gyms and gym contracts. |

Each module takes an open `sqlite3.Connection` as its first argument and knows nothing about the facade; only the facade opens connections and reads "today".

---

## 10. Testing

Everything below works without PySide6 or a display and never touches the real `data/` folder.

**Make a throwaway tracker** (this is what the tests do):

```python
import tempfile
from pathlib import Path
from api.PrizeFighterAPI import PrizefighterAPI

root = Path(tempfile.mkdtemp())
(root / "country_flags").mkdir()
(root / "countries.csv").write_text("A-2,CountryName\nUS,United States\nPH,Philippines\n")
(root / "arenas.csv").write_text("arena_id,arena_name,country,city,capacity,founded\n1,US Garden,US,New York,20000,1968\n")
api = PrizefighterAPI(root)
```

**What is in `tests/`:**

- `tests/helpers.py`: the `World` class (a throwaway tracker with helpers to sign fighters and schedule bouts) and small result printers.
- `tests/test_arena_selector.py`: 21 hand-checked cases for the venue algorithm. `python tests/test_arena_selector.py` (add `--quiet`, or `-k name`).
- `tests/test_tendencies.py`: 12 cases for tendencies: the red/amber/green rules, the one-year window (including exactly one year), saving and refusing, atomic saves with career statistics, validation, the database CHECK, and upgrading from version 11 and from version 1. `python tests/test_tendencies.py` (add `--quiet`, or `-k name`).
- `tests/test_skills.py`: 10 cases for skills: XP bar lengths and limits, trait rules, the indicator, round-tripping traits, the one-year window, refused and atomic saves, the database CHECKs, and upgrading from version 12 and from version 1. `python tests/test_skills.py`.
- `tests/test_attributes.py`: 8 cases for attributes: the field lists, the half-step rule, the indicator, saving and history, the one-year window, refused and atomic saves, the database CHECK, and upgrading from version 13 and from version 1.
- `tests/test_compubox.py`: 11 cases for `analysis/compubox.py`, on invented reports in CompuBox's layout (no real report in the repository): an early stoppage whose unfought rounds read `-/-` (3 of 12) with a name wrapped over two lines (final report and round tables), a stoppage (winner, MM/DD/YY date, place, rounds, final report with body punches), a draw, a winner named second in the tables, rows wrapped onto a second line, the consistency checks, a non-report, the per-round rows, the printout, and reading real PDF files (made with reportlab when installed) while skipping broken ones.
- `tests/test_medical_suspension.py`: 5 cases: a KO loss suspends until exactly day 28 (the bout date counts, not the booking day) and the winner is free; TKO counts, a decision or a draw doesn't (SIMULATED results too); editing a bout into the suspension is refused; only the last bout counts; the flag and the number of days.
- `tests/test_update_bout.py`: 7 cases: date, rounds and a replacement corner change in place; swapping corners; other bookings and other title bouts still clash, the bout's own don't; the division is locked; only `scheduled` bouts, only on a Monday or Friday; the usual rules still apply and a refused update changes nothing.
- `tests/test_belt_history.py`: 12 cases: a title bout crowns its winner (vacant belt, a defence, a draw, a challenger beating the champion, all linked to the bout); a non-title bout and a vacant draw crown nobody; the upgrade from version 19 replays past title bouts (a change of champion, a winner who retired since, a division with history left alone); vacating logs both dates; retiring a champion retires and vacates every belt; nothing vacated on a Saturday (a title change is fine; a refused retirement leaves no trace); no-change `set_champion` logs nothing; deleting a division keeps its history; reign lengths; the CHECKs; upgrades from version 18 (back-fill from the rankings, or the upgrade day) and from version 1.
- `tests/test_analysis.py`: 10 cases for the analysis scripts: builds a small league through the API (two divisions, three months of rankings and P4P, two cards with title bouts, pre-fight sheets, results in all three modes, a draw, a title change and defences), runs each sub-analysis and checks the key figures, runs the master script, and checks an empty database, that the connection is read-only, that an older schema version and a missing file are refused.
- `tests/test_results.py` also checks the clock speed (saved, defaulted, refused when unknown, none for SIMULATED) and that the v21 upgrade marks earlier played results DOUBLE.
- `tests/test_post_bout.py`: 12 cases for the post-bout records: the career arithmetic, SPECTATE rounds summed, title defences and wins (champion, challenger, vacant, draw), tendency changes within 0-100, XP into skills (a level-up with the remainder carried, traits kept; 0 XP or level 10 still write a dated row), which row each part builds on (no earlier bout: the newest whatever its date, or zero for a true debut; after a fight: only from that fight to the day before, a reused pre-fight row counting as confirmed; outdated and fight-day rows skipped), the skips (simulated, no pre-fight data, pre-fight data from the Monday), reused amber rows vs a newer record, and the next pre-fight form starting from the new record.
- `tests/test_advance.py`: 6 cases for the Next day rules: a free week, rankings due, pre-fight data on the Friday, results on the Saturday, the skipped fifth-Monday week into a new month, an invalid stored date (and Settings staying unchecked).
- `tests/test_results.py`: 20 cases for results (including knockdowns deciding a round: 10-8, 10-7, cancelling out, not checked in a stopped round or in TOTAL mode) (including a fighter's recent results, newest first): the card verdict (UD/SD/MD wins and draws), draws needing their kind (also simulated), the upgrade from version 17 working out earlier draws, stoppage times, punch types = head + body (per round, in totals, counters excluded), each recording mode, KO in round 3 and round 1, every validation rule, fight night only, records and retiring after a result, the database constraints, and upgrading from version 16 and from version 1.
- `tests/test_bout_prefight.py`: 9 cases for linking: the first save, reuse across two bouts (bout 2 points at bout 1's unchanged rows), saving a bout again, one red section refusing everything, refusals, a cancelled bout, the database constraints, and upgrading from version 15 (with the back-fill) and from version 1.
- `tests/test_profiles.py`: 11 cases for the profile (including debut career statistics): record, weight, reach, age in months, rank and champion from the latest ranking (including a change of champion), red cases, saving and the amber state, atomic saves, a cancelled bout, the database CHECKs, and upgrading from version 14 and from version 1.
- `tests/ui_smoke_test.py` plus `tests/fake_qt/`: builds every tab against a throwaway tracker using a small stand-in for PySide6 (signals fire; labels, spin boxes, combo boxes, tables and message boxes behave like Qt; nothing is drawn). Run with `PYTHONPATH=tests/fake_qt python tests/ui_smoke_test.py` (PowerShell: `$env:PYTHONPATH="tests/fake_qt"; python tests/ui_smoke_test.py`). It then drives the pre-fight Tendencies section (slider and spin box stay in step, indicators, save, clear) the window's date corner (advance, blockers, opening the tab, following Settings), the Results tab (closed before fight night; SPECTATE grids following the result and keeping typed values; landed > thrown refused; TOTAL cards that disagree with a draw refused; SIMULATED; Clear asking first), the Profile section (champion, rank, debut, record colours), the Skills section (debut fighters, XP ranges, the level-10 and trait-level-5 locks, trait groups in order, save) and the Attributes section (0.5 start, snapping to halves, colour bands, save, clear). The bars are painted by hand, which the fake Qt cannot run. It catches wiring mistakes and wrong keys; only the real app shows how a window looks.

**Habits that have worked well:**

- After any rule change, test the failing cases as well as the happy path, and confirm a failed call leaves the database unchanged.
- After any schema change, test *both* upgrade paths: from the previous version and all the way from version 1 (build a current database, drop the newer tables and set `user_version` back), and compare the new tables' SQL with a fresh database's.
- A check that a test can fail: break the code in a copy of the project and see the test notice (done for the venue selector).

---

## 11. Adding a feature: checklist

1. **Decide the data**: new table or new columns; what is derived rather than stored; whether it is history (append-only / snapshot) or current state.
2. **Schema** in `api/database.py`: add the `CREATE TABLE IF NOT EXISTS` text as a constant, include it in `SCHEMA`, bump `SCHEMA_VERSION`, add an `if version < N:` step in `_migrate`, add comments for the new version. Never make a migration destructive. Seed anything new rows need (see the belts seed).
3. **Rules** in a module under `api/`: functions that take a `conn` first, validate everything, collect all problems and raise one `ValueError("\n".join(errors))`; convert expected integrity errors into friendly messages.
4. **Facade** in `PrizeFighterAPI.py`: one method per use case, opening the connection and reading the in-game date there; add new input classes and constants to `__all__`; use the `# --- section ---` comment style (documentation tables are generated from these).
5. **Cross-feature effects**: ask what else must react (retiring a fighter vacates belts and ends contracts; deleting a class deletes its belt; a card save changes bout statuses).
6. **UI** only calls the facade; show `ValueError` messages in a warning box; use a confirmation pop-up for anything hard to undo (type-the-name confirmation for the most destructive).
7. **Test**: the rule paths, atomicity, the two upgrade paths, and the UI with the fake Qt.
8. **Document**: update this file and the README.

---

## 12. Not built yet

- **Results and belts**: a title bout's result does not change the belt yet (`set_champion` is unused); no lineage; no stripping/vacating events. A recorded result can't be corrected or undone. The `meta` status exists but nothing sets it yet.
- **Pre-fight data**: all five sections work, but the pre-fight save does not move the bout to `meta` yet.
- **A log of belt changes** (who vacated or was stripped, when, why).
- **A view of retired fighters**, and a UI for `reinstate_fighter`.
- **Gym effects**: gym strength and ratings are stored but influence nothing.
- **Analysis and prediction** on the collected data (the reason for collecting it).