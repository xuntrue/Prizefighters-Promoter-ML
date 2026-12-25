"""Results tab: record how a bout ended (the `completed` stage).

Top: choose a card (event) and one of its bouts. Results can only be recorded on the day of the event,
so on any other in-game date everything below the navigator stays disabled.

Then choose how much of the bout was seen:
* SPECTATE  - watched it: scorecards and punch statistics round by round, plus the aftermath;
* TOTAL     - watched it, but enter totals only (per judge, per fighter), plus the aftermath;
* SIMULATED - pressed the game's simulate button: only the winner, method and (KO/TKO) round.

Pages: Result, Scorecards, Punch statistics, Aftermath (the last three are off for SIMULATED).
The grids are rebuilt whenever the result changes how many rounds were fought; numbers already typed
are kept where they still fit. Rows are created left to right, top to bottom, so TAB follows that order.

Save validates everything through the API (every problem listed in one pop-up), asks for confirmation,
then saves the result, updates both fighters' records and completes the bout. Clear asks first.
"""

from __future__ import annotations
from dataclasses import replace
from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from api.PrizeFighterAPI import (
    AFTERMATH_TENDENCIES,
    CLOCK_SPEEDS,
    DECISIONS,
    DEFAULT_CLOCK_SPEED,
    DRAW,
    JUDGES,
    MAX_PRIZE_MONEY,
    PUNCH_FIELDS,
    PUNCH_LABELS,
    PUNCH_TARGETS,
    PUNCH_TYPES,
    ROUND_SECONDS,
    STOPPAGES,
    TENDENCY_PAIRS,
    TKO_REASONS,
    WIN_METHODS,
    Aftermath,
    BoutResult,
    PrizefighterAPI,
    PunchStats,
    ScoreCard,
    card_totals,
    decision_from_cards,
    describe_decision,
    format_stoppage_time,
    knockdown_score,
    parse_stoppage_time,
)
from ui.dialogs import confirm_warning

RED_COLOUR, BLUE_COLOUR = "#d32f2f", "#1976d2"
GOOD_COLOUR, BAD_COLOUR = "#2e7d32", "#d32f2f"
MODES = {
    "SPECTATE": "Watched the bout: round-by-round scorecards and punch statistics, plus the aftermath.",
    "TOTAL": "Watched the bout, but enter only the totals (per judge, per fighter), plus the aftermath.",
    "SIMULATED": "Used the game's simulate button: only the winner, the method and (for KO/TKO) the round.",
}
NO_REASON = "(not given)"
DRAW_NAMES = {"UD": "unanimous draw", "SD": "split draw", "MD": "majority draw"}
DEFAULT_TIME = "0'00\"00"
PUNCH_NOTE = ("Each round: L (landed) then T (thrown); landed can't be more than thrown, and the six punch types "
              "must add up to head + body (for landed and for thrown). Counters are in neither sum.")
MAX_ROUND_PUNCHES, MAX_TOTAL_PUNCHES = 999, 99_999
_TENDENCY_LABELS = {name: f"{a} vs {b}" for name, a, b, _group in TENDENCY_PAIRS}


def _spin(low: int, high: int, value: int, width: int = 58) -> QSpinBox:
    """A spin box that never shrinks below what its largest number needs in the CURRENT font (Windows at 150%
    needs more than the bare `width`). Wide grids (e.g. 12 rounds of punches) then scroll sideways instead
    of squeezing the boxes until the numbers are cut off."""
    spin = QSpinBox()
    spin.setRange(low, high)
    spin.setValue(value)
    spin.setAlignment(Qt.AlignmentFlag.AlignRight)
    hint = spin.sizeHint().width()
    spin.setMinimumWidth(max(width, hint) if isinstance(hint, int) else width)
    return spin


def _subheader(text: str) -> QLabel:
    label = QLabel(text)
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    label.setStyleSheet("color: #666;")
    return label


def _header(text: str) -> QLabel:
    label = QLabel(text)
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    label.setStyleSheet("font-weight: bold;")
    return label


