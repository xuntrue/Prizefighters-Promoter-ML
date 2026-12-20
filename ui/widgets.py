from __future__ import annotations
from datetime import date

import calendar

import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QBrush, QColor, QIcon, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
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

# --- rankings: flags and the change column ----------------------------------------------------
RANK_UP_COLOUR, RANK_DOWN_COLOUR = "#2e7d32", "#d32f2f"


def rank_change(previous_rank: int | None, rank: int) -> tuple[str, str | None]:
    """The 'Chg' cell: (text, colour). Up: '▲3' green; down: '▼2' red; not in the previous ranking: 'NEW'
    green; same place: '-' (default colour). A display aid only: never saved."""
    if previous_rank is None:
        return "NEW", RANK_UP_COLOUR
    delta = previous_rank - rank                # a smaller rank number is better
    if delta > 0:
        return f"▲{delta}", RANK_UP_COLOUR
    if delta < 0:
        return f"▼{-delta}", RANK_DOWN_COLOUR
    return "-", None


def rank_change_item(previous_rank: int | None, rank: int) -> QTableWidgetItem:
    text, colour = rank_change(previous_rank, rank)
    item = QTableWidgetItem(text)
    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
    if colour:
        item.setForeground(QBrush(QColor(colour)))
    return item


class FlagIcons:
    """Country flag icons (data/country_flags/<A2>.png), loaded once per country. Missing flag: no icon."""

    def __init__(self, api) -> None:
        self._api = api
        self._icons: dict[str, QIcon] = {}

    def __call__(self, country: str | None) -> QIcon:
        if not country:
            return QIcon()
        if country not in self._icons:
            path = self._api.get_flag_path(country)
            self._icons[country] = QIcon(str(path)) if path else QIcon()
        return self._icons[country]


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


# --- filters that sit above table columns -----------------------------------------------------
class ColumnFilterBar(QWidget):
    """A strip of filter widgets placed directly above chosen columns of a table.

    Put it in the same layout as the table, right above it. Each widget follows its column's position and
    width (resizing, scrolling). Columns with a filter keep at least the filter's width (`fit_columns`), so
    call that after refilling the table; those columns become user-resizable rather than fit-to-contents.
    """

    def __init__(self, table: QTableWidget, widgets: dict[int, QWidget], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._table = table
        self._widgets = widgets
        for widget in widgets.values():
            widget.setParent(self)
        self._row_height = next(iter(widgets.values())).sizeHint().height()
        self.setFixedHeight(self._row_height)
        header = table.horizontalHeader()
        for column in widgets:
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
        header.sectionResized.connect(self.place)
        header.geometriesChanged.connect(self.place)
        table.horizontalScrollBar().valueChanged.connect(self.place)

    def fit_columns(self) -> None:
        """Size each filtered column to its contents, but never narrower than its filter."""
        for column, widget in self._widgets.items():
            self._table.resizeColumnToContents(column)
            self._table.setColumnWidth(column, max(self._table.columnWidth(column), widget.sizeHint().width()))
        self.place()

    def place(self, *_args) -> None:
        header = self._table.horizontalHeader()
        left = header.x()   # the header's offset inside the table (frame, hidden vertical header)
        for column, widget in self._widgets.items():
            widget.setGeometry(left + header.sectionViewportPosition(column), 0, header.sectionSize(column), self._row_height)

    def resizeEvent(self, event) -> None:   # noqa: N802 (Qt name)
        super().resizeEvent(event)
        self.place()

    def showEvent(self, event) -> None:     # noqa: N802 (Qt name)
        super().showEvent(event)
        self.place()


# --- star rating -------------------------------------------------------------------------------
class StarRating(QWidget):
    """A row of `stars` star outlines, filled from the left: 3.4 shows three gold stars and a fourth 40% filled.
    `None` shows empty outlines (no rating). Painted by hand, like the attribute bars."""

    FILL, EMPTY, EDGE = "#c9a227", "#e6e6e6", "#8a8a8a"
    STAR = 18       # star size in pixels
    GAP = 3

    def __init__(self, stars: int = 6, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.stars = stars
        self.value: float | None = None
        self.setFixedSize(self.sizeHint())

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt's name
        return QSize(self.stars * self.STAR + (self.stars - 1) * self.GAP + 2, self.STAR + 2)

    def setValue(self, value: float | None) -> None:  # noqa: N802 - Qt-style name
        self.value = None if value is None else max(0.0, min(float(self.stars), value))
        self.update()

    @staticmethod
    def _star(left: float, top: float, size: float) -> QPolygonF:
        """A five-pointed star inside a size x size square."""
        cx, cy, outer = left + size / 2, top + size / 2 + size * 0.05, size / 2
        inner = outer * 0.45
        points = []
        for i in range(10):
            radius = outer if i % 2 == 0 else inner
            angle = math.pi / 2 + i * math.pi / 5          # start at the top point
            points.append(QPointF(cx + radius * math.cos(angle), cy - radius * math.sin(angle)))
        return QPolygonF(points)

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt's name
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for i in range(self.stars):
            left = 1 + i * (self.STAR + self.GAP)
            star = self._star(left, 1, self.STAR)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(self.EMPTY))
            painter.drawPolygon(star)
            share = 0.0 if self.value is None else min(1.0, max(0.0, self.value - i))
            if share > 0:                                   # fill the left `share` of this star
                painter.save()
                painter.setClipRect(QRectF(left, 0, self.STAR * share, self.STAR + 2))
                painter.setBrush(QColor(self.FILL))
                painter.drawPolygon(star)
                painter.restore()
            painter.setPen(QPen(QColor(self.EDGE), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPolygon(star)
