from __future__ import annotations
from datetime import date
from pathlib import Path

import logging

from . import countries, database, fighters, game_state, records, weight_classes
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
    "snap_forward",
]

logger = logging.getLogger(__name__)

class PrizefighterAPI:
    def __init__(self, data_dir: Path = database.DATA_DIR) -> None:
        self.data_dir = Path(data_dir)
        self._db_path = self.data_dir / database.DB_FILENAME
        self._countries_csv = self.data_dir / countries.COUNTRIES_FILE
        self._flags_dir = self.data_dir / countries.FLAGS_DIR

        database.initialize(self._db_path)
        with self._connect() as conn:
            countries.sync_countries(conn, self._countries_csv)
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

    # --- fighters ----------------------------------------------------------
    def sign_fighter(self, fighter: NewFighter) -> int:
        """ Sign a fighter as of the current in-game date; returns the FighterID """
        with self._connect() as conn:
            signed_on = game_state.get_in_game_date(conn)
            return fighters.sign_fighter(conn, fighter, signed_on)

    def update_fighter(self, fighter_id: int, fighter: NewFighter, update_record: bool = False) -> None:
        """ Overwrite a fighter's editable data; the record is only touched if `update_record` """
        with self._connect() as conn:
            fighters.update_fighter(conn, fighter_id, fighter, update_record)

    def search_fighters(
        self, fighter_id: str = "", first_name: str = "", last_name: str = "", status: str = "all" # `status` is "active", "retired" or "all"
    ) -> list[dict]:
        with self._connect() as conn:
            return fighters.search_fighters(conn, fighter_id, first_name, last_name, status)

    def get_fighter(self, fighter_id: int) -> dict | None:
        with self._connect() as conn:
            return fighters.get_fighter(conn, fighter_id)

    def list_fighters(self, active_only: bool = False) -> list[dict]:
        with self._connect() as conn:
            return fighters.list_fighters(conn, active_only)

    def retire_fighter(self, fighter_id: int) -> None:
        """ Retire a fighter as of the current in-game date """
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

 # --- in-game date ------------------------------------------------------
    def get_in_game_date(self) -> date:
        with self._connect() as conn:
            return game_state.get_in_game_date(conn)

    def set_in_game_date(self, new_date: date) -> None:
        """ Only valid in-game dates are accepted (see game_calendar) """
        with self._connect() as conn:
            game_state.set_in_game_date(conn, new_date)

    def advance_in_game_date(self) -> date:
        """ Move to the next in-game date (Mon -> Fri -> Sat -> next Monday) and return it """
        with self._connect() as conn:
            return game_state.advance_in_game_date(conn)