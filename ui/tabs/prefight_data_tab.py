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
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from api.PrizeFighterAPI import CAREER_STAT_FIELDS, CareerStatistics, PrefightBaseline, PrizefighterAPI

SECTIONS = ("Profile", "Attributes", "Skills", "Tendencies", "Career statistics")
CAREER_SECTION = "Career statistics"
RED_COLOUR, BLUE_COLOUR = "#d32f2f", "#1976d2"

# While the other sections are unbuilt their indicators are red, which keeps Save disabled.
# Flip this to True to count them as ready (amber) and try saving career statistics.
TREAT_UNBUILT_SECTIONS_AS_READY = False

STATE_COLOURS = {"red": "#d32f2f", "amber": "#f9a825", "green": "#2e7d32"}
STATE_TIPS = {
    "red": "Not filled in yet, or not allowed",
    "amber": "Loaded and unchanged: nothing to save",
    "green": "Changed and valid: will be saved",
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

    def set_state(self, state: str, reason: str = "") -> None:
        self.state = state
        self.dot.setStyleSheet(
            f"background-color: {STATE_COLOURS[state]}; border: 1px solid #555; border-radius: 7px;"
        )
        tip = f"{self.caption.text()}: {STATE_TIPS[state]}"
        self.setToolTip(f"{tip}\n{reason}" if reason else tip)


class CornerPanel(QGroupBox):
    """One fighter's data for the selected bout, split over five small tabs."""

    def __init__(self, corner: str, colour: str, parent: QWidget | None = None) -> None:
        super().__init__(f"{corner} corner", parent)
        self.baseline: PrefightBaseline | None = None      # what the career statistics fields were loaded with
        self.career_spins: dict[str, QSpinBox] = {}
        self._career_callbacks: list = []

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

    # ---- layout ----------------------------------------------------------
    def _build_page(self, name: str) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        if name == CAREER_SECTION:
            form = QFormLayout()
            for field in CAREER_STAT_FIELDS:
                spin = QSpinBox()
                spin.setRange(0, 2_000_000_000)
                spin.valueChanged.connect(self._career_changed)
                self.career_spins[field] = spin
                form.addRow(field.replace("_", " ").capitalize(), spin)
            layout.addLayout(form)
            self.career_note = QLabel("")
            self.career_note.setWordWrap(True)
            layout.addWidget(self.career_note)
        else:
            placeholder = QLabel(f"{name} fields go here")
            placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
            placeholder.setFrameShape(QFrame.Shape.StyledPanel)
            placeholder.setMinimumHeight(160)
            layout.addWidget(placeholder)
        layout.addStretch()
        return page

    # ---- fighter and career statistics ------------------------------------
    def set_fighter(self, text: str, active: bool) -> None:
        self.fighter_label.setText(text)
        self.sections.setEnabled(active)

    def load_career(self, baseline: PrefightBaseline | None) -> None:
        """Fill the career statistics fields from a baseline (None = no bout selected: zeros)."""
        self.baseline = baseline
        values = baseline.loaded if baseline else CareerStatistics()
        for field, spin in self.career_spins.items():
            spin.blockSignals(True)
            spin.setValue(getattr(values, field))
            spin.blockSignals(False)
        if baseline is None:
            self.career_note.setText("")
        elif baseline.has_recent_record:
            self.career_note.setText(
                f"Loaded from the record of {date.fromisoformat(baseline.latest_recorded_on).strftime('%d %b %Y')} "
                f"(within the last in-game year)."
            )
        elif baseline.latest_recorded_on:
            self.career_note.setText(
                f"The last record ({date.fromisoformat(baseline.latest_recorded_on).strftime('%d %b %Y')}) is older than "
                f"an in-game year, so the fields start at 0. Enter the current numbers; they can't go below that record "
                f"(except total fans)."
            )
        else:
            self.career_note.setText("No career statistics yet: the fields start at 0. Enter the current numbers.")

    def career_values(self) -> CareerStatistics:
        return CareerStatistics(**{field: spin.value() for field, spin in self.career_spins.items()})

    def reset_career(self) -> None:
        """Put the career statistics fields back as they were loaded."""
        self.load_career(self.baseline)

    def clear(self) -> None:
        """Reset this corner. (Only the career statistics page has fields so far.)"""
        self.reset_career()

    def on_career_changed(self, callback) -> None:
        self._career_callbacks.append(callback)

    def _career_changed(self, *_args) -> None:
        for callback in self._career_callbacks:
            callback()


class PreFightDataTab(QWidget):
    def __init__(self, api: PrizefighterAPI, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.api = api
        self._bouts: dict[int, dict] = {}
        self._loaded_bout_id: int | None = None     # the bout whose data is on screen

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
        self.red.on_career_changed(self.refresh_indicators)
        self.blue.on_career_changed(self.refresh_indicators)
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
        self.save_button.setEnabled(False)
        buttons = QVBoxLayout()
        button_row = QHBoxLayout()
        button_row.addWidget(self.clear_button)
        button_row.addWidget(self.save_button)
        buttons.addLayout(button_row)
        self.status_label = QLabel("Save is available once none of the indicators is red.")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_label.setWordWrap(True)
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
    # Navigator (reads the bouts waiting for pre-fight data)
    # ------------------------------------------------------------------ #
    def refresh(self) -> None:
        today = self.api.get_in_game_date()
        note = "" if today.weekday() == 4 else "  (Not a Friday: shown anyway for now.)"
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
        self._on_bout_changed()   # the same bout stays loaded, so edits in progress are kept

    def _step(self, delta: int) -> None:
        target = self.bout_combo.currentIndex() + delta
        if 0 <= target < self.bout_combo.count():
            self.bout_combo.setCurrentIndex(target)

    def _current_bout(self) -> dict | None:
        return self._bouts.get(self.bout_combo.currentData())

    def _on_bout_changed(self, *_args) -> None:
        bout = self._current_bout()
        bout_id = bout["bout_id"] if bout else None
        if bout_id != self._loaded_bout_id:
            self._load_panels(bout)
        self.previous_button.setEnabled(self.bout_combo.currentIndex() > 0)
        self.next_button.setEnabled(0 <= self.bout_combo.currentIndex() < self.bout_combo.count() - 1)

    def _load_panels(self, bout: dict | None) -> None:
        """Show a bout: each fighter's name and their career statistics, loaded fresh from the database."""
        self._loaded_bout_id = bout["bout_id"] if bout else None
        if bout is None:
            self.red.set_fighter("No bout selected", active=False)
            self.blue.set_fighter("No bout selected", active=False)
            self.red.load_career(None)
            self.blue.load_career(None)
        else:
            self.red.set_fighter(f"{bout['red_name']}  (#{bout['red_fighter_id']})", active=True)
            self.blue.set_fighter(f"{bout['blue_name']}  (#{bout['blue_fighter_id']})", active=True)
            self.red.load_career(self.api.get_prefight_career_baseline(bout["red_fighter_id"]))
            self.blue.load_career(self.api.get_prefight_career_baseline(bout["blue_fighter_id"]))
        self.refresh_indicators()

    # ------------------------------------------------------------------ #
    # Indicators, clear and save
    # ------------------------------------------------------------------ #
    def _career_verdict(self, panel: CornerPanel) -> dict:
        if panel.baseline is None:
            return {"state": "red", "reason": "No bout selected."}
        return self.api.evaluate_career_update(panel.baseline, panel.career_values())

    def refresh_indicators(self) -> None:
        """Career statistics follow the rules above; the unbuilt sections are red (or amber, see the flag)."""
        for panel, indicators in ((self.red, self.red_indicators), (self.blue, self.blue_indicators)):
            for name, indicator in indicators.items():
                if name == CAREER_SECTION:
                    verdict = self._career_verdict(panel)
                    indicator.set_state(verdict["state"], verdict["reason"])
                elif TREAT_UNBUILT_SECTIONS_AS_READY:
                    indicator.set_state("amber", "Not built yet (counted as ready)")
                else:
                    indicator.set_state("red", "Not built yet")
        self._update_save_enabled()

    def _all_states(self) -> list[str]:
        return [i.state for d in (self.red_indicators, self.blue_indicators) for i in d.values()]

    def _update_save_enabled(self) -> None:
        """Save needs a bout and no red indicator among the ten."""
        self.save_button.setEnabled(self._current_bout() is not None and "red" not in self._all_states())

    def clear(self) -> None:
        """Put the fields back as loaded: the record from the last in-game year, or zeros."""
        self.red.clear()
        self.blue.clear()
        self.refresh_indicators()
        self.status_label.setText("Reset to the loaded career statistics.")

    def save(self) -> None:
        """Write a new career statistics record for each fighter whose section is green; amber writes nothing."""
        bout = self._current_bout()
        if bout is None or "red" in self._all_states():
            return
        updates, names = [], []
        for panel, indicators, fighter_id, name in (
            (self.red, self.red_indicators, bout["red_fighter_id"], bout["red_name"]),
            (self.blue, self.blue_indicators, bout["blue_fighter_id"], bout["blue_name"]),
        ):
            if indicators[CAREER_SECTION].state == "green":
                updates.append((fighter_id, panel.career_values()))
                names.append(name)
        if not updates:
            self.status_label.setText("Nothing to save: both fighters' career statistics are unchanged.")
            return
        try:
            self.api.save_prefight_career_statistics(updates)
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot save", str(exc))
            return
        self._load_panels(bout)   # the saved records are now the loaded ones (amber)
        self.status_label.setText("Saved career statistics for " + " and ".join(names) + ".")
