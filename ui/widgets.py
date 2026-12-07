from __future__ import annotations
from datetime import date

import calendar

from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QSpinBox,
    QTableWidget,
    QWidget
)

from api.PrizeFighterAPI import GAME_WEEKDAYS, game_date_from_parts, game_date_parts

def make_table(headers: list[str], stretch_column: int) -> QTableWidget:
    """A read-only, single-row-selection table that fills the available width."""
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.verticalHeader().setVisible(False)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    table.horizontalHeader().setSectionResizeMode(stretch_column, QHeaderView.ResizeMode.Stretch)
    return table

def record_text(wins: int | None, ko_wins: int | None, losses: int | None, draws: int | None) -> str:
    """Boxing-style record with knockouts, e.g. '12-1-0 (9 KO)'."""
    return f"{wins or 0}-{losses or 0}-{draws or 0} ({ko_wins or 0} KO)"

class GameDatePicker(QWidget):
    """Year / month / week / day pickers that can only make a valid in-game date.

    The game only has Mondays, Fridays and Saturdays of weeks 1-4, so a free calendar would let
    you pick dates that do not exist in the game.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._callbacks: list = []
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.year = QSpinBox()
        self.year.setRange(1900, 2100)
        self.month = QComboBox()
        self.month.addItems(list(calendar.month_name)[1:])
        self.week = QComboBox()
        self.week.addItems([f"Week {n}" for n in range(1, 5)])
        self.weekday = QComboBox()
        self.weekday.addItems(list(GAME_WEEKDAYS))
        for widget in (self.year, self.month, self.week, self.weekday):
            layout.addWidget(widget)
        self.year.valueChanged.connect(self._notify)
        for combo in (self.month, self.week, self.weekday):
            combo.currentIndexChanged.connect(self._notify)

    def date(self) -> date:
        return game_date_from_parts(
            self.year.value(), self.month.currentIndex() + 1, self.week.currentIndex() + 1,
            GAME_WEEKDAYS[self.weekday.currentText()],
        )

    def set_date(self, d: date) -> None:
        """Show a valid in-game date; the change callbacks run once."""
        year, month, week, weekday = game_date_parts(d)
        widgets = (self.year, self.month, self.week, self.weekday)
        for widget in widgets:
            widget.blockSignals(True)
        self.year.setValue(year)
        self.month.setCurrentIndex(month - 1)
        self.week.setCurrentIndex(week - 1)
        self.weekday.setCurrentIndex(list(GAME_WEEKDAYS.values()).index(weekday))
        for widget in widgets:
            widget.blockSignals(False)
        self._notify()

    def on_change(self, callback) -> None:
        """Call `callback()` whenever the chosen date changes."""
        self._callbacks.append(callback)

    def _notify(self, *_args) -> None:
        for callback in self._callbacks:
            callback()
