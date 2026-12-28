from __future__ import annotations
from datetime import date
from pathlib import Path

import logging

from . import advance, arenas, attributes, bout_prefight, bouts, cards, career_statistics, champions, contracts, countries, database, fighters, game_calendar, game_state, gyms, p4p_rankings, profiles, rankings, records, results, skills, tendencies, weight_classes
from .fighters import (
    MAX_REACH_IN,
    MAX_WEIGHT_LBS,
    MIN_REACH_IN,
    MIN_WEIGHT_LBS,
    NICKNAME_PLACEMENTS,
    STANCES,
    STYLES,
    NewFighter,
    age_years_months,
    format_fighter_name,
)
from .bouts import CHAMPIONSHIP_ROUNDS, ROUND_OPTIONS, NewBout, comparison_stats
from .cards import CARD_CATEGORIES, MAX_VENUES
from .gyms import GYM_STRENGTHS, NewGym
from .career_statistics import CAREER_STAT_FIELDS, CareerStatistics, PrefightBaseline, evaluate_update
from .p4p_rankings import MAX_P4P
from .attributes import (
    ATTRIBUTE_FIELDS,
    ATTRIBUTE_STEP,
    MAX_STARS,
    STAR_DIVISOR,
    star_rating,
    MAX_ATTRIBUTE,
    MIN_ATTRIBUTE,
    PHYSICAL_ATTRIBUTE_FIELDS,
    PUNCH_ATTRIBUTE_FIELDS,
    Attributes,
    AttributesBaseline,
    attribute_field,
)
from .bout_prefight import PrefightSheet
from .profiles import FighterProfile, ProfileBaseline, format_age
from .results import (
    AFTERMATH_TENDENCIES,
    DECISIONS,
    DRAW,
    JUDGES,
    MAX_PRIZE_MONEY,
    PUNCH_FIELDS,
    PUNCH_LABELS,
    PUNCH_TARGETS,
    PUNCH_TYPES,
    RECORDING_MODES,
    CLOCK_SPEEDS,
    DEFAULT_CLOCK_SPEED,
    ROUND_SECONDS,
    ROUND_LENGTH_CS,
    STOPPAGES,
    TKO_REASONS,
    WIN_METHODS,
    Aftermath,
    BoutResult,
    PunchStats,
    ScoreCard,
    card_totals,
    decision_from_cards,
    describe_decision,
    format_stoppage_time,
    knockdown_score,
    parse_stoppage_time,
)
from .skills import (
    MAX_LEVEL,
    MAX_TRAIT_LEVEL,
    MAX_TRAIT_XP,
    MIN_LEVEL,
    MIN_TRAIT_LEVEL,
    MIN_TRAIT_XP,
    MIN_XP,
    SIGNATURE_TRAIT_GROUPS,
    SignatureTrait,
    Skills,
    SkillsBaseline,
    gain_xp,
    max_xp_for_level,
    xp_bar_length,
)
from .tendencies import (
    TENDENCY_DEFAULT,
    TENDENCY_FIELDS,
    TENDENCY_MAX,
    TENDENCY_MIN,
    TENDENCY_PAIRS,
    TendencyBaseline,
    Tendencies,
)
from .rankings import MAX_RANKED
from .game_calendar import (
    GAME_WEEKDAYS,
    can_request_bout,
    describe_game_date,
    game_date_from_parts,
    game_date_parts,
    game_day_number,
    game_dates_in_month,
    is_bout_day,
    is_valid_game_date,
    next_game_date,
    snap_forward,
)
from .records import FighterRecord
from .weight_classes import MAX_CLASS_LIMIT_LBS, WEIGHT_FLOOR_LBS

__all__ = [
    "PrizefighterAPI", "NewFighter", "STANCES", "STYLES", "NICKNAME_PLACEMENTS",
    "MIN_WEIGHT_LBS", "MAX_WEIGHT_LBS", "MIN_REACH_IN", "MAX_REACH_IN",
    "format_fighter_name", "age_years_months", "WEIGHT_FLOOR_LBS", "MAX_CLASS_LIMIT_LBS",
    "FighterRecord",
    "GAME_WEEKDAYS", "can_request_bout", "describe_game_date", "game_date_from_parts", "game_date_parts",
    "game_day_number", "game_dates_in_month", "is_bout_day", "is_valid_game_date", "next_game_date",
    "snap_forward", "NewBout", "ROUND_OPTIONS", "CHAMPIONSHIP_ROUNDS",
    "CareerStatistics", "CAREER_STAT_FIELDS", "MAX_RANKED", "MAX_P4P", "comparison_stats", "CARD_CATEGORIES", "MAX_VENUES", "GYM_STRENGTHS", "NewGym",
    "PrefightBaseline",
    "Tendencies", "TendencyBaseline", "TENDENCY_FIELDS", "TENDENCY_PAIRS", "TENDENCY_MIN", "TENDENCY_MAX", "TENDENCY_DEFAULT",
    "Skills", "SignatureTrait", "SkillsBaseline", "SIGNATURE_TRAIT_GROUPS", "MIN_LEVEL", "MAX_LEVEL", "MIN_XP",
    "MIN_TRAIT_LEVEL", "MAX_TRAIT_LEVEL", "MIN_TRAIT_XP", "MAX_TRAIT_XP", "max_xp_for_level", "xp_bar_length", "gain_xp",
    "MAX_STARS", "STAR_DIVISOR", "star_rating",
    "Attributes", "AttributesBaseline", "ATTRIBUTE_FIELDS", "PHYSICAL_ATTRIBUTE_FIELDS", "PUNCH_ATTRIBUTE_FIELDS",
    "MIN_ATTRIBUTE", "MAX_ATTRIBUTE", "ATTRIBUTE_STEP", "attribute_field",
    "FighterProfile", "ProfileBaseline", "format_age", "PrefightSheet",
    "BoutResult", "ScoreCard", "PunchStats", "Aftermath", "RECORDING_MODES", "CLOCK_SPEEDS", "DEFAULT_CLOCK_SPEED",
    "ROUND_SECONDS", "WIN_METHODS", "DRAW", "DECISIONS",
    "STOPPAGES", "TKO_REASONS", "JUDGES", "PUNCH_FIELDS", "PUNCH_LABELS", "PUNCH_TYPES", "PUNCH_TARGETS", "AFTERMATH_TENDENCIES", "MAX_PRIZE_MONEY",
    "ROUND_LENGTH_CS", "card_totals", "decision_from_cards", "describe_decision", "parse_stoppage_time", "format_stoppage_time", "knockdown_score",
]

logger = logging.getLogger(__name__)


