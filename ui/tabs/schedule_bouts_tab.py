"""Schedule Bouts tab: pick a division, two fighters, a Saturday and the scheduled rounds."""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from api.PrizeFighterAPI import (
    CHAMPIONSHIP_ROUNDS,
    ROUND_OPTIONS,
    NewBout,
    PrizefighterAPI,
    comparison_stats,
    describe_game_date,
    format_fighter_name,
)
from ui.dialogs import confirm_warning

BOUT_DATE_CHOICES = 26   # how many upcoming Saturdays the date list offers
DEFAULT_ROUNDS = 10
STATUS_ROLE = int(Qt.ItemDataRole.UserRole) + 1   # extra item data: the bout's status
EMPTY = "\u2014"
RED_COLOR, BLUE_COLOR = "#d32f2f", "#1976d2"
COMPARE_ROWS = ("age", "wins", "kos", "losses", "draws")   # the rows compared under the two corners


class ScheduleBoutsTab(QWidget):
    def __init__(self, api: PrizefighterAPI, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.api = api
        self._eligible: list[dict] = []          # active fighters in the chosen division
        self._rounds_before_title: int | None = None

        layout = QHBoxLayout(self)
        layout.addWidget(self._build_form_panel(), 1)
        layout.addWidget(self._build_bouts_panel(), 1)

        self._connect_signals()
        self.refresh()
        self._reset_form()

    # ------------------------------------------------------------------ #
    # Left side: the scheduling form
    # ------------------------------------------------------------------ #
    def _build_form_panel(self) -> QWidget:
        box = QGroupBox("Schedule a bout")
        outer = QVBoxLayout(box)

        self.banner = QLabel()
        self.banner.setWordWrap(True)
        self.banner.setStyleSheet("font-weight: bold;")
        outer.addWidget(self.banner)

        self.form_widget = QWidget()   # disabled whenever scheduling is closed
        form_layout = QVBoxLayout(self.form_widget)
        form_layout.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.form_widget)

        # --- the bout itself ---
        self.weight_class = QComboBox()
        self.weight_class.setPlaceholderText("Select a weight class")
        self.bout_date = QComboBox()
        self.bout_date.setPlaceholderText("Select a Saturday")
        self.rounds = QComboBox()
        for n in ROUND_OPTIONS:
            self.rounds.addItem(str(n), n)
        form = QFormLayout()
        form.addRow("Weight class", self.weight_class)
        form.addRow("Date", self.bout_date)
        form.addRow("Scheduled rounds", self.rounds)
        form_layout.addLayout(form)

        # --- the two corners side by side, with their stats underneath ---
        form_layout.addLayout(self._build_corners_grid())

        self.championship = QCheckBox("Championship bout")
        self.title_info = QLabel("")
        self.title_info.setWordWrap(True)
        form_layout.addWidget(self.championship)
        form_layout.addWidget(self.title_info)

        buttons = QHBoxLayout()
        self.clear_button = QPushButton("Clear")
        self.schedule_button = QPushButton("Schedule bout")
        self.schedule_button.setDefault(True)
        buttons.addStretch()
        buttons.addWidget(self.clear_button)
        buttons.addWidget(self.schedule_button)
        form_layout.addLayout(buttons)

        self.message_label = QLabel("")
        self.message_label.setWordWrap(True)
        outer.addWidget(self.message_label)   # outside form_widget so it is never greyed out
        outer.addStretch()
        return box

    def _build_corners_grid(self) -> QGridLayout:
        """Red on the left, blue on the right: pickers on top, comparable stats below."""
        self.red = QComboBox()
        self.red.setPlaceholderText("Select the red corner")
        self.blue = QComboBox()
        self.blue.setPlaceholderText("Select the blue corner")
        for combo in (self.red, self.blue):   # long names must not stretch the column
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(14)

        red_heading = QLabel("RED CORNER")
        red_heading.setStyleSheet(f"color: {RED_COLOR}; font-weight: bold;")
        blue_heading = QLabel("BLUE CORNER")
        blue_heading.setStyleSheet(f"color: {BLUE_COLOR}; font-weight: bold;")

        grid = QGridLayout()
        grid.addWidget(red_heading, 0, 0)
        grid.addWidget(blue_heading, 0, 1)
        grid.addWidget(self.red, 1, 0)
        grid.addWidget(self.blue, 1, 1)

        divider = QFrame()
        divider.setFrameShape(QFrame.Shape.HLine)
        divider.setFrameShadow(QFrame.Shadow.Sunken)
        grid.addWidget(divider, 2, 0, 1, 2)

        # one label per stat per corner, laid out so each stat sits on the same row for both fighters
        self._red_stats: dict[str, QLabel] = {}
        self._blue_stats: dict[str, QLabel] = {}
        for row, key in enumerate(COMPARE_ROWS, start=3):
            for column, stats in enumerate((self._red_stats, self._blue_stats)):
                label = QLabel()
                stats[key] = label
                grid.addWidget(label, row, column)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        return grid

    # ------------------------------------------------------------------ #
    # Right side: pending bouts
    # ------------------------------------------------------------------ #
    def _build_bouts_panel(self) -> QWidget:
        box = QGroupBox("Upcoming bouts")
        outer = QVBoxLayout(box)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["Date", "Weight class", "Red corner", "Blue corner", "Rounds", "Title", "Status"]
        )
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        for col in (2, 3):
            self.table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
        outer.addWidget(self.table, 1)

        row = QHBoxLayout()
        self.count_label = QLabel("")
        self.cancel_bout_button = QPushButton("Cancel selected bout")
        self.cancel_bout_button.setEnabled(False)
        row.addWidget(self.count_label)
        row.addStretch()
        row.addWidget(self.cancel_bout_button)
        outer.addLayout(row)
        return box

    # ------------------------------------------------------------------ #
    # Wiring
    # ------------------------------------------------------------------ #
    def _connect_signals(self) -> None:
        self.weight_class.currentIndexChanged.connect(self._on_weight_class_changed)
        self.red.currentIndexChanged.connect(self._on_corner_changed)
        self.blue.currentIndexChanged.connect(self._on_corner_changed)
        self.championship.toggled.connect(self._on_championship_toggled)
        self.clear_button.clicked.connect(self._reset_form)
        self.schedule_button.clicked.connect(self._schedule_bout)
        self.table.itemSelectionChanged.connect(self._on_bout_selected)
        self.cancel_bout_button.clicked.connect(self._cancel_bout)

    def refresh(self) -> None:
        """Reload everything that can change elsewhere (called when this tab is shown)."""
        is_open, message = self.api.get_scheduling_status()
        self.banner.setText(message)
        self.form_widget.setEnabled(is_open)
        self._load_weight_classes()
        self._load_dates(is_open)
        self._on_weight_class_changed(keep_corners=True)
        self._reload_bouts()

    # ------------------------------------------------------------------ #
    # Loading the pickers
    # ------------------------------------------------------------------ #
    def _load_weight_classes(self) -> None:
        keep = self.weight_class.currentData()
        self.weight_class.blockSignals(True)
        self.weight_class.clear()
        for wc in self.api.get_weight_classes():
            upper = wc["max_weight_lbs"]
            span = f"{wc['min_weight_lbs']}+ lbs" if upper is None else f"{wc['min_weight_lbs']}-{upper} lbs"
            self.weight_class.addItem(f"{wc['name']} ({span})", wc["weight_class_id"])
        self.weight_class.setCurrentIndex(self.weight_class.findData(keep) if keep is not None else -1)
        self.weight_class.blockSignals(False)

    def _load_dates(self, is_open: bool) -> None:
        keep = self.bout_date.currentData()
        self.bout_date.blockSignals(True)
        self.bout_date.clear()
        if is_open:
            for d in self.api.get_upcoming_bout_days(BOUT_DATE_CHOICES):
                self.bout_date.addItem(f"{d.strftime('%d %b %Y')}  -  {describe_game_date(d)}", d.isoformat())
        self.bout_date.setCurrentIndex(self.bout_date.findData(keep) if keep is not None else -1)
        self.bout_date.blockSignals(False)

    @staticmethod
    def _display_name(fighter: dict) -> str:
        #name = format_fighter_namefighter["first_name"], fighter["last_name"], fighter["nickname"], fighter["nickname_placement"])
        name = f"{fighter['first_name']} {fighter['last_name']}"
        return name
        

    def _fill_corner(self, combo: QComboBox, keep_id: int | None, exclude_id: int | None) -> None:
        """List the division's fighters, leaving out the one in the other corner."""
        combo.blockSignals(True)
        combo.clear()
        for f in self._eligible:
            if f["fighter_id"] == exclude_id:
                continue
            label = f"{self._display_name(f)}"  #{f['fighter_id']})"
            combo.addItem(label, f["fighter_id"])
        combo.setCurrentIndex(combo.findData(keep_id) if keep_id is not None else -1)
        combo.blockSignals(False)

    # ------------------------------------------------------------------ #
    # Reacting to choices
    # ------------------------------------------------------------------ #
    def _on_weight_class_changed(self, *_args, keep_corners: bool = False) -> None:
        class_id = self.weight_class.currentData()
        self._eligible = self.api.get_eligible_fighters(class_id) if class_id is not None else []
        red_id = self.red.currentData() if keep_corners else None
        blue_id = self.blue.currentData() if keep_corners else None
        self._fill_corner(self.red, red_id, blue_id)
        self._fill_corner(self.blue, blue_id, red_id)
        self._update_comparison()
        self._update_championship()

    def _on_corner_changed(self, *_args) -> None:
        red_id, blue_id = self.red.currentData(), self.blue.currentData()
        self._fill_corner(self.red, red_id, blue_id)
        self._fill_corner(self.blue, blue_id, red_id)
        self._update_comparison()
        self._update_championship()

    def _update_comparison(self) -> None:
        """Fill the stats under each corner for the chosen fighters (as of the in-game date)."""
        today = self.api.get_in_game_date()
        for combo, labels in ((self.red, self._red_stats), (self.blue, self._blue_stats)):
            fighter_id = combo.currentData()
            fighter = next((f for f in self._eligible if f["fighter_id"] == fighter_id), None)
            texts = self._comparison_texts(comparison_stats(fighter, today) if fighter else None)
            for key, label in labels.items():
                label.setText(texts[key])

    @staticmethod
    def _comparison_texts(stats: dict | None) -> dict[str, str]:
        if stats is None:
            return {
                "age": f"Age: {EMPTY}", "wins": f"Wins: {EMPTY}", "kos": f"Knockouts: {EMPTY}",
                "losses": f"Losses: {EMPTY}", "draws": f"Draws: {EMPTY}",
            }

        def plural(n: int, word: str) -> str:
            return f"{n} {word}{'' if n == 1 else 's'}"

        return {
            "age": f"Age: {plural(stats['age_years'], 'year')}, {plural(stats['age_months'], 'month')}",
            "wins": f"Wins: {stats['wins']}",
            "kos": f"Knockouts: {stats['ko_wins']} ({stats['ko_pct']}%)",
            "losses": f"Losses: {stats['losses']}",
            "draws": f"Draws: {stats['draws']}",
        }

    def _update_championship(self) -> None:
        class_id = self.weight_class.currentData()
        if class_id is None:
            allowed, reason = False, "Select a weight class first."
        else:
            status = self.api.get_championship_status(class_id, self.red.currentData(), self.blue.currentData())
            allowed, reason = status["allowed"], status["reason"]
        self.championship.setEnabled(allowed)
        if not allowed:
            self.championship.setChecked(False)   # also unlocks the rounds picker
        self.title_info.setText(reason)

    def _on_championship_toggled(self, checked: bool) -> None:
        if checked:
            self._rounds_before_title = self.rounds.currentIndex()
            self.rounds.setCurrentIndex(self.rounds.findData(CHAMPIONSHIP_ROUNDS))
            self.rounds.setEnabled(False)   # title bouts are always 12 rounds
        else:
            self.rounds.setEnabled(True)
            if self._rounds_before_title is not None:
                self.rounds.setCurrentIndex(self._rounds_before_title)
                self._rounds_before_title = None

    def _reset_form(self) -> None:
        self.championship.setChecked(False)
        self.weight_class.setCurrentIndex(-1)           # also clears both corners
        self.bout_date.setCurrentIndex(-1)
        self.rounds.setCurrentIndex(self.rounds.findData(DEFAULT_ROUNDS))
        self._on_weight_class_changed()

    # ------------------------------------------------------------------ #
    # Scheduling
    # ------------------------------------------------------------------ #
    def _schedule_bout(self) -> None:
        class_id = self.weight_class.currentData()
        red_id, blue_id = self.red.currentData(), self.blue.currentData()
        date_iso = self.bout_date.currentData()

        required = [
            (self.weight_class, "Weight class", class_id is None),
            (self.red, "Red corner", red_id is None),
            (self.blue, "Blue corner", blue_id is None),
            (self.bout_date, "Date", date_iso is None),
        ]
        missing = [(widget, label) for widget, label, is_missing in required if is_missing]
        if missing:
            QMessageBox.warning(
                self,
                "Cannot schedule bout",
                "Please choose:\n\n" + "\n".join(f"\u2022 {label}" for _, label in missing),
            )
            missing[0][0].setFocus()
            return

        names = {f["fighter_id"]: self._display_name(f) for f in self._eligible}
        bout = NewBout(
            weight_class_id=class_id,
            red_fighter_id=red_id,
            blue_fighter_id=blue_id,
            bout_date=date.fromisoformat(date_iso),
            scheduled_rounds=self.rounds.currentData(),
            is_championship=self.championship.isChecked(),
        )
        try:
            bout_id = self.api.schedule_bout(bout)
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot schedule bout", str(exc))
            return

        kind = "championship bout" if bout.is_championship else "bout"
        self._reset_corners()
        self._reload_bouts()
        self.message_label.setText(
            f"Scheduled {kind} #{bout_id}: {names[red_id]} (red) vs {names[blue_id]} (blue) "
            f"on {bout.bout_date.strftime('%d %B %Y')}, {bout.scheduled_rounds} rounds."
        )

    def _reset_corners(self) -> None:
        """After scheduling, keep the division/date for the next bout but clear the fighters."""
        self.championship.setChecked(False)
        self._on_weight_class_changed()

    # ------------------------------------------------------------------ #
    # Pending bouts table
    # ------------------------------------------------------------------ #
    def _reload_bouts(self) -> None:
        bouts = self.api.get_pending_bouts()
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        self.table.setRowCount(len(bouts))
        for r, b in enumerate(bouts):
            cells = [
                date.fromisoformat(b["bout_date"]).strftime("%d %b %Y"),
                b["weight_class"],
                f"{b['red_name']}", #(#{b['red_fighter_id']})",
                f"{b['blue_name']}", #(#{b['blue_fighter_id']})",
                str(b["scheduled_rounds"]),
                "Yes" if b["is_championship"] else "",
                b["status"].capitalize(),
            ]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if col in (0, 4, 5, 6):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, b["bout_id"])
                    item.setData(STATUS_ROLE, b["status"])
                self.table.setItem(r, col, item)
        self.table.blockSignals(False)
        self.count_label.setText(f"{len(bouts)} bout(s) not yet completed")
        self._on_bout_selected()

    def _selected_bout(self) -> tuple[int, str] | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        item = self.table.item(rows[0].row(), 0)
        return item.data(Qt.ItemDataRole.UserRole), item.data(STATUS_ROLE)

    def _on_bout_selected(self) -> None:
        selected = self._selected_bout()
        self.cancel_bout_button.setEnabled(selected is not None and selected[1] == "scheduled")

    def _cancel_bout(self) -> None:
        selected = self._selected_bout()
        if selected is None or selected[1] != "scheduled":
            return
        bout_id = selected[0]
        row = self.table.selectionModel().selectedRows()[0].row()
        summary = f"{self.table.item(row, 2).text()} vs {self.table.item(row, 3).text()} on {self.table.item(row, 0).text()}"
        if not confirm_warning(
            self, "Cancel bout?", f"Cancel bout #{bout_id}?", summary,
            confirm_label="Cancel bout", cancel_label="Keep bout",
        ):
            return
        try:
            self.api.cancel_bout(bout_id)
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot cancel bout", str(exc))
            return
        self._reload_bouts()
        self._update_championship()   # a cancelled title bout frees the division again
        self.message_label.setText(f"Cancelled bout #{bout_id}.")
