from __future__ import annotations

from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from api.PrizeFighterAPI import CAREER_STAT_FIELDS, PrizefighterAPI

SECTIONS = ("Profile", "Attributes", "Skills", "Tendencies", "Career statistics")
RED_COLOUR, BLUE_COLOUR = "#d32f2f", "#1976d2"

# Indicator states. Only "red" is used for now; the others are for when the checks exist.
STATE_COLOURS = {"red": "#d32f2f", "amber": "#f9a825", "green": "#2e7d32"}
STATE_TIPS = {
    "red": "Not filled in yet",
    "amber": "Filled in, but not yet checked or adjusted",
    "green": "Filled in correctly",
}

class StatusIndicator(QWidget):
    """A coloured dot with a caption: red / amber / green."""
    def __init__(self, caption: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.dot = QLabel()
        self.dot.setFixedSize(14, 14)
        self.caption = QLabel(caption)
        layout.addWidget(self.dot)
        layout.addWidget(self.caption)
        self.state = "red"
        self.set_state("red")

    def set_state(self, state: str) -> None:
        self.state = state
        self.dot.setStyleSheet(
            f"background-color: {STATE_COLOURS[state]}; border: 1px solid #555; border-radius: 7px;"
        )
        self.setToolTip(f"{self.caption.text()}: {STATE_TIPS[state]}")


class CornerPanel(QGroupBox):
    """One fighter's data for the selected bout, split over five small tabs."""

    def __init__(self, corner: str, colour: str, parent: QWidget | None = None) -> None:
        super().__init__(f"{corner} corner", parent)
        layout = QVBoxLayout(self)
        self.fighter_label = QLabel("No bout selected")
        self.fighter_label.setStyleSheet(f"font-weight: bold; font-size: 13pt; color: {colour};")
        layout.addWidget(self.fighter_label)

        self.sections = QTabWidget()
        self.pages: dict[str, QWidget] = {}
        for name in SECTIONS:
            page = self._build_page(name)
            self.pages[name] = page
            self.sections.addTab(page, name)
        layout.addWidget(self.sections, 1)

    def set_fighter(self, text: str) -> None:
        self.fighter_label.setText(text)

    def clear(self) -> None:
        """Placeholder: later this resets every field on the five pages."""

    def _build_page(self, name: str) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        if name == "Career statistics":
            # The statistics we already track (not connected to anything yet).
            form = QFormLayout()
            for field in CAREER_STAT_FIELDS:
                spin = QSpinBox()
                spin.setRange(0, 2_000_000_000)
                form.addRow(field.replace("_", " ").capitalize(), spin)
            layout.addLayout(form)
        else:
            placeholder = QLabel(f"{name} fields go here")
            placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
            placeholder.setFrameShape(QFrame.Shape.StyledPanel)
            placeholder.setMinimumHeight(160)
            layout.addWidget(placeholder)
        layout.addStretch()
        return page


class PreFightDataTab(QWidget):
    def __init__(self, api: PrizefighterAPI, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.api = api
        self._bouts: dict[int, dict] = {}

        layout = QVBoxLayout(self)
        layout.addWidget(self._build_navigator())

        panels = QHBoxLayout()
        self.red = CornerPanel("Red", RED_COLOUR)
        self.blue = CornerPanel("Blue", BLUE_COLOUR)
        panels.addWidget(self.red, 1)
        panels.addWidget(self.blue, 1)
        layout.addLayout(panels, 1)

        layout.addWidget(self._build_bottom_panel())

        self.bout_combo.currentIndexChanged.connect(self._on_bout_changed)
        self.previous_button.clicked.connect(lambda: self._step(-1))
        self.next_button.clicked.connect(lambda: self._step(1))
        self.clear_button.clicked.connect(self.clear)
        self.save_button.clicked.connect(self.save)
        self.refresh()

    # ------------------------------------------------------------------ #
    # Layout
    # ------------------------------------------------------------------ #
    def _build_navigator(self) -> QWidget:
        box = QGroupBox("Bout")
        outer = QVBoxLayout(box)
        self.banner = QLabel("")
        self.banner.setWordWrap(True)
        outer.addWidget(self.banner)

        row = QHBoxLayout()
        self.previous_button = QPushButton("< Previous")
        self.next_button = QPushButton("Next >")
        self.bout_combo = QComboBox()
        self.bout_combo.setPlaceholderText("Select a bout")
        row.addWidget(self.previous_button)
        row.addWidget(self.bout_combo, 1)
        row.addWidget(self.next_button)
        outer.addLayout(row)
        return box

    def _build_bottom_panel(self) -> QWidget:
        box = QGroupBox()
        row = QHBoxLayout(box)

        self.red_indicators: dict[str, StatusIndicator] = {}
        self.blue_indicators: dict[str, StatusIndicator] = {}
        row.addLayout(self._indicator_group("Red corner", RED_COLOUR, self.red_indicators))
        row.addStretch()

        self.clear_button = QPushButton("Clear")
        self.save_button = QPushButton("Save")
        self.save_button.setDefault(True)
        buttons = QVBoxLayout()
        button_row = QHBoxLayout()
        button_row.addWidget(self.clear_button)
        button_row.addWidget(self.save_button)
        buttons.addLayout(button_row)
        self.status_label = QLabel("Layout only: nothing is saved yet.")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        buttons.addWidget(self.status_label)
        row.addLayout(buttons)

        row.addStretch()
        row.addLayout(self._indicator_group("Blue corner", BLUE_COLOUR, self.blue_indicators))
        return box

    @staticmethod
    def _indicator_group(title: str, colour: str, store: dict[str, StatusIndicator]) -> QVBoxLayout:
        group = QVBoxLayout()
        caption = QLabel(title)
        caption.setStyleSheet(f"font-weight: bold; color: {colour};")
        group.addWidget(caption)
        indicators = QHBoxLayout()
        for name in SECTIONS:
            store[name] = StatusIndicator(name)
            indicators.addWidget(store[name])
        group.addLayout(indicators)
        return group

    # ------------------------------------------------------------------ #
    # Navigator (reads the bouts waiting for pre-fight data; changes nothing)
    # ------------------------------------------------------------------ #
    def refresh(self) -> None:
        today = self.api.get_in_game_date()
        note = "" if today.weekday() == 4 else "  (Not a Friday: shown anyway while this tab is only a layout.)"
        self.banner.setText(
            f"In-game date: {today.strftime('%A %d %B %Y')}. Pre-fight data is collected on the Friday "
            f"before the bout.{note}"
        )
        keep = self.bout_combo.currentData()
        evented = [b for b in self.api.get_pending_bouts() if b["status"] == "evented"]
        self._bouts = {b["bout_id"]: b for b in evented}
        self.bout_combo.blockSignals(True)
        self.bout_combo.clear()
        for b in evented:
            day = date.fromisoformat(b["bout_date"]).strftime("%d %b %Y")
            self.bout_combo.addItem(
                f"{day}  -  {b['red_name']} vs {b['blue_name']}  ({b['weight_class']}, {b['scheduled_rounds']} rounds)",
                b["bout_id"],
            )
        self.bout_combo.setCurrentIndex(self.bout_combo.findData(keep) if keep is not None else -1)
        self.bout_combo.blockSignals(False)
        self._on_bout_changed()

    def _step(self, delta: int) -> None:
        target = self.bout_combo.currentIndex() + delta
        if 0 <= target < self.bout_combo.count():
            self.bout_combo.setCurrentIndex(target)

    def _on_bout_changed(self, *_args) -> None:
        bout = self._bouts.get(self.bout_combo.currentData())
        if bout is None:
            self.red.set_fighter("No bout selected")
            self.blue.set_fighter("No bout selected")
        else:
            self.red.set_fighter(f"{bout['red_name']}  (#{bout['red_fighter_id']})")
            self.blue.set_fighter(f"{bout['blue_name']}  (#{bout['blue_fighter_id']})")
        self.refresh_indicators()
        self.previous_button.setEnabled(self.bout_combo.currentIndex() > 0)
        self.next_button.setEnabled(0 <= self.bout_combo.currentIndex() < self.bout_combo.count() - 1)

    # ------------------------------------------------------------------ #
    # Indicators, clear and save (placeholders)
    # ------------------------------------------------------------------ #
    def refresh_indicators(self) -> None:
        """Placeholder logic: every indicator is red. Later each one checks its own page."""
        for indicators in (self.red_indicators, self.blue_indicators):
            for indicator in indicators.values():
                indicator.set_state("red")

    def clear(self) -> None:
        """Placeholder: later this resets both corners' pages."""
        self.red.clear()
        self.blue.clear()
        self.refresh_indicators()

    def save(self) -> None:
        """Placeholder: later this validates the ten pages and saves them. For now it does nothing."""
