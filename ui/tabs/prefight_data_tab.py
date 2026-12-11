from __future__ import annotations

from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSlider,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from api.PrizeFighterAPI import (
    CAREER_STAT_FIELDS,
    TENDENCY_MAX,
    TENDENCY_MIN,
    TENDENCY_PAIRS,
    CareerStatistics,
    PrefightBaseline,
    PrizefighterAPI,
    Tendencies,
    TendencyBaseline,
)

SECTIONS = ("Profile", "Attributes", "Skills", "Tendencies", "Career statistics")
CAREER_SECTION = "Career statistics"
TENDENCY_SECTION = "Tendencies"
RED_COLOUR, BLUE_COLOUR = "#d32f2f", "#1976d2"

# While Profile, Attributes and Skills are unbuilt their indicators are red, which keeps Save disabled.
# Flip this to True to count them as ready (amber) and try saving career statistics and tendencies.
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


def _short_date(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d %b %Y")


class TendencyRow:
    """One tendency on the form: QSpinBox, label A, QSlider, label B (0 = all A, 100 = all B).

    The spin box is there for exact values; it and the slider always show the same number.
    `on_change` is called once per change, whichever of the two was used.
    """

    def __init__(self, label_a: str, label_b: str, on_change) -> None:
        self._on_change = on_change
        self.spin = QSpinBox()
        self.spin.setRange(TENDENCY_MIN, TENDENCY_MAX)
        self.label_a = QLabel(label_a)
        self.label_a.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(TENDENCY_MIN, TENDENCY_MAX)
        self.slider.setPageStep(10)
        self.slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.slider.setTickInterval(10)
        self.slider.setToolTip(f"{TENDENCY_MIN} = all {label_a}, {TENDENCY_MAX} = all {label_b}")
        self.label_b = QLabel(label_b)
        self.spin.valueChanged.connect(self._from_spin)
        self.slider.valueChanged.connect(self._from_slider)

    def _from_spin(self, value: int) -> None:
        self.slider.blockSignals(True)
        self.slider.setValue(value)
        self.slider.blockSignals(False)
        self._on_change()

    def _from_slider(self, value: int) -> None:
        self.spin.blockSignals(True)
        self.spin.setValue(value)
        self.spin.blockSignals(False)
        self._on_change()

    def value(self) -> int:
        return self.spin.value()

    def set_value(self, value: int) -> None:
        """Set both widgets without reporting a change (used when loading)."""
        for widget in (self.spin, self.slider):
            widget.blockSignals(True)
            widget.setValue(value)
            widget.blockSignals(False)


class CornerPanel(QGroupBox):
    """One fighter's data for the selected bout, split over five small tabs."""

    def __init__(self, corner: str, colour: str, parent: QWidget | None = None) -> None:
        super().__init__(f"{corner} corner", parent)
        self.baseline: PrefightBaseline | None = None      # what the career statistics fields were loaded with
        self.career_spins: dict[str, QSpinBox] = {}
        self.tendency_baseline: TendencyBaseline | None = None   # what the tendencies were loaded with
        self.tendency_rows: dict[str, TendencyRow] = {}
        self._change_callbacks: list = []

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
                spin.valueChanged.connect(self._changed)
                self.career_spins[field] = spin
                form.addRow(field.replace("_", " ").capitalize(), spin)
            layout.addLayout(form)
            self.career_note = QLabel("")
            self.career_note.setWordWrap(True)
            layout.addWidget(self.career_note)
        elif name == TENDENCY_SECTION:
            layout.addLayout(self._build_tendencies())
            self.tendency_note = QLabel("")
            self.tendency_note.setWordWrap(True)
            layout.addWidget(self.tendency_note)
        else:
            placeholder = QLabel(f"{name} fields go here")
            placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
            placeholder.setFrameShape(QFrame.Shape.StyledPanel)
            placeholder.setMinimumHeight(160)
            layout.addWidget(placeholder)
        layout.addStretch()
        return page

    def _build_tendencies(self) -> QGridLayout:
        """The five whole-bout tendencies, then 'First half' and 'Second half' groups of two.

        One grid for all rows, so the spin boxes, labels and sliders line up in columns.
        """
        grid = QGridLayout()
        grid.setColumnStretch(2, 1)          # the sliders take the spare width
        row, group = 0, ""
        for field, label_a, label_b, row_group in TENDENCY_PAIRS:
            if row_group != group:           # the spacer and caption before each half
                caption = QLabel(row_group)
                caption.setStyleSheet("font-weight: bold; margin-top: 10px;")
                grid.addWidget(caption, row, 0, 1, 4)
                row += 1
                group = row_group
            tendency = TendencyRow(label_a, label_b, self._changed)
            tendency.set_value(getattr(Tendencies(), field))
            grid.addWidget(tendency.spin, row, 0)
            grid.addWidget(tendency.label_a, row, 1)
            grid.addWidget(tendency.slider, row, 2)
            grid.addWidget(tendency.label_b, row, 3)
            self.tendency_rows[field] = tendency
            row += 1
        return grid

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
                f"Loaded from the record of {_short_date(baseline.latest_recorded_on)} (within the last in-game year)."
            )
        elif baseline.latest_recorded_on:
            self.career_note.setText(
                f"The last record ({_short_date(baseline.latest_recorded_on)}) is older than "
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

    # ---- tendencies --------------------------------------------------------
    def load_tendencies(self, baseline: TendencyBaseline | None) -> None:
        """Fill the tendencies from a baseline (None = no bout selected: all 50) and say where they came from."""
        self.tendency_baseline = baseline
        values = baseline.loaded if baseline else Tendencies()
        for field, tendency in self.tendency_rows.items():
            tendency.set_value(getattr(values, field))
        if baseline is None:
            self.tendency_note.setText("")
        elif baseline.has_recent_record:
            self.tendency_note.setText(
                f"Loaded from the record of {_short_date(baseline.latest_recorded_on)} (within the last in-game year)."
            )
        elif baseline.latest_recorded_on:
            self.tendency_note.setText(
                f"The last record ({_short_date(baseline.latest_recorded_on)}) is older than an in-game year, "
                f"so every tendency starts at 50. Set the fighter's current tendencies."
            )
        else:
            self.tendency_note.setText(
                "No tendencies recorded yet: every tendency starts at 50. Set the fighter's current tendencies."
            )

    def tendency_values(self) -> Tendencies:
        return Tendencies(**{field: tendency.value() for field, tendency in self.tendency_rows.items()})

    def reset_tendencies(self) -> None:
        self.load_tendencies(self.tendency_baseline)

    # ---- both --------------------------------------------------------------
    def clear(self) -> None:
        """Reset this corner's built sections to what they were loaded with."""
        self.reset_career()
        self.reset_tendencies()

    def on_changed(self, callback) -> None:
        """Call `callback` whenever any field on this panel changes."""
        self._change_callbacks.append(callback)

    def _changed(self, *_args) -> None:
        for callback in self._change_callbacks:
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
        self.red.on_changed(self.refresh_indicators)
        self.blue.on_changed(self.refresh_indicators)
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
        """Show a bout: each fighter's name, career statistics and tendencies, loaded fresh from the database."""
        self._loaded_bout_id = bout["bout_id"] if bout else None
        if bout is None:
            self.red.set_fighter("No bout selected", active=False)
            self.blue.set_fighter("No bout selected", active=False)
            self.red.load_career(None)
            self.blue.load_career(None)
            self.red.load_tendencies(None)
            self.blue.load_tendencies(None)
        else:
            self.red.set_fighter(f"{bout['red_name']}  (#{bout['red_fighter_id']})", active=True)
            self.blue.set_fighter(f"{bout['blue_name']}  (#{bout['blue_fighter_id']})", active=True)
            self.red.load_career(self.api.get_prefight_career_baseline(bout["red_fighter_id"]))
            self.blue.load_career(self.api.get_prefight_career_baseline(bout["blue_fighter_id"]))
            self.red.load_tendencies(self.api.get_prefight_tendency_baseline(bout["red_fighter_id"]))
            self.blue.load_tendencies(self.api.get_prefight_tendency_baseline(bout["blue_fighter_id"]))
        self.refresh_indicators()

    # ------------------------------------------------------------------ #
    # Indicators, clear and save
    # ------------------------------------------------------------------ #
    def _career_verdict(self, panel: CornerPanel) -> dict:
        if panel.baseline is None:
            return {"state": "red", "reason": "No bout selected."}
        return self.api.evaluate_career_update(panel.baseline, panel.career_values())

    def _tendency_verdict(self, panel: CornerPanel) -> dict:
        if panel.tendency_baseline is None:
            return {"state": "red", "reason": "No bout selected."}
        return self.api.evaluate_tendency_update(panel.tendency_baseline, panel.tendency_values())

    def refresh_indicators(self) -> None:
        """Built sections follow their API rules; the unbuilt ones are red (or amber, see the flag)."""
        for panel, indicators in ((self.red, self.red_indicators), (self.blue, self.blue_indicators)):
            for name, indicator in indicators.items():
                if name in (CAREER_SECTION, TENDENCY_SECTION):
                    verdict = self._career_verdict(panel) if name == CAREER_SECTION else self._tendency_verdict(panel)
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
        """Put the fields back as loaded: the records from the last in-game year, or the starting values."""
        self.red.clear()
        self.blue.clear()
        self.refresh_indicators()
        self.status_label.setText("Reset to the loaded values.")

    def save(self) -> None:
        """Write a new record for every green section (both fighters, all in one transaction); amber writes nothing."""
        bout = self._current_bout()
        if bout is None or "red" in self._all_states():
            return
        career_updates, tendency_updates = [], []
        saved: dict[str, list[str]] = {CAREER_SECTION: [], TENDENCY_SECTION: []}
        for panel, indicators, fighter_id, name in (
            (self.red, self.red_indicators, bout["red_fighter_id"], bout["red_name"]),
            (self.blue, self.blue_indicators, bout["blue_fighter_id"], bout["blue_name"]),
        ):
            if indicators[CAREER_SECTION].state == "green":
                career_updates.append((fighter_id, panel.career_values()))
                saved[CAREER_SECTION].append(name)
            if indicators[TENDENCY_SECTION].state == "green":
                tendency_updates.append((fighter_id, panel.tendency_values()))
                saved[TENDENCY_SECTION].append(name)
        if not career_updates and not tendency_updates:
            self.status_label.setText("Nothing to save: every section is unchanged.")
            return
        try:
            self.api.save_prefight_data(career_updates, tendency_updates)
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot save", str(exc))
            return
        self._load_panels(bout)   # the saved records are now the loaded ones (amber)
        parts = [f"{section.lower()} for {' and '.join(names)}" for section, names in saved.items() if names]
        self.status_label.setText("Saved " + "; ".join(parts) + ".")