class ResultsTab(QWidget):
    def __init__(self, api: PrizefighterAPI, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.api = api
        self._bouts: dict[int, dict] = {}
        self.mode: str | None = None
        self.event_open = False
        self.score_total_labels: dict[tuple, QLabel] = {}
        self.punch_total_labels: dict[tuple, QLabel] = {}
        # values typed into the grids, kept across rebuilds: (kind, ...) -> int
        self._scores: dict[tuple, int] = {}
        self._punches: dict[tuple, int] = {}
        self.score_spins: dict[tuple, QSpinBox] = {}
        self.punch_spins: dict[tuple, QSpinBox] = {}

        layout = QVBoxLayout(self)
        layout.addWidget(self._build_navigator())
        layout.addWidget(self._build_mode_row())

        self.pages = QTabWidget()
        self.result_page = self._build_result_page()
        self.scorecard_area, self.punch_area = QScrollArea(), QScrollArea()
        for area in (self.scorecard_area, self.punch_area):
            area.setWidgetResizable(True)
        self.scorecard_page = self._wrap_with_note(self.scorecard_area, "score_note")
        self.punch_page = self._build_punch_page()
        self.aftermath_page = self._build_aftermath_page()
        self.pages.addTab(self.result_page, "Result")
        self.pages.addTab(self.scorecard_page, "Scorecards")
        self.pages.addTab(self.punch_page, "Punch statistics")
        self.pages.addTab(self.aftermath_page, "Aftermath")
        layout.addWidget(self.pages, 1)

        layout.addWidget(self._build_bottom())   # the status label lives here, outside the disabled pages
        self.refresh()

    # ------------------------------------------------------------------ #
    # Layout
    # ------------------------------------------------------------------ #
    def _build_navigator(self) -> QWidget:
        box = QGroupBox("Event and bout")
        outer = QVBoxLayout(box)
        self.banner = QLabel("")
        self.banner.setWordWrap(True)
        outer.addWidget(self.banner)
        row = QHBoxLayout()
        self.card_combo = QComboBox()
        self.card_combo.setPlaceholderText("Select an event")
        self.previous_button = QPushButton("< Previous")
        self.bout_combo = QComboBox()
        self.bout_combo.setPlaceholderText("Select a bout")
        self.next_button = QPushButton("Next >")
        row.addWidget(QLabel("Event"))
        row.addWidget(self.card_combo, 1)
        row.addWidget(QLabel("Bout"))
        row.addWidget(self.previous_button)
        row.addWidget(self.bout_combo, 2)
        row.addWidget(self.next_button)
        outer.addLayout(row)
        self.card_combo.currentIndexChanged.connect(self._on_card_changed)
        self.bout_combo.currentIndexChanged.connect(self._on_bout_changed)
        self.previous_button.clicked.connect(lambda: self._step(-1))
        self.next_button.clicked.connect(lambda: self._step(1))
        return box

    def _build_mode_row(self) -> QWidget:
        box = QGroupBox("How was the bout recorded?")
        row = QHBoxLayout(box)
        self.mode_buttons: dict[str, QPushButton] = {}
        for mode, tip in MODES.items():
            button = QPushButton(mode)
            button.setCheckable(True)
            button.setToolTip(tip)
            button.setMinimumWidth(120)
            button.clicked.connect(lambda _checked=False, m=mode: self.choose_mode(m))
            row.addWidget(button)
            self.mode_buttons[mode] = button
        self.mode_note = QLabel("")
        self.mode_note.setWordWrap(True)
        row.addWidget(self.mode_note, 1)
        # the game clock the bout was played at, far right (not for SIMULATED: the bout isn't played)
        self.clock_label = QLabel("Clock time")
        self.clock_combo = QComboBox()
        for speed in CLOCK_SPEEDS:
            self.clock_combo.addItem(speed.capitalize(), speed)
        self.clock_combo.setToolTip(" ".join(
            f"{speed.capitalize()}: a round lasts {ROUND_SECONDS[speed]} real seconds." for speed in CLOCK_SPEEDS)
            + " The game's default is Double.")
        self.clock_combo.setCurrentIndex(self.clock_combo.findData(DEFAULT_CLOCK_SPEED))
        row.addWidget(self.clock_label)
        row.addWidget(self.clock_combo)
        return box

    def _build_result_page(self) -> QWidget:
        page = QWidget()
        grid = QGridLayout(page)
        grid.setColumnStretch(2, 1)
        self.winner_combo = QComboBox()
        self.method_combo = QComboBox()
        self._fill_methods(draw=False)
        self.end_round_spin = _spin(1, 12, 1)
        self.end_round_spin.setMaximumWidth(90)
        self.time_edit = QLineEdit(DEFAULT_TIME)
        self.time_edit.setInputMask("9'99\"99")
        self.time_edit.setToolTip("Time within the round when it was stopped: minutes'seconds\"hundredths")
        self.time_edit.setMaximumWidth(90)
        self.reason_combo = QComboBox()
        self.reason_combo.addItem(NO_REASON, None)
        for reason in TKO_REASONS:
            self.reason_combo.addItem(reason, reason)
        rows = (("Result", self.winner_combo), ("Method", self.method_combo), ("Round it ended", self.end_round_spin),
                ("Stoppage time", self.time_edit), ("TKO reason", self.reason_combo))
        for row, (caption, widget) in enumerate(rows):
            grid.addWidget(QLabel(caption), row, 0)
            grid.addWidget(widget, row, 1)
        self.result_note = QLabel("")
        self.result_note.setWordWrap(True)
        grid.addWidget(self.result_note, len(rows), 0, 1, 3)
        grid.setRowStretch(len(rows) + 1, 1)
        self.winner_combo.currentIndexChanged.connect(self._winner_changed)
        for signal in (self.method_combo.currentIndexChanged, self.end_round_spin.valueChanged):
            signal.connect(self._result_changed)
        return page

    def _wrap_with_note(self, area: QScrollArea, note_name: str) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(area, 1)
        note = QLabel("")
        note.setWordWrap(True)
        layout.addWidget(note)
        setattr(self, note_name, note)
        return page

    def _build_punch_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.punch_tabs = QTabWidget()          # one sub-page per fighter
        self.red_punch_area, self.blue_punch_area = QScrollArea(), QScrollArea()
        for area in (self.red_punch_area, self.blue_punch_area):
            area.setWidgetResizable(True)        # fills the page when it fits ...
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)   # ... scrolls sideways when not
        self.punch_tabs.addTab(self.red_punch_area, "Red corner")
        self.punch_tabs.addTab(self.blue_punch_area, "Blue corner")
        layout.addWidget(self.punch_tabs, 1)
        self.punch_note = QLabel(PUNCH_NOTE)
        self.punch_note.setWordWrap(True)
        layout.addWidget(self.punch_note)
        return page

    def _build_aftermath_page(self) -> QWidget:
        page = QWidget()
        row = QHBoxLayout(page)
        self.aftermath_spins: dict[str, dict[str, QSpinBox]] = {}
        self.aftermath_boxes: dict[str, QGroupBox] = {}
        for corner in ("red", "blue"):
            box = QGroupBox()
            grid = QGridLayout(box)
            grid.setColumnStretch(2, 1)          # keep the spin boxes compact
            spins = {
                "prize_money": _spin(0, MAX_PRIZE_MONEY, 0, 90),
                "fans": _spin(0, 99_999_999, 0, 110),
                "xp": _spin(0, 9_999_999, 0, 110),
            }
            for name in AFTERMATH_TENDENCIES:
                spins[name] = _spin(-100, 100, 0, 70)
            captions = {"prize_money": f"Prize money (0-{MAX_PRIZE_MONEY})", "fans": "Fans", "xp": "XP gained"}
            line = 0
            for name, spin in spins.items():
                if name == AFTERMATH_TENDENCIES[0]:
                    caption = QLabel("Tendency changes")
                    caption.setStyleSheet("font-weight: bold; margin-top: 10px;")
                    grid.addWidget(caption, line, 0, 1, 2)
                    line += 1
                grid.addWidget(QLabel(captions[name] if name in captions else _TENDENCY_LABELS[name]), line, 0)
                grid.addWidget(spin, line, 1)
                line += 1
            grid.setRowStretch(line, 1)
            self.aftermath_spins[corner] = spins
            self.aftermath_boxes[corner] = box
            row.addWidget(box, 1)
        return page

    def _build_bottom(self) -> QWidget:
        box = QWidget()
        row = QHBoxLayout(box)
        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        row.addWidget(self.status_label, 1)
        self.undo_button = QPushButton("Undo result")
        self.undo_button.setToolTip("Fight night only: remove this bout's saved result so it can be recorded again.")
        self.undo_button.clicked.connect(self.undo)
        row.addWidget(self.undo_button)
        self.clear_button = QPushButton("Clear")
        self.save_button = QPushButton("Save result")
        self.save_button.setDefault(True)
        self.clear_button.clicked.connect(self.clear)
        self.save_button.clicked.connect(self.save)
        row.addWidget(self.clear_button)
        row.addWidget(self.save_button)
        return box

    # ------------------------------------------------------------------ #
    # Navigator
    # ------------------------------------------------------------------ #
    def refresh(self) -> None:
        """Re-read the events. Keeps the chosen event and bout (and anything typed) if they still exist."""
        keep = self.card_combo.currentData()
        cards = self.api.get_result_cards()
        today = self.api.get_in_game_date().isoformat()
        self.card_combo.blockSignals(True)
        self.card_combo.clear()
        for card in cards:
            day = date.fromisoformat(card["card_date"]).strftime("%a %d %b %Y")
            todo = card["open_count"]
            status = f"{todo} of {card['bout_count']} to record" if todo else "all recorded"
            marker = "  (today)" if card["card_date"] == today else ""
            self.card_combo.addItem(f"{day}{marker}  -  {card['headline']}  ({status})", card["card_date"])
        if keep is None:                         # default: today's event, else the newest with bouts to record
            keep = next((c["card_date"] for c in cards if c["card_date"] == today), None) or next(
                (c["card_date"] for c in cards if c["open_count"]), None)
        self.card_combo.setCurrentIndex(self.card_combo.findData(keep) if keep is not None else -1)
        self.card_combo.blockSignals(False)
        self._on_card_changed()

    def _on_card_changed(self, *_args) -> None:
        card_date = self.card_combo.currentData()
        keep = self.bout_combo.currentData()
        self._bouts = {}
        self.bout_combo.blockSignals(True)
        self.bout_combo.clear()
        if card_date is not None:
            card = self.api.get_card_for_date(date.fromisoformat(card_date))
            for b in (card["bouts"] if card else []):
                self._bouts[b["bout_id"]] = b
                done = "  [recorded]" if b["status"] == "completed" else ""
                self.bout_combo.addItem(
                    f"{b['category'].title()}: {b['red_name']} vs {b['blue_name']}  "
                    f"({b['weight_class']}, {b['scheduled_rounds']} rounds){done}",
                    b["bout_id"],
                )
            open_, message = self.api.get_results_status(date.fromisoformat(card_date))
        else:
            open_, message = False, "No events yet: save a card in the Cards tab first."
        self.event_open = open_
        self.banner.setText(message)
        self.banner.setStyleSheet(f"color: {GOOD_COLOUR if open_ else BAD_COLOUR};")
        index = self.bout_combo.findData(keep) if keep is not None else -1
        if index < 0:                            # default: the first bout still to record
            index = next((i for i in range(self.bout_combo.count())
                          if self._bouts[self.bout_combo.itemData(i)]["status"] != "completed"), -1)
        self.bout_combo.setCurrentIndex(index)
        self.bout_combo.blockSignals(False)
        self._on_bout_changed(force=keep != self.bout_combo.currentData())

    def _step(self, delta: int) -> None:
        target = self.bout_combo.currentIndex() + delta
        if 0 <= target < self.bout_combo.count():
            self.bout_combo.setCurrentIndex(target)

    def current_bout(self) -> dict | None:
        return self._bouts.get(self.bout_combo.currentData())

    def _on_bout_changed(self, *_args, force: bool = True) -> None:
        bout = self.current_bout()
        self.previous_button.setEnabled(self.bout_combo.currentIndex() > 0)
        self.next_button.setEnabled(0 <= self.bout_combo.currentIndex() < self.bout_combo.count() - 1)
        if force or getattr(self, "_shown_bout", None) != (bout["bout_id"] if bout else None):
            self._shown_bout = bout["bout_id"] if bout else None
            self._load_bout(bout)
        else:
            self._update_enabled()

    def _load_bout(self, bout: dict | None) -> None:
        """A new bout: no mode chosen yet, everything back to its defaults."""
        self.mode = None
        self._scores.clear()
        self._punches.clear()
        self.winner_combo.blockSignals(True)
        self.winner_combo.clear()
        self.winner_combo.addItem("(choose)", None)
        if bout:
            self.winner_combo.addItem(f"{bout['red_name']} wins (red corner)", "red")
            self.winner_combo.addItem(f"{bout['blue_name']} wins (blue corner)", "blue")
            self.winner_combo.addItem("Decision draw", DRAW)
            self.end_round_spin.setRange(1, bout["scheduled_rounds"])
            self.aftermath_boxes["red"].setTitle(f"Red corner: {bout['red_name']}")
            self.aftermath_boxes["blue"].setTitle(f"Blue corner: {bout['blue_name']}")
            self.punch_tabs.setTabText(0, f"Red: {bout['red_name']}")
            self.punch_tabs.setTabText(1, f"Blue: {bout['blue_name']}")
        self.winner_combo.setCurrentIndex(0)
        self.winner_combo.blockSignals(False)
        self._reset_inputs()
        self.status_label.setText("")
        if bout and bout["status"] == "completed":
            saved = self.api.get_bout_result(bout["bout_id"])
            self.status_label.setText(f"Result already recorded: {self._describe_saved(bout, saved)}.")

    # ------------------------------------------------------------------ #
    # Modes and enabling
    # ------------------------------------------------------------------ #
    def _can_record(self) -> bool:
        bout = self.current_bout()
        return bool(bout) and self.event_open and bout["status"] != "completed"

    def choose_mode(self, mode: str) -> None:
        if not self._can_record():
            self._update_enabled()
            return
        if self.mode not in (None, mode) and not confirm_warning(
            self, "Change how the bout was recorded",
            f"Switch from {self.mode} to {mode}?",
            "The scorecards and punch statistics typed so far are cleared. The result and aftermath are kept.",
            confirm_label="Switch",
        ):
            self._update_enabled()
            return
        if self.mode != mode:
            self._scores.clear()
            self._punches.clear()
        self.mode = mode
        self._rebuild_grids()

    def _update_enabled(self) -> None:
        can = self._can_record()
        for mode, button in self.mode_buttons.items():
            button.setEnabled(can)
            button.setChecked(mode == self.mode)
        active = can and self.mode is not None
        self.pages.setEnabled(active)
        detailed = active and self.mode != "SIMULATED"
        for index in (1, 2, 3):                  # Scorecards, Punch statistics, Aftermath
            self.pages.setTabEnabled(index, detailed)
        self.clock_combo.setEnabled(detailed)
        self.clock_label.setEnabled(detailed)
        self.save_button.setEnabled(active)
        self.clear_button.setEnabled(active)
        bout = self.current_bout()
        self.undo_button.setEnabled(bool(bout) and self.event_open and bout["status"] == "completed")
        if not can:
            bout = self.current_bout()
            self.mode_note.setText("" if bout is None or bout["status"] == "completed" or self.event_open
                                   else "Results can only be recorded on the day of the event.")
        else:
            self.mode_note.setText(MODES[self.mode] if self.mode else "Choose how you followed this bout.")
        self._update_result_widgets()

    # ------------------------------------------------------------------ #
    # The result page
    # ------------------------------------------------------------------ #
    def _fill_methods(self, draw: bool) -> None:
        """A win: UD, SD, MD, KO, TKO. A draw is always a decision: UD, SD or MD (unanimous, split, majority
        draw). Keeps the current choice when it still applies. Emits nothing."""
        keep = self.method_combo.currentData()
        self.method_combo.blockSignals(True)
        self.method_combo.clear()
        if draw:
            for code in DECISIONS:
                self.method_combo.addItem(f"{code} ({DRAW_NAMES[code]})", code)
        else:
            for code in WIN_METHODS:
                self.method_combo.addItem(code, code)
        index = self.method_combo.findData(keep) if keep is not None else -1
        self.method_combo.setCurrentIndex(max(index, 0))
        self.method_combo.blockSignals(False)

    def _winner_changed(self, *_args) -> None:
        self._fill_methods(draw=self.winner_combo.currentData() == DRAW)
        self._result_changed()

    def _method(self) -> str | None:
        side = self.winner_combo.currentData()
        if side == DRAW:
            return DRAW
        return self.method_combo.currentData() if side else None

    def _draw_type(self) -> str | None:
        return self.method_combo.currentData() if self.winner_combo.currentData() == DRAW else None

    def _update_result_widgets(self) -> None:
        method = self._method()
        stoppage = method in STOPPAGES
        self.method_combo.setEnabled(self.winner_combo.currentData() in ("red", "blue", DRAW))
        self.end_round_spin.setEnabled(stoppage)
        self.time_edit.setEnabled(stoppage and self.mode != "SIMULATED")
        self.reason_combo.setEnabled(method == "TKO")
        bout = self.current_bout()
        if bout is None or method is None:
            self.result_note.setText("Choose the winner (or a decision draw), then the method.")
            return
        reached = self._rounds_reached()
        if self.mode == "SIMULATED":
            self.result_note.setText("Simulated: only the result is recorded (no stoppage time, scorecards, "
                                     "punch statistics or aftermath).")
        elif stoppage:
            scored = reached - 1
            self.result_note.setText(
                f"Stopped in round {reached}: scorecards for {'rounds 1-' + str(scored) if scored else 'no round'} "
                f"(round {reached} wasn't completed), punch statistics for rounds 1-{reached}.")
        else:
            self.result_note.setText(f"Went the distance: scorecards and punch statistics for all {reached} rounds. "
                                     f"The scorecards must agree with the decision.")

    def _rounds_reached(self) -> int:
        bout = self.current_bout()
        if bout is None:
            return 0
        return self.end_round_spin.value() if self._method() in STOPPAGES else bout["scheduled_rounds"]

    def _scored_rounds(self) -> int:
        reached = self._rounds_reached()
        return reached - 1 if self._method() in STOPPAGES else reached

    def _result_changed(self, *_args) -> None:
        self._rebuild_grids()

    # ------------------------------------------------------------------ #
    # Grids
    # ------------------------------------------------------------------ #
    def _remember(self) -> None:
        for key, spin in self.score_spins.items():
            self._scores[key] = spin.value()
        for key, spin in self.punch_spins.items():
            self._punches[key] = spin.value()

    def _rebuild_grids(self) -> None:
        """(Re)build the scorecard and punch grids for the current mode and rounds, keeping typed numbers."""
        self._remember()
        self.score_spins, self.punch_spins = {}, {}
        self.score_total_labels: dict[tuple, QLabel] = {}
        self.punch_total_labels: dict[tuple, QLabel] = {}
        bout = self.current_bout()
        if bout is None or self.mode in (None, "SIMULATED"):
            for area in (self.scorecard_area, self.red_punch_area, self.blue_punch_area):
                area.setWidget(QWidget())
            self._update_enabled()
            self._refresh_totals()
            return
        self.scorecard_area.setWidget(self._build_scorecard_grid(bout))
        self.red_punch_area.setWidget(self._build_punch_grid(bout["red_fighter_id"]))
        self.blue_punch_area.setWidget(self._build_punch_grid(bout["blue_fighter_id"]))
        self._update_enabled()
        self._refresh_totals()

    def _columns(self, rounds: int) -> list[int | None]:
        return [None] if self.mode == "TOTAL" else list(range(1, rounds + 1))

    def _build_scorecard_grid(self, bout: dict) -> QWidget:
        """Rounds across; judges down, red then blue for each judge (TAB: left to right, top to bottom)."""
        widget = QWidget()
        grid = QGridLayout(widget)
        scored = self._scored_rounds()
        if scored == 0:
            grid.addWidget(QLabel("Stopped in round 1: there is no completed round to score."), 0, 0)
            return widget
        columns = self._columns(scored)
        for c, rnd in enumerate(columns, start=1):
            grid.addWidget(_header(f"R{rnd}" if rnd else f"Total ({scored} rounds)"), 0, c)
        if self.mode == "SPECTATE":
            grid.addWidget(_header("Total"), 0, len(columns) + 1)
        row = 1
        for judge in JUDGES:
            if judge > 1:                        # a gap between judges (a spacer row: TAB order is unaffected)
                grid.setRowMinimumHeight(row, 8)
                row += 1
            for corner, name, colour in (("red", bout["red_last_name"], RED_COLOUR), ("blue", bout["blue_last_name"], BLUE_COLOUR)):
                label = QLabel(f"Judge {judge}  {name}")
                label.setStyleSheet(f"color: {colour};")
                grid.addWidget(label, row, 0)
                for c, rnd in enumerate(columns, start=1):
                    top = 10 if rnd else 10 * scored
                    key = (judge, rnd, corner)
                    spin = _spin(0, top, self._scores.get(key, top))
                    spin.valueChanged.connect(self._refresh_totals)
                    grid.addWidget(spin, row, c)
                    self.score_spins[key] = spin
                if self.mode == "SPECTATE":
                    total = QLabel("")
                    total.setAlignment(Qt.AlignmentFlag.AlignCenter)
                    grid.addWidget(total, row, len(columns) + 1)
                    self.score_total_labels[(judge, corner)] = total
                row += 1
        grid.setColumnStretch(len(columns) + 2, 1)
        grid.setRowStretch(row, 1)
        return widget

    def _build_punch_grid(self, fighter_id: int) -> QWidget:
        """Rounds across, each round two inputs: L (landed) then T (thrown); one row per punch field, grouped
        as the six punch types, the two targets, counters, then 'Knocked down' (one input per round).
        Inputs are created left to right, so TAB goes R1 L, R1 T, R2 L, ..., then the next row."""
        widget = QWidget()
        grid = QGridLayout(widget)
        grid.setHorizontalSpacing(4)
        columns = self._columns(self._rounds_reached())
        for i, rnd in enumerate(columns):
            c = 1 + 2 * i
            grid.addWidget(_header(f"R{rnd}" if rnd else "Total"), 0, c, 1, 2)
            grid.addWidget(_subheader("L"), 1, c)
            grid.addWidget(_subheader("T"), 1, c + 1)
        total_column = 1 + 2 * len(columns)
        if self.mode == "SPECTATE":
            grid.addWidget(_header("Total"), 0, total_column)
            grid.addWidget(_subheader("L / T"), 1, total_column)
        top = MAX_ROUND_PUNCHES if self.mode == "SPECTATE" else MAX_TOTAL_PUNCHES
        groups = (PUNCH_TYPES, PUNCH_TARGETS, ("counter",), ("knockdowns",))
        r = 1
        for g, group in enumerate(groups):
            if g:                                # a gap between groups (spacer row: TAB order unaffected)
                r += 1
                grid.setRowMinimumHeight(r, 8)
            for name in group:
                r += 1
                grid.addWidget(QLabel("Knocked down" if name == "knockdowns" else PUNCH_LABELS[name]), r, 0)
                for i, rnd in enumerate(columns):
                    c = 1 + 2 * i
                    if name == "knockdowns":     # one number per round, across both sub-columns
                        key = (fighter_id, rnd, name, None)
                        spin = _spin(0, 9 if rnd else 99, self._punches.get(key, 0), 50)
                        spin.valueChanged.connect(self._refresh_totals)
                        grid.addWidget(spin, r, c, 1, 2)
                        self.punch_spins[key] = spin
                        continue
                    for offset, kind in enumerate(("landed", "thrown")):
                        key = (fighter_id, rnd, name, kind)
                        spin = _spin(0, top, self._punches.get(key, 0), 50)
                        spin.setToolTip(f"{PUNCH_LABELS[name]} {kind}" + (f", round {rnd}" if rnd else ""))
                        spin.valueChanged.connect(self._refresh_totals)
                        grid.addWidget(spin, r, c + offset)
                        self.punch_spins[key] = spin
                if self.mode == "SPECTATE":
                    total = QLabel("")
                    total.setAlignment(Qt.AlignmentFlag.AlignCenter)
                    grid.addWidget(total, r, total_column)
                    self.punch_total_labels[(fighter_id, name)] = total
        grid.setColumnStretch(total_column + 1, 1)
        grid.setRowStretch(r + 1, 1)
        return widget

    def _refresh_totals(self, *_args) -> None:
        """Row totals, the cards' verdict, and a warning for landed > thrown."""
        bout = self.current_bout()
        if bout is None or self.mode in (None, "SIMULATED"):
            self.score_note.setText("")
            return
        cards = self._scorecards()
        if self.mode == "SPECTATE":
            totals = card_totals(cards)
            for (judge, corner), label in self.score_total_labels.items():
                label.setText(str(totals[judge][0 if corner == "red" else 1]))
        method = self._method()
        if not cards:
            self.score_note.setText("No scorecards for this result.")
        else:
            totals = card_totals(cards)
            said, side = decision_from_cards(totals)
            shown = "   ".join(f"Judge {j}: {r}-{b}" for j, (r, b) in totals.items())
            verdict = describe_decision(said, None) if side is None else f"{said} for {bout[side + '_last_name']}"
            if method in DECISIONS + (DRAW,):
                entered = (self._draw_type(), None) if method == DRAW else (method, self.winner_combo.currentData())
                agrees = (said, side) == entered
                colour, extra = (GOOD_COLOUR, "matches the result") if agrees else (BAD_COLOUR, "does NOT match the result")
            else:
                colour, extra = "#666", "a stoppage doesn't need to match the cards"
            note = f"{shown}   →   the cards say {verdict} ({extra})."
            knockdown_problems = self._knockdown_problems(bout)
            if knockdown_problems:                 # knockdowns force a round's score (10-8, 10-7)
                note += "\nKnockdowns: " + "  ".join(knockdown_problems)
                colour = BAD_COLOUR
            self.score_note.setText(note)
            self.score_note.setStyleSheet(f"color: {colour};")
        def total(fighter_id: int, name: str, kind: str | None) -> int:
            return sum(spin.value() for (f, _r, n, k), spin in self.punch_spins.items() if (f, n, k) == (fighter_id, name, kind))

        for (fighter_id, name), label in self.punch_total_labels.items():
            label.setText(str(total(fighter_id, name, None)) if name == "knockdowns"
                          else f"{total(fighter_id, name, 'landed')} / {total(fighter_id, name, 'thrown')}")
        over, unbalanced = [], []
        corner = {bout["red_fighter_id"]: "Red", bout["blue_fighter_id"]: "Blue"}
        for (fighter_id, rnd, name, kind), spin in self.punch_spins.items():
            if kind == "landed" and spin.value() > self.punch_spins[(fighter_id, rnd, name, "thrown")].value():
                over.append(f"{corner[fighter_id]} {PUNCH_LABELS[name]}" + (f" R{rnd}" if rnd else ""))
        for fighter_id, rnd in sorted({(k[0], k[1]) for k in self.punch_spins}, key=lambda x: (x[0], x[1] or 0)):
            for kind in ("landed", "thrown"):
                by_type = sum(self.punch_spins[(fighter_id, rnd, n, kind)].value() for n in PUNCH_TYPES)
                by_target = sum(self.punch_spins[(fighter_id, rnd, n, kind)].value() for n in PUNCH_TARGETS)
                if by_type != by_target:
                    unbalanced.append(f"{corner[fighter_id]}{' R' + str(rnd) if rnd else ''} {kind} "
                                      f"({by_type} by type, {by_target} head + body)")
        messages = []
        if over:
            messages.append("Landed is more than thrown: " + ", ".join(over) + ".")
        if unbalanced:
            messages.append("Punch types don't add up to head + body: " + ", ".join(unbalanced) + ".")
        if messages:
            self.punch_note.setText("  ".join(messages))
            self.punch_note.setStyleSheet(f"color: {BAD_COLOUR};")
        else:
            self.punch_note.setText(PUNCH_NOTE)
            self.punch_note.setStyleSheet("")

    def _knockdown_problems(self, bout: dict) -> list[str]:
        """SPECTATE: scored rounds whose cards don't match what the knockdowns force (the API checks it again)."""
        if self.mode != "SPECTATE":
            return []
        red_id, blue_id = bout["red_fighter_id"], bout["blue_fighter_id"]
        problems = []
        for rnd in sorted({k[1] for k in self.score_spins if k[1] is not None}):
            red_spin = self.punch_spins.get((red_id, rnd, "knockdowns", None))
            blue_spin = self.punch_spins.get((blue_id, rnd, "knockdowns", None))
            if red_spin is None or blue_spin is None:
                continue
            forced = knockdown_score(red_spin.value(), blue_spin.value())
            if forced is None:
                continue
            _side, red_score, blue_score = forced
            wrong = [j for j in JUDGES if (self.score_spins[(j, rnd, "red")].value(),
                                           self.score_spins[(j, rnd, "blue")].value()) != (red_score, blue_score)]
            if wrong:
                problems.append(f"R{rnd} must be {red_score}-{blue_score} ({bout['red_last_name']}-{bout['blue_last_name']}) "
                                f"on every card (judge{'s' * (len(wrong) > 1)} {', '.join(map(str, wrong))}).")
        return problems

    # ------------------------------------------------------------------ #
    # Reading the form
    # ------------------------------------------------------------------ #
    def _scorecards(self) -> tuple[ScoreCard, ...]:
        cards = []
        for judge in JUDGES:
            for rnd in sorted({k[1] for k in self.score_spins if k[0] == judge}, key=lambda r: r or 0):
                cards.append(ScoreCard(judge, rnd, self.score_spins[(judge, rnd, "red")].value(),
                                       self.score_spins[(judge, rnd, "blue")].value()))
        return tuple(cards)

    def build_result(self) -> BoutResult:
        bout = self.current_bout()
        side = self.winner_combo.currentData()
        method = self._method() or ""
        winner = {"red": bout["red_fighter_id"], "blue": bout["blue_fighter_id"]}.get(side)
        stoppage = method in STOPPAGES
        time = None
        if stoppage and self.mode != "SIMULATED":
            time = parse_stoppage_time(self.time_edit.text())
            if time is None:
                time = -1                        # unreadable: the API reports it
        result = BoutResult(
            mode=self.mode or "",
            winner_fighter_id=winner,
            method=method,
            end_round=self.end_round_spin.value() if stoppage else None,
            stoppage_time_cs=time,
            tko_reason=self.reason_combo.currentData() if method == "TKO" else None,
            draw_type=self._draw_type(),
            clock_speed=None if self.mode == "SIMULATED" else self.clock_combo.currentData(),
        )
        if self.mode in (None, "SIMULATED"):
            return result
        punches = []
        for fighter_id in (bout["red_fighter_id"], bout["blue_fighter_id"]):
            for rnd in sorted({k[1] for k in self.punch_spins if k[0] == fighter_id}, key=lambda r: r or 0):
                counts = {name: (self.punch_spins[(fighter_id, rnd, name, "landed")].value(),
                                 self.punch_spins[(fighter_id, rnd, name, "thrown")].value()) for name in PUNCH_FIELDS}
                punches.append(PunchStats(fighter_id, rnd, counts, self.punch_spins[(fighter_id, rnd, "knockdowns", None)].value()))
        aftermath = []
        for corner, fighter_id in (("red", bout["red_fighter_id"]), ("blue", bout["blue_fighter_id"])):
            spins = self.aftermath_spins[corner]
            aftermath.append(Aftermath(fighter_id, spins["prize_money"].value(), spins["fans"].value(), spins["xp"].value(),
                                       {name: spins[name].value() for name in AFTERMATH_TENDENCIES}))
        return replace(result, scorecards=self._scorecards(), punches=tuple(punches), aftermath=tuple(aftermath))

    # ------------------------------------------------------------------ #
    # Clear and save
    # ------------------------------------------------------------------ #
    def _reset_inputs(self) -> None:
        for widget in (self.winner_combo, self.method_combo, self.end_round_spin, self.reason_combo):
            widget.blockSignals(True)
        self.winner_combo.setCurrentIndex(0)
        self._fill_methods(draw=False)
        self.method_combo.setCurrentIndex(0)
        self.end_round_spin.setValue(1)
        self.reason_combo.setCurrentIndex(0)
        self.time_edit.setText(DEFAULT_TIME)
        self.clock_combo.setCurrentIndex(self.clock_combo.findData(DEFAULT_CLOCK_SPEED))
        for widget in (self.winner_combo, self.method_combo, self.end_round_spin, self.reason_combo):
            widget.blockSignals(False)
        for spins in self.aftermath_spins.values():
            for spin in spins.values():
                spin.setValue(0)
        self._scores.clear()
        self._punches.clear()
        self.score_spins, self.punch_spins = {}, {}
        self._rebuild_grids()

    def clear(self) -> None:
        if not confirm_warning(self, "Clear the result", "Clear everything typed for this bout?",
                               "The result, scorecards, punch statistics, aftermath and clock time go back to their defaults. "
                               "The recording mode is kept.", confirm_label="Clear"):
            return
        self._reset_inputs()
        self.status_label.setText("Cleared.")

    def save(self) -> None:
        bout = self.current_bout()
        if bout is None or not self._can_record() or self.mode is None:
            return
        result = self.build_result()
        problems = self.api.validate_bout_result(bout["bout_id"], result)
        if problems:
            QMessageBox.warning(self, "Cannot save the result", "\n".join(problems))
            return
        if not confirm_warning(
            self, "Save the result",
            f"Save: {self._describe(bout, result)}?",
            f"Recorded as {result.mode}. Both fighters' records are updated and the bout is marked completed"
            + ("." if result.mode == "SIMULATED" else
               "; new career statistics and tendencies records are added from this bout where the Friday "
               "pre-fight data is current.") + " It can be undone on fight night with Undo result.",
            confirm_label="Save result",
        ):
            return
        try:
            summary = self.api.record_bout_result(bout["bout_id"], result)
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot save the result", str(exc))
            return
        self.refresh()                           # the event list and this bout now show it as recorded
        next_index = next((i for i in range(self.bout_combo.count())
                           if self._bouts[self.bout_combo.itemData(i)]["status"] != "completed"), None)
        if next_index is not None:
            self.bout_combo.setCurrentIndex(next_index)   # on to the next bout still to record
        else:
            self._load_bout(self.current_bout())
        self.status_label.setText(f"Saved: {self._describe(bout, result)}. Records updated. "
                                  + self._describe_updates(bout, summary))

    def undo(self) -> None:
        """Fight night only: take back exactly what saving this bout's result added, so it can be recorded again."""
        bout = self.current_bout()
        if bout is None or not self.event_open or bout["status"] != "completed":
            return
        saved = self.api.get_bout_result(bout["bout_id"])
        if not confirm_warning(
            self, "Undo the result",
            f"Undo the saved result: {self._describe_saved(bout, saved)}?",
            "The scorecards, punch statistics and aftermath are deleted, both records go back, the career statistics, "
            "tendencies and skills records added tonight are deleted, and a belt won tonight goes back to its "
            "previous holder. The bout is open to record again.",
            confirm_label="Undo result",
        ):
            return
        try:
            self.api.undo_bout_result(bout["bout_id"])
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot undo the result", str(exc))
            return
        self.refresh()
        self._load_bout(self.current_bout())
        self._update_enabled()
        self.status_label.setText(f"Undone: {self._describe_saved(bout, saved)}. Record the bout again.")

    # ------------------------------------------------------------------ #
    # Wording
    # ------------------------------------------------------------------ #
    @staticmethod
    def _describe(bout: dict, result: BoutResult) -> str:
        if result.method == DRAW:
            kind = f" ({DRAW_NAMES[result.draw_type]})" if result.draw_type in DRAW_NAMES else ""
            return f"{bout['red_name']} and {bout['blue_name']} draw{kind}"
        winner, loser = ((bout["red_name"], bout["blue_name"]) if result.winner_fighter_id == bout["red_fighter_id"]
                         else (bout["blue_name"], bout["red_name"]))
        text = f"{winner} beats {loser} by {result.method}"
        if result.method in STOPPAGES:
            text += f" in round {result.end_round}"
            if result.stoppage_time_cs is not None and result.stoppage_time_cs >= 0:
                text += f" at {format_stoppage_time(result.stoppage_time_cs)}"
            if result.tko_reason:
                text += f" ({result.tko_reason})"
        return text

    @staticmethod
    def _describe_updates(bout: dict, summary: dict) -> str:
        """'Career statistics: Medina updated, Stone skipped (no pre-fight data ...). Tendencies: ...'"""
        if not summary:
            return ""
        names = {bout["red_fighter_id"]: bout["red_last_name"], bout["blue_fighter_id"]: bout["blue_last_name"]}
        parts = [summary["title"]] if summary.get("title") else []      # e.g. "Medina is the new Welterweight champion."
        for key, title in (("career_statistics", "Career statistics"), ("tendencies", "Tendencies"), ("skills", "Skills")):
            outcomes = summary.get(key, {})
            if outcomes and all(o == "a simulated bout records no fight data" for o in outcomes.values()):
                return " ".join(parts + ["No career statistics, tendencies or skills from a simulated bout."])
            bits = [f"{names[f]} updated" if isinstance(o, int) else f"{names[f]} not updated ({o})"
                    for f, o in outcomes.items()]
            parts.append(f"{title}: {', '.join(bits)}.")
        return " ".join(parts)

    def _describe_saved(self, bout: dict, saved: dict | None) -> str:
        if saved is None:
            return "(not found)"
        return self._describe(bout, BoutResult(saved["recording_mode"], saved["winner_fighter_id"], saved["method"],
                                               saved["end_round"] if saved["method"] in STOPPAGES else None,
                                               saved["stoppage_time_cs"], saved["tko_reason"],
                                               saved.get("draw_type"))) + (
            f" ({saved['recording_mode']}, {saved['clock_speed'].capitalize()} clock)" if saved.get("clock_speed")
            else f" ({saved['recording_mode']})")