class PrizefighterAPI:
    def __init__(self, data_dir: Path = database.DATA_DIR) -> None:
        self.data_dir = Path(data_dir)
        self._db_path = self.data_dir / database.DB_FILENAME
        self._countries_csv = self.data_dir / countries.COUNTRIES_FILE
        self._arenas_csv = self.data_dir / arenas.ARENAS_FILE
        self._flags_dir = self.data_dir / countries.FLAGS_DIR

        database.initialize(self._db_path)
        with self._connect() as conn:
            countries.sync_countries(conn, self._countries_csv)
            arenas.sync_arenas(conn, self._arenas_csv)   # needs the countries above
            codes = [c["a2"] for c in countries.list_countries(conn)]

        missing = countries.missing_flags(self._flags_dir, codes)
        if missing:
            logger.warning(
                "%d countries have no flag image in %s: %s",
                len(missing), self._flags_dir, ", ".join(missing),
            )

    def _connect(self):
        return database.connection(self._db_path)

    # --- countries & flags -------------------------------------------------
    def get_countries(self) -> list[dict]:
        with self._connect() as conn:
            return countries.list_countries(conn)

    def get_flag_path(self, code: str) -> Path | None:
        return countries.flag_path(self._flags_dir, code)

    # --- arenas ------------------------------------------------------------
    def get_arenas(self, country: str | None = None) -> list[dict]:
        """All arenas by name, or only those in one country (A-2 code)."""
        with self._connect() as conn:
            return arenas.list_arenas(conn, country)

    def get_arena(self, arena_id: int) -> dict | None:
        with self._connect() as conn:
            return arenas.get_arena(conn, arena_id)

    # --- weight classes ----------------------------------------------------
    def get_weight_classes(self) -> list[dict]:
        with self._connect() as conn:
            return weight_classes.list_weight_classes(conn)

    def get_weight_class_for(self, weight_lbs: int) -> dict | None:
        with self._connect() as conn:
            return weight_classes.class_for_weight(conn, weight_lbs)

    def add_weight_class(self, name: str, max_weight_lbs: int | None) -> int:
        with self._connect() as conn:
            return weight_classes.add_weight_class(conn, name, max_weight_lbs)

    def update_weight_class(self, weight_class_id: int, name: str, max_weight_lbs: int | None) -> None:
        with self._connect() as conn:
            weight_classes.update_weight_class(conn, weight_class_id, name, max_weight_lbs)

    def delete_weight_class(self, weight_class_id: int) -> None:
        with self._connect() as conn:
            weight_classes.delete_weight_class(conn, weight_class_id)

    # --- in-game date ------------------------------------------------------
    def get_in_game_date(self) -> date:
        with self._connect() as conn:
            return game_state.get_in_game_date(conn)

    def set_in_game_date(self, new_date: date) -> None:
        """Only valid in-game dates are accepted (see game_calendar)."""
        with self._connect() as conn:
            game_state.set_in_game_date(conn, new_date)

    def get_advance_status(self) -> dict:
        """For the main window's "next day" button: `{today, today_label, next_date, next_label, blockers}`;
        `blockers` is a list of `{tab, message}`, empty when the date can be advanced."""
        with self._connect() as conn:
            today = game_state.get_in_game_date(conn)
            blockers = advance.advance_blockers(conn, today)
        valid = game_calendar.is_valid_game_date(today)
        next_date = game_calendar.next_game_date(today) if valid else None
        return {
            "today": today,
            "today_label": game_calendar.describe_game_date(today) if valid else f"{today.isoformat()} (not a valid game date)",
            "next_date": next_date,
            "next_label": game_calendar.describe_game_date(next_date) if next_date else "",
            "blockers": blockers,
        }

    def advance_in_game_date(self) -> date:
        """Move to the next in-game date (Mon -> Fri -> Sat -> next Monday) and return it, but only when
        today's work is done: this month's rankings (on a recording day), the pre-fight data of tomorrow's
        card (Friday) and the results of today's card (Saturday). Raises ValueError listing what is left.
        (`set_in_game_date` is the unchecked way, for time skips in Settings.)"""
        with self._connect() as conn:
            return advance.advance(conn, game_state.get_in_game_date(conn))

    # --- fighters ----------------------------------------------------------
    def sign_fighter(self, fighter: NewFighter) -> int:
        """Sign a fighter as of the current in-game date; returns the FighterID."""
        with self._connect() as conn:
            signed_on = game_state.get_in_game_date(conn)
            return fighters.sign_fighter(conn, fighter, signed_on)

    def update_fighter(self, fighter_id: int, fighter: NewFighter, update_record: bool = False) -> None:
        """Overwrite a fighter's editable data; the record is only touched if `update_record`."""
        with self._connect() as conn:
            fighters.update_fighter(conn, fighter_id, fighter, update_record)

    def search_fighters(
        self, fighter_id: str = "", first_name: str = "", last_name: str = "", status: str = "all"
    ) -> list[dict]:
        """`status` is "active", "retired" or "all"."""
        with self._connect() as conn:
            return fighters.search_fighters(conn, fighter_id, first_name, last_name, status)

    def get_fighter(self, fighter_id: int) -> dict | None:
        with self._connect() as conn:
            return fighters.get_fighter(conn, fighter_id)

    def list_fighters(self, active_only: bool = False) -> list[dict]:
        with self._connect() as conn:
            return fighters.list_fighters(conn, active_only)

    def retire_fighter(self, fighter_id: int) -> None:
        """Retire a fighter as of the current in-game date."""
        with self._connect() as conn:
            retired_on = game_state.get_in_game_date(conn)
            fighters.retire_fighter(conn, fighter_id, retired_on)

    def reinstate_fighter(self, fighter_id: int) -> None:
        with self._connect() as conn:
            fighters.reinstate_fighter(conn, fighter_id)

    # --- fighter records ---------------------------------------------------
    def create_record(self, fighter_id: int, record: FighterRecord | None = None) -> int:
        with self._connect() as conn:
            return records.create_record(conn, fighter_id, record)

    def get_record(self, record_id: int) -> dict | None:
        with self._connect() as conn:
            return records.get_record(conn, record_id)

    def get_record_for_fighter(self, fighter_id: int) -> dict | None:
        with self._connect() as conn:
            return records.get_record_for_fighter(conn, fighter_id)

    def list_records(self) -> list[dict]:
        with self._connect() as conn:
            return records.list_records(conn)

    def update_record(self, record_id: int, record: FighterRecord) -> None:
        with self._connect() as conn:
            records.update_record(conn, record_id, record)

    def delete_record(self, record_id: int) -> None:
        with self._connect() as conn:
            records.delete_record(conn, record_id)

    # --- championships -----------------------------------------------------
    def get_champions(self) -> list[dict]:
        with self._connect() as conn:
            return champions.list_champions(conn)

    def get_champion(self, weight_class_id: int) -> dict | None:
        with self._connect() as conn:
            return champions.get_champion(conn, weight_class_id)

    def get_belts_held(self, fighter_id: int) -> list[dict]:
        with self._connect() as conn:
            return champions.get_belts_held(conn, fighter_id)

    def get_vacate_status(self) -> tuple[bool, str]:
        """(allowed?, message): belts can be vacated (or a champion retired) on any day but a Saturday."""
        with self._connect() as conn:
            return champions.vacate_status(game_state.get_in_game_date(conn))

    def vacate_belt(self, weight_class_id: int, fighter_id: int) -> None:
        """The fighter gives up (or is stripped of) this belt as of the in-game date; it becomes vacant.
        Logged in the belt history with both dates. Refused on a Saturday."""
        with self._connect() as conn:
            champions.vacate_belt(conn, weight_class_id, fighter_id, game_state.get_in_game_date(conn))

    def set_champion(self, weight_class_id: int, fighter_id: int | None) -> None:
        """Crown a fighter (or None = vacant, refused on a Saturday) as of the in-game date; logged in the
        belt history. Meant for title-fight results (not used by the UI yet)."""
        with self._connect() as conn:
            champions.set_champion(conn, weight_class_id, fighter_id, game_state.get_in_game_date(conn))

    def get_belt_history(self, weight_class_id: int | None = None, fighter_id: int | None = None) -> list[dict]:
        """Every belt change (CROWNED / VACATED with a reason), oldest first, with in-game and real dates."""
        with self._connect() as conn:
            return champions.get_belt_history(conn, weight_class_id, fighter_id)

    def get_reigns(self, weight_class_id: int | None = None, fighter_id: int | None = None) -> list[dict]:
        """Reigns from the belt history: start, end (None = current), end reason and length in in-game days."""
        with self._connect() as conn:
            return champions.get_reigns(conn, game_state.get_in_game_date(conn), weight_class_id, fighter_id)

    # --- bouts -------------------------------------------------------------
    def get_scheduling_status(self) -> tuple[bool, str]:
        """(open?, message): bouts can only be scheduled on a Monday or Friday."""
        with self._connect() as conn:
            return bouts.scheduling_status(game_state.get_in_game_date(conn))

    def get_upcoming_bout_days(self, count: int) -> list[date]:
        """The next `count` bout Saturdays after the current in-game date."""
        with self._connect() as conn:
            return game_calendar.upcoming_bout_days(game_state.get_in_game_date(conn), count)

    def get_eligible_fighters(self, weight_class_id: int) -> list[dict]:
        with self._connect() as conn:
            return bouts.eligible_fighters(conn, weight_class_id)

    def get_championship_status(self, weight_class_id: int, red_id: int | None, blue_id: int | None,
                                exclude_bout_id: int | None = None) -> dict:
        """`exclude_bout_id`: the bout being edited (it doesn't block its own title slot)."""
        with self._connect() as conn:
            return bouts.championship_status(conn, weight_class_id, red_id, blue_id, exclude_bout_id)

    def schedule_bout(self, bout: NewBout) -> int:
        """Schedule a bout as of the current in-game date; returns the bout_id."""
        with self._connect() as conn:
            return bouts.schedule_bout(conn, bout, game_state.get_in_game_date(conn))

    def get_head_to_head(self, fighter_a: int, fighter_b: int, exclude_bout_id: int | None = None) -> list[dict]:
        """Every bout between the two fighters, oldest first, recorded or still booked: `bout_id, bout_date, status,
        scheduled_rounds, winner_fighter_id, method, draw_type, end_round` (the last four None until recorded).
        A new bout between them would be meeting number len(result) + 1."""
        with self._connect() as conn:
            return bouts.head_to_head(conn, fighter_a, fighter_b, exclude_bout_id)

    def get_medical_suspension(self, fighter_id: int) -> dict | None:
        """The medical suspension from the fighter's last bout (lost by KO/TKO), or None:
        `{bout_id, bout_date, method, cleared_on}` (cleared_on = the first date they may fight again)."""
        with self._connect() as conn:
            return bouts.medical_suspension(conn, fighter_id)

    def update_bout(self, bout_id: int, bout: NewBout) -> None:
        """Change a 'scheduled' bout (date, rounds, title, corners; not the division) as of the current
        in-game date: same rules as schedule_bout, ignoring the bout itself. Overwrites; no history kept."""
        with self._connect() as conn:
            bouts.update_bout(conn, bout_id, bout, game_state.get_in_game_date(conn))

    def get_pending_bouts(self) -> list[dict]:
        with self._connect() as conn:
            return bouts.list_pending_bouts(conn)

    def cancel_bout(self, bout_id: int) -> None:
        with self._connect() as conn:
            bouts.cancel_bout(conn, bout_id)

    # --- career statistics (append-only history) ---------------------------
    def add_career_statistics(self, fighter_id: int, stats: CareerStatistics) -> int:
        """Append a snapshot stamped with the current in-game date; returns its career_stat_id."""
        with self._connect() as conn:
            recorded_on = game_state.get_in_game_date(conn)
            return career_statistics.add_career_statistics(conn, fighter_id, stats, recorded_on)

    def get_career_statistics(self, fighter_id: int) -> CareerStatistics:
        """Current totals: the newest snapshot, or all zeros for a fighter with none yet."""
        with self._connect() as conn:
            return career_statistics.get_latest(conn, fighter_id)

    def get_prefight_career_baseline(self, fighter_id: int) -> PrefightBaseline:
        """What the pre-fight form starts from: the record from the last in-game year, else zeros."""
        with self._connect() as conn:
            return career_statistics.prefight_baseline(conn, fighter_id, game_state.get_in_game_date(conn))

    @staticmethod
    def evaluate_career_update(baseline: PrefightBaseline, current: CareerStatistics) -> dict:
        """The red/amber/green verdict for the numbers on the form (see career_statistics.evaluate_update)."""
        return evaluate_update(baseline, current)

    def save_prefight_career_statistics(self, updates: list[tuple[int, CareerStatistics]]) -> list[int]:
        """Save a new record for each (fighter_id, numbers) that is green; all or none. Returns the new ids."""
        with self._connect() as conn:
            return career_statistics.save_prefight_updates(conn, updates, game_state.get_in_game_date(conn))

    def get_career_statistics_history(self, fighter_id: int) -> list[dict]:
        """Every snapshot of one fighter, oldest first."""
        with self._connect() as conn:
            return career_statistics.get_history(conn, fighter_id)

    # --- tendencies (append-only history) ----------------------------------
    def add_tendencies(self, fighter_id: int, values: Tendencies) -> int:
        """Append a tendencies snapshot stamped with the current in-game date; returns its tendency_id."""
        with self._connect() as conn:
            return tendencies.add_tendencies(conn, fighter_id, values, game_state.get_in_game_date(conn))

    def get_tendencies(self, fighter_id: int) -> Tendencies | None:
        """The fighter's newest tendencies snapshot, or `None` if none was ever recorded."""
        with self._connect() as conn:
            return tendencies.get_latest(conn, fighter_id)

    def get_prefight_tendency_baseline(self, fighter_id: int) -> TendencyBaseline:
        """What the pre-fight Tendencies form starts from: the snapshot from the last in-game year, else all 50."""
        with self._connect() as conn:
            return tendencies.prefight_baseline(conn, fighter_id, game_state.get_in_game_date(conn))

    @staticmethod
    def evaluate_tendency_update(baseline: TendencyBaseline, current: Tendencies) -> dict:
        """The red/amber/green verdict for the Tendencies form: `{state, reason}`. Pure; touches no database."""
        return tendencies.evaluate_update(baseline, current)

    def get_tendency_history(self, fighter_id: int) -> list[dict]:
        """Every tendencies snapshot of one fighter, oldest first."""
        with self._connect() as conn:
            return tendencies.get_history(conn, fighter_id)

    # --- skills: level, XP and signature traits (append-only history) -------
    def add_skills(self, fighter_id: int, values: Skills) -> int:
        """Append a skills snapshot stamped with the current in-game date; returns its skill_id."""
        with self._connect() as conn:
            return skills.add_skills(conn, fighter_id, values, game_state.get_in_game_date(conn))

    def get_skills(self, fighter_id: int) -> Skills | None:
        """The fighter's newest skills snapshot, or `None` if none was ever recorded."""
        with self._connect() as conn:
            return skills.get_latest(conn, fighter_id)

    def get_prefight_skills_baseline(self, fighter_id: int) -> SkillsBaseline:
        """What the pre-fight Skills form starts from: the snapshot from the last in-game year, else the minimums."""
        with self._connect() as conn:
            return skills.prefight_baseline(conn, fighter_id, game_state.get_in_game_date(conn))

    @staticmethod
    def evaluate_skills_update(baseline: SkillsBaseline, current: Skills) -> dict:
        """The red/amber/green verdict for the Skills form: `{state, reason}`. Pure; touches no database."""
        return skills.evaluate_update(baseline, current)

    @staticmethod
    def skills_errors(values: Skills) -> list[str]:
        """Every rule a skills snapshot breaks (empty = allowed). Pure."""
        return skills.skills_errors(values)

    def get_skills_history(self, fighter_id: int) -> list[dict]:
        """Every skills snapshot of one fighter, oldest first (flat rows: trait_1, trait_1_level, ...)."""
        with self._connect() as conn:
            return skills.get_history(conn, fighter_id)

    # --- attributes: physical and punch ratings (append-only history) -------
    def add_attributes(self, fighter_id: int, values: Attributes) -> int:
        """Append an attributes snapshot stamped with the current in-game date; returns its attribute_id."""
        with self._connect() as conn:
            return attributes.add_attributes(conn, fighter_id, values, game_state.get_in_game_date(conn))

    def get_attributes(self, fighter_id: int) -> Attributes | None:
        """The fighter's newest attributes snapshot, or `None` if none was ever recorded."""
        with self._connect() as conn:
            return attributes.get_latest(conn, fighter_id)

    def get_prefight_attributes_baseline(self, fighter_id: int) -> AttributesBaseline:
        """What the pre-fight Attributes form starts from: the snapshot from the last in-game year, else all 0.5."""
        with self._connect() as conn:
            return attributes.prefight_baseline(conn, fighter_id, game_state.get_in_game_date(conn))

    @staticmethod
    def evaluate_attributes_update(baseline: AttributesBaseline, current: Attributes) -> dict:
        """The red/amber/green verdict for the Attributes form: `{state, reason}`. Pure; touches no database."""
        return attributes.evaluate_update(baseline, current)

    def get_attributes_history(self, fighter_id: int) -> list[dict]:
        """Every attributes snapshot of one fighter, oldest first."""
        with self._connect() as conn:
            return attributes.get_history(conn, fighter_id)

    # --- pre-fight profile: the tale of the tape (read, never typed) ---------
    def get_prefight_profile_baseline(self, bout_id: int, fighter_id: int) -> ProfileBaseline:
        """The fighter's profile for this bout as it stands now (record, weight, reach, age, rank), plus the
        newest profile already saved for the bout, if any."""
        with self._connect() as conn:
            return profiles.prefight_baseline(conn, bout_id, fighter_id, game_state.get_in_game_date(conn))

    @staticmethod
    def evaluate_profile(baseline: ProfileBaseline) -> dict:
        """The red/amber/green verdict for the Profile section: `{state, reason}`. Pure."""
        return profiles.evaluate_update(baseline)

    def get_bout_profiles(self, bout_id: int) -> list[dict]:
        """Every profile saved for a bout (both fighters), oldest first."""
        with self._connect() as conn:
            return profiles.get_bout_profiles(conn, bout_id)

    def get_fighter_profiles(self, fighter_id: int) -> list[dict]:
        """Every pre-fight profile saved for a fighter, oldest first."""
        with self._connect() as conn:
            return profiles.get_fighter_profiles(conn, fighter_id)

    # --- pre-fight data (saving several sections at once) -------------------
    def save_bout_prefight(self, bout_id: int, sheets: dict[int, PrefightSheet]) -> dict:
        """Save a bout's pre-fight data for BOTH fighters in one transaction (what the pre-fight tab's Save does).
        `sheets` maps each fighter_id of the bout to a `PrefightSheet` of everything on the form. Each section
        is evaluated: any red refuses the save; green sections are written; amber ones reuse the fighter's
        newest row; the profile is written if it changed. Then the bout is linked to the exact rows used
        (`bout_prefight`). Returns `{changed, fighters: {fighter_id: {written, reused, bout_prefight_id}}}`."""
        with self._connect() as conn:
            return bout_prefight.save_bout_prefight(conn, bout_id, sheets, game_state.get_in_game_date(conn))

    def get_prefight_bouts(self) -> list[dict]:
        """Bouts waiting for pre-fight data (on a card, `evented`): card by card, soonest first, each card in
        running order (main event first). Keys as in `get_card_for_date`'s bouts, including `category`."""
        with self._connect() as conn:
            return bout_prefight.prefight_bouts(conn)

    def get_bout_prefight(self, bout_id: int) -> list[dict]:
        """The pre-fight data a bout used, one dict per fighter (red corner first): the link row's columns plus
        the linked rows under `profile`, `attributes`, `skills`, `tendencies`, `career_statistics`."""
        with self._connect() as conn:
            return bout_prefight.get_bout_prefight(conn, bout_id)

    def save_prefight_data(
        self,
        career_updates: list[tuple[int, CareerStatistics]] | None = None,
        tendency_updates: list[tuple[int, Tendencies]] | None = None,
        skill_updates: list[tuple[int, Skills]] | None = None,
        attribute_updates: list[tuple[int, Attributes]] | None = None,
        profile_updates: list[tuple[int, int]] | None = None,
    ) -> dict:
        """LOW-LEVEL: save chosen pre-fight sections in ONE transaction (all or none; each pair must be green)
        WITHOUT linking them to a bout. The pre-fight tab uses `save_bout_prefight`, which also links them.
        `profile_updates` are `(bout_id, fighter_id)` pairs: the profile itself is read fresh from the database.
        Returns `{career_statistics: [ids], tendencies: [ids], skills: [ids], attributes: [ids], profiles: [ids]}`."""
        with self._connect() as conn:
            today = game_state.get_in_game_date(conn)
            return {
                "career_statistics": career_statistics.save_prefight_updates(conn, career_updates or [], today),
                "tendencies": tendencies.save_prefight_updates(conn, tendency_updates or [], today),
                "skills": skills.save_prefight_updates(conn, skill_updates or [], today),
                "attributes": attributes.save_prefight_updates(conn, attribute_updates or [], today),
                "profiles": profiles.save_prefight_updates(conn, profile_updates or [], today),
            }

    # --- results (the completed stage) ---------------------------------------
    def get_result_cards(self) -> list[dict]:
        """Every card, newest first, with `bout_count` and `open_count` (bouts still without a result)."""
        with self._connect() as conn:
            return results.result_cards(conn)

    def get_results_status(self, card_date: date) -> tuple[bool, str]:
        """`(open, message)`: results can only be recorded on the day of the event."""
        with self._connect() as conn:
            today = game_state.get_in_game_date(conn)
        if card_date == today:
            return True, f"Today is the event ({today.strftime('%A %d %B %Y')}): results can be recorded."
        return False, (f"Results can only be recorded on the day of the event ({card_date.strftime('%A %d %B %Y')}). "
                       f"The in-game date is {today.strftime('%A %d %B %Y')}.")

    def validate_bout_result(self, bout_id: int, result: BoutResult) -> list[str]:
        """Every problem with a result for this bout, without saving anything (empty = it can be saved;
        whether today is the bout's day is checked only when saving)."""
        with self._connect() as conn:
            bout = results._bout(conn, bout_id)
            if bout is None:
                return [f"Bout #{bout_id} does not exist."]
            return results.result_errors(bout, result)

    def record_bout_result(self, bout_id: int, result: BoutResult) -> dict:
        """Save a bout's result (only on the day of the bout), update both fighters' records, write their new
        career statistics and tendencies records (SPECTATE/TOTAL, from the Friday pre-fight data) and mark the
        bout `completed`, in one transaction. Raises ValueError listing every problem. Returns
        `{career_statistics: {fighter_id: new id or skip reason}, tendencies: {...}}`."""
        with self._connect() as conn:
            return results.record_result(conn, bout_id, result, game_state.get_in_game_date(conn))

    def get_recent_results(self, fighter_id: int, limit: int = 3) -> list[dict]:
        """A fighter's last `limit` recorded results, newest first: `bout_id, bout_date, outcome` (W/L/D),
        `method, draw_type, end_round, opponent_id, opponent_name, opponent_country`."""
        with self._connect() as conn:
            return results.recent_results(conn, fighter_id, limit)

    def undo_bout_result(self, bout_id: int) -> dict:
        """Take back a saved result on fight night (in-game date = bout date) so it can be recorded again: removes
        the result, its cards, punches and aftermath, the post-bout records dated that night, the win/loss/draw,
        and a belt change it made; the bout goes back to 'evented'."""
        with self._connect() as conn:
            return results.undo_result(conn, bout_id, game_state.get_in_game_date(conn))

    def get_bout_result(self, bout_id: int) -> dict | None:
        """A recorded result with `scorecards`, `punches` and `aftermath` (lists of rows), or `None`."""
        with self._connect() as conn:
            return results.get_result(conn, bout_id)

    # --- rankings (monthly top-10 snapshots) -------------------------------
    def get_ranking_overview(self) -> dict:
        """Whether rankings can be recorded today, for which game month, and which divisions are done."""
        with self._connect() as conn:
            return rankings.recording_overview(conn, game_state.get_in_game_date(conn))

    def get_division_standing(self, weight_class_id: int, fighter_id: int) -> dict:
        """A fighter's place in the division's latest ranking: `{rank (or None), is_champion, ranking_id, month_label}`."""
        with self._connect() as conn:
            return rankings.division_standing(conn, weight_class_id, fighter_id)

    def get_ranking_eligible_fighters(self, weight_class_id: int) -> list[dict]:
        """Active fighters whose current weight is within the division's limits."""
        with self._connect() as conn:
            return rankings.eligible_fighters(conn, weight_class_id)

    def get_previous_ranking(self, weight_class_id: int) -> dict | None:
        with self._connect() as conn:
            return rankings.get_previous_ranking(conn, weight_class_id)

    def record_ranking(self, weight_class_id: int, fighter_ids: list[int]) -> int:
        """Save a division's ranking (best first) for the current game month; returns ranking_id."""
        with self._connect() as conn:
            return rankings.record_ranking(conn, weight_class_id, fighter_ids, game_state.get_in_game_date(conn))

    def get_rankings(self, weight_class_id: int | None = None) -> list[dict]:
        with self._connect() as conn:
            return rankings.list_rankings(conn, weight_class_id)

    def get_ranking(self, ranking_id: int) -> dict | None:
        with self._connect() as conn:
            return rankings.get_ranking(conn, ranking_id)

    def get_ranking_divisions(self) -> list[dict]:
        with self._connect() as conn:
            return rankings.get_ranking_divisions(conn)

    def delete_ranking(self, ranking_id: int) -> None:
        with self._connect() as conn:
            rankings.delete_ranking(conn, ranking_id)

    # --- pound-for-pound rankings (top 15, all divisions) -------------------
    def get_p4p_overview(self) -> dict:
        """Whether the P4P ranking can be recorded today, for which game month, and if it is done."""
        with self._connect() as conn:
            return p4p_rankings.p4p_overview(conn, game_state.get_in_game_date(conn))

    def get_previous_p4p(self) -> dict | None:
        with self._connect() as conn:
            return p4p_rankings.get_previous_p4p(conn)

    def record_p4p(self, fighter_ids: list[int]) -> int:
        """Save the P4P ranking (best first) for the current game month; returns its id."""
        with self._connect() as conn:
            return p4p_rankings.record_p4p(conn, fighter_ids, game_state.get_in_game_date(conn))

    def get_p4p_rankings(self) -> list[dict]:
        with self._connect() as conn:
            return p4p_rankings.list_p4p(conn)

    def get_p4p_ranking(self, p4p_ranking_id: int) -> dict | None:
        with self._connect() as conn:
            return p4p_rankings.get_p4p(conn, p4p_ranking_id)

    def delete_p4p_ranking(self, p4p_ranking_id: int) -> None:
        with self._connect() as conn:
            p4p_rankings.delete_p4p(conn, p4p_ranking_id)

    # --- boxing cards (the 'evented' stage) -------------------------------
    def get_card_dates(self) -> list[dict]:
        """Dates that have bouts waiting for a card, or a card that can still be edited."""
        with self._connect() as conn:
            return cards.list_card_dates(conn)

    def get_scheduled_bouts_for_date(self, bout_date: date) -> list[dict]:
        """Bouts of that date still waiting for a card: most rounds first, then bout_id."""
        with self._connect() as conn:
            return cards.scheduled_bouts_for_date(conn, bout_date)

    def get_card_for_date(self, card_date: date) -> dict | None:
        with self._connect() as conn:
            return cards.get_card_for_date(conn, card_date)

    def get_headline(self, bout_id: int) -> str:
        """The card headline a bout would give as the main event, e.g. 'Smith vs Jones 2'."""
        with self._connect() as conn:
            return cards.headline_for_bout(conn, bout_id)

    def get_venue_options(
        self, main_bout_id: int, comain_bout_id: int | None = None, keep_arena_id: int | None = None
    ) -> dict:
        with self._connect() as conn:
            return cards.venue_options(conn, main_bout_id, comain_bout_id, keep_arena_id)

    def save_card(self, card_date: date, entries: list[tuple[int, str]], arena_id: int, slogan: str | None = None) -> int:
        """Create (or replace) the card for a date; `entries` is the running order, main event first."""
        with self._connect() as conn:
            return cards.save_card(conn, card_date, entries, arena_id, slogan, game_state.get_in_game_date(conn))

    def delete_card(self, card_id: int) -> None:
        with self._connect() as conn:
            cards.delete_card(conn, card_id)

    # --- gyms and gym contracts ---------------------------------------------
    def get_gyms(self) -> list[dict]:
        """All gyms by name, each with how many fighters are under contract today."""
        with self._connect() as conn:
            return gyms.list_gyms(conn, game_state.get_in_game_date(conn))

    def get_gym(self, gym_id: int) -> dict | None:
        with self._connect() as conn:
            return gyms.get_gym(conn, gym_id, game_state.get_in_game_date(conn))

    def create_gym(self, gym: NewGym) -> int:
        with self._connect() as conn:
            return gyms.create_gym(conn, gym)

    def update_gym(self, gym_id: int, gym: NewGym) -> None:
        with self._connect() as conn:
            gyms.update_gym(conn, gym_id, gym)

    def delete_gym(self, gym_id: int) -> None:
        with self._connect() as conn:
            gyms.delete_gym(conn, gym_id)

    def sign_contract(self, fighter_id: int, gym_id: int, expires_on: date) -> int:
        """Sign a fighter with a gym as of the current in-game date; returns the contract_id."""
        with self._connect() as conn:
            return contracts.sign_contract(conn, fighter_id, gym_id, expires_on, game_state.get_in_game_date(conn))

    def terminate_contract(self, contract_id: int) -> None:
        """The fighter ends an active contract early, as of the current in-game date."""
        with self._connect() as conn:
            contracts.terminate_contract(conn, contract_id, game_state.get_in_game_date(conn))

    def get_contracts(self, gym_id: int | None = None, fighter_id: int | None = None, include_past: bool = True) -> list[dict]:
        with self._connect() as conn:
            return contracts.list_contracts(conn, game_state.get_in_game_date(conn), gym_id, fighter_id, include_past)

    def get_active_contract(self, fighter_id: int) -> dict | None:
        with self._connect() as conn:
            return contracts.get_active_contract(conn, fighter_id, game_state.get_in_game_date(conn))

    def get_contractable_fighters(self) -> list[dict]:
        """Active fighters who are not under contract with any gym today."""
        with self._connect() as conn:
            return contracts.contractable_fighters(conn, game_state.get_in_game_date(conn))
