from __future__ import annotations
from datetime import date

import calendar
import random

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QIntValidator
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from api.PrizeFighterAPI import (
    MAX_REACH_IN,
    MAX_WEIGHT_LBS,
    MIN_REACH_IN,
    MIN_WEIGHT_LBS,
    NICKNAME_PLACEMENTS,
    STANCES,
    STYLES,
    FighterRecord,
    NewFighter,
    PrizefighterAPI,
    format_fighter_name,
)

# Set to False to hide the record fields and make this tab leave records untouched.
EDIT_RECORD = False

from ui.dialogs import TypeToConfirmDialog, confirm_warning

EMPTY = "\u2014"
RECORD_SPIN_MAX = 999


DATE_FORMAT = "%d %B %Y"


class EditFightersTab(QWidget):
    def __init__(self, api: PrizefighterAPI, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.api = api
        self._current_id: int | None = None   # fighter shown in the editor
        self._loaded: dict | None = None      # that fighter as stored in the database
        self._base_label = ""                 # editor heading without the belt line

        layout = QHBoxLayout(self)
        layout.addWidget(self._build_search_panel(), 1)
        layout.addWidget(self._build_editor_panel(), 1)

        self._connect_signals()
        self.table.horizontalHeader().setSortIndicator(0, Qt.SortOrder.AscendingOrder)
        self._run_search()
        self._set_editor_enabled(False)

    # ------------------------------------------------------------------ #
    # Left side: search
    # ------------------------------------------------------------------ #
    def _build_search_panel(self) -> QWidget:
        box = QGroupBox("Find a fighter")
        outer = QVBoxLayout(box)

        row = QHBoxLayout()
        self.search_id = QLineEdit()
        self.search_id.setValidator(QIntValidator(0, 2_000_000_000, self))
        self.search_id.setMaximumWidth(70)
        self.search_first = QLineEdit()
        self.search_last = QLineEdit()
        for caption, edit in (("ID", self.search_id), ("First name", self.search_first), ("Last name", self.search_last)):
            row.addWidget(QLabel(caption))
            row.addWidget(edit)
        outer.addLayout(row)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Fighter ID", "First name", "Last name"])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        outer.addWidget(self.table, 1)

        self.result_label = QLabel("")
        outer.addWidget(self.result_label)
        return box

    # ------------------------------------------------------------------ #
    # Right side: editor
    # ------------------------------------------------------------------ #
    def _build_editor_panel(self) -> QWidget:
        box = QGroupBox("Fighter details")
        outer = QVBoxLayout(box)

        self.editing_label = QLabel("Select a fighter from the list.")
        self.editing_label.setStyleSheet("font-weight: bold;")
        self.editing_label.setWordWrap(True)
        outer.addWidget(self.editing_label)

        self.editor = QWidget()  # everything below is disabled until a fighter is chosen
        editor_layout = QVBoxLayout(self.editor)
        editor_layout.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        editor_layout.addLayout(form)
        outer.addWidget(self.editor)

        self.first_name = QLineEdit()
        self.last_name = QLineEdit()
        self.nickname = QLineEdit()
        self.nickname.setPlaceholderText("Optional")
        self.placement = QComboBox()
        self.placement.addItems(NICKNAME_PLACEMENTS)
        self.hometown = QLineEdit()

        self.country = QComboBox()
        self.country_names: dict[str, str] = {}
        for c in self.api.get_countries():
            self.country_names[c["a2"]] = c["name"]
            flag = self.api.get_flag_path(c["a2"])
            icon = QIcon(str(flag)) if flag else QIcon()
            self.country.addItem(icon, f"{c['a2']} - {c['name']}", c["a2"])

        self.birth_month = QComboBox()
        self.birth_month.addItems(list(calendar.month_name)[1:])
        self.birth_day = QSpinBox()
        self.birth_day.setRange(0, 31)
        self.birth_day.setSpecialValueText(EMPTY)
        self.birth_year = QSpinBox()
        self.birth_year.setRange(1900, 2100)
        self.random_day_button = QPushButton("Random day")
        birthday_row = QWidget()
        birthday_layout = QHBoxLayout(birthday_row)
        birthday_layout.setContentsMargins(0, 0, 0, 0)
        for w in (self.birth_month, self.birth_day, self.birth_year, self.random_day_button):
            birthday_layout.addWidget(w)

        self.weight = QSpinBox()
        self.weight.setRange(MIN_WEIGHT_LBS, MAX_WEIGHT_LBS)
        self.weight.setSuffix(" lbs")
        self.reach = QSpinBox()
        self.reach.setRange(MIN_REACH_IN, MAX_REACH_IN)
        self.reach.setSuffix(" in")
        self.stance = QComboBox()
        self.stance.addItems(STANCES)
        self.style = QComboBox()
        self.style.addItems(STYLES)

        self.wins = QSpinBox()
        self.ko_wins = QSpinBox()
        self.losses = QSpinBox()
        self.draws = QSpinBox()
        for spin in (self.wins, self.ko_wins, self.losses, self.draws):
            spin.setRange(0, RECORD_SPIN_MAX)

        form.addRow("First name", self.first_name)
        form.addRow("Last name", self.last_name)
        form.addRow("Nickname", self.nickname)
        form.addRow("Nickname placement", self.placement)
        form.addRow("Hometown", self.hometown)
        form.addRow("Country", self.country)
        form.addRow("Birthday", birthday_row)
        form.addRow("Weight", self.weight)
        form.addRow("Reach", self.reach)
        form.addRow("Stance", self.stance)
        form.addRow("Style", self.style)

        if EDIT_RECORD:
            spacer = QWidget()
            spacer.setFixedHeight(12)
            form.addRow(spacer)
            heading = QLabel("Professional record")
            heading.setStyleSheet("font-weight: bold;")
            form.addRow(heading)
            grid = QGridLayout()
            grid.addWidget(QLabel("Wins"), 0, 0)
            grid.addWidget(self.wins, 0, 1)
            grid.addWidget(QLabel("KO wins"), 0, 2)
            grid.addWidget(self.ko_wins, 0, 3)
            grid.addWidget(QLabel("Losses"), 1, 0)
            grid.addWidget(self.losses, 1, 1)
            grid.addWidget(QLabel("Draws"), 1, 2)
            grid.addWidget(self.draws, 1, 3)
            grid.setColumnStretch(1, 1)
            grid.setColumnStretch(3, 1)
            form.addRow(grid)

        buttons = QHBoxLayout()
        self.revert_button = QPushButton("Revert changes")
        self.update_button = QPushButton("Update fighter")
        self.update_button.setDefault(True)
        self.retire_button = QPushButton("Retire fighter")
        self.vacate_button = QPushButton("Vacate belt")
        self.vacate_button.setEnabled(False)   # only when the fighter holds a belt
        self.terminate_button = QPushButton("Terminate gym contract")
        self.terminate_button.setEnabled(False)   # only when the fighter is under contract with a gym
        buttons.addWidget(self.retire_button)
        buttons.addWidget(self.vacate_button)
        buttons.addWidget(self.terminate_button)
        buttons.addStretch()
        buttons.addWidget(self.revert_button)
        buttons.addWidget(self.update_button)
        editor_layout.addLayout(buttons)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        outer.addWidget(self.status_label)  # outside the editor so it is never greyed out
        outer.addStretch()
        return box

    # ------------------------------------------------------------------ #
    # Wiring
    # ------------------------------------------------------------------ #
    def _connect_signals(self) -> None:
        for edit in (self.search_id, self.search_first, self.search_last):
            edit.textChanged.connect(self._run_search)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)

        self.nickname.textChanged.connect(self._sync_placement_enabled)
        self.birth_month.currentIndexChanged.connect(self._sync_day_range)
        self.birth_year.valueChanged.connect(self._sync_day_range)
        self.wins.valueChanged.connect(self._sync_ko_range)
        self.random_day_button.clicked.connect(self._random_day)
        self.revert_button.clicked.connect(self._revert)
        self.update_button.clicked.connect(self._update_fighter)
        self.retire_button.clicked.connect(self._retire_fighter)
        self.vacate_button.clicked.connect(self._vacate_belt)
        self.terminate_button.clicked.connect(self._terminate_contract)

    def refresh(self) -> None:
        """Re-run the search (called when this tab is shown, e.g. after signing someone)."""
        if self._current_id is not None:
            current = self.api.get_fighter(self._current_id)
            if current is None or not current["is_active"]:
                self._clear_editor()  # retired or removed while we were away
        self._run_search()

    # ------------------------------------------------------------------ #
    # Search
    # ------------------------------------------------------------------ #
    def _run_search(self) -> None:
        rows = self.api.search_fighters(
            self.search_id.text(), self.search_first.text(), self.search_last.text(),
            status="active",  # retired fighters are not editable, so they are not listed
        )
        header = self.table.horizontalHeader()
        section, order = header.sortIndicatorSection(), header.sortIndicatorOrder()

        self.table.blockSignals(True)  # rebuilding the table must not reload the editor
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        for r, f in enumerate(rows):
            id_item = QTableWidgetItem()
            id_item.setData(Qt.ItemDataRole.DisplayRole, f["fighter_id"])  # int => numeric sort
            id_item.setData(Qt.ItemDataRole.UserRole, f["fighter_id"])
            id_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(r, 0, id_item)
            self.table.setItem(r, 1, QTableWidgetItem(f["first_name"]))
            self.table.setItem(r, 2, QTableWidgetItem(f["last_name"]))
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(section, order)

        self.table.clearSelection()
        if self._current_id is not None:
            for r in range(self.table.rowCount()):
                if self.table.item(r, 0).data(Qt.ItemDataRole.UserRole) == self._current_id:
                    self.table.selectRow(r)
                    break
        self.table.blockSignals(False)
        self.result_label.setText(f"{len(rows)} fighter(s) shown")

    def _on_selection_changed(self) -> None:
        selected = self.table.selectionModel().selectedRows()
        if selected:
            self._load_fighter(self.table.item(selected[0].row(), 0).data(Qt.ItemDataRole.UserRole))

    # ------------------------------------------------------------------ #
    # Loading a fighter into the editor
    # ------------------------------------------------------------------ #
    def _set_editor_enabled(self, enabled: bool) -> None:
        self.editor.setEnabled(enabled)

    def _clear_editor(self) -> None:
        """Back to the 'nothing selected' state, without leaving stale data on screen."""
        self._current_id = None
        self._loaded = None
        self.editing_label.setText("Select a fighter from the list.")
        self.vacate_button.setEnabled(False)
        self.terminate_button.setEnabled(False)
        for line_edit in (self.first_name, self.last_name, self.nickname, self.hometown):
            line_edit.clear()
        self.country.setCurrentIndex(-1)
        self.birth_day.setValue(0)
        for spin in (self.wins, self.ko_wins, self.losses, self.draws):
            spin.setValue(0)
        self._set_editor_enabled(False)

    def _load_fighter(self, fighter_id: int) -> None:
        fighter = self.api.get_fighter(fighter_id)
        if fighter is None or not fighter["is_active"]:
            reason = "no longer exists" if fighter is None else "is retired and can't be edited"
            QMessageBox.warning(self, "Fighter unavailable", f"Fighter #{fighter_id} {reason}.")
            self._clear_editor()
            self._run_search()
            return

        self._current_id = fighter_id
        self._loaded = fighter
        name = format_fighter_name(
            fighter["first_name"], fighter["last_name"], fighter["nickname"], fighter["nickname_placement"]
        )
        self._base_label = f"Editing fighter #{fighter_id}: {name}"
        self._refresh_status_ui()

        self.first_name.setText(fighter["first_name"])
        self.last_name.setText(fighter["last_name"])
        self.nickname.setText(fighter["nickname"] or "")
        if fighter["nickname_placement"]:
            self.placement.setCurrentIndex(self.placement.findText(fighter["nickname_placement"]))
        self._sync_placement_enabled()
        self.hometown.setText(fighter["hometown"])
        self.country.setCurrentIndex(self.country.findData(fighter["country"]))

        born = date.fromisoformat(fighter["birthdate"])
        self.birth_year.setValue(born.year)
        self.birth_month.setCurrentIndex(born.month - 1)
        self._sync_day_range()
        self.birth_day.setValue(born.day)

        self.weight.setValue(fighter["weight_lbs"])
        self.reach.setValue(fighter["reach_in"])
        self.stance.setCurrentIndex(self.stance.findText(fighter["stance"]))
        self.style.setCurrentIndex(self.style.findText(fighter["style"]))

        if EDIT_RECORD:
            self.wins.setValue(fighter["wins"] or 0)
            self._sync_ko_range()
            self.ko_wins.setValue(fighter["ko_wins"] or 0)
            self.losses.setValue(fighter["losses"] or 0)
            self.draws.setValue(fighter["draws"] or 0)

        self.status_label.setText("")
        self._set_editor_enabled(True)

    def _revert(self) -> None:
        if self._current_id is not None:
            self._load_fighter(self._current_id)

    # ------------------------------------------------------------------ #
    # Small form helpers
    # ------------------------------------------------------------------ #
    def _sync_placement_enabled(self) -> None:
        self.placement.setEnabled(bool(self.nickname.text().strip()))

    def _sync_ko_range(self) -> None:
        self.ko_wins.setMaximum(self.wins.value())

    def _days_in_chosen_month(self) -> int:
        return calendar.monthrange(self.birth_year.value(), self.birth_month.currentIndex() + 1)[1]

    def _sync_day_range(self) -> None:
        self.birth_day.setMaximum(self._days_in_chosen_month())

    def _random_day(self) -> None:
        self.birth_day.setValue(random.randint(1, self._days_in_chosen_month()))

    def _birthdate(self) -> date | None:
        if self.birth_day.value() == 0:
            return None
        return date(self.birth_year.value(), self.birth_month.currentIndex() + 1, self.birth_day.value())

    # ------------------------------------------------------------------ #
    # Updating
    # ------------------------------------------------------------------ #
    def _form_fighter(self) -> NewFighter | None:
        """Read the form into a NewFighter, or show a pop-up and return None."""
        birthdate = self._birthdate()
        code = self.country.currentData()
        required = [
            (self.first_name, "First name", not self.first_name.text().strip()),
            (self.last_name, "Last name", not self.last_name.text().strip()),
            (self.hometown, "Hometown", not self.hometown.text().strip()),
            (self.country, "Country", code is None),
            (self.birth_day, "Birthday (pick a day or press 'Random day')", birthdate is None),
        ]
        missing = [(widget, label) for widget, label, is_missing in required if is_missing]
        if missing:
            QMessageBox.warning(
                self,
                "Cannot update fighter",
                "Please fill in:\n\n" + "\n".join(f"\u2022 {label}" for _, label in missing),
            )
            missing[0][0].setFocus()
            return None

        nickname = self.nickname.text().strip() or None
        return NewFighter(
            first_name=self.first_name.text(),
            last_name=self.last_name.text(),
            hometown=self.hometown.text(),
            country=code,
            birthdate=birthdate,
            weight_lbs=self.weight.value(),
            reach_in=self.reach.value(),
            stance=self.stance.currentText(),
            style=self.style.currentText(),
            nickname=nickname,
            nickname_placement=self.placement.currentText() if nickname else None,
            record=FighterRecord(
                wins=self.wins.value(),
                ko_wins=self.ko_wins.value(),
                losses=self.losses.value(),
                draws=self.draws.value(),
            ),
        )

    def _describe_changes(self, new: NewFighter) -> list[str]:
        """Human-readable 'Field: old -> new' lines for everything that differs."""
        old = self._loaded
        pairs = [
            ("First name", old["first_name"], new.first_name.strip()),
            ("Last name", old["last_name"], new.last_name.strip()),
            ("Nickname", old["nickname"] or "", new.nickname or ""),
            ("Nickname placement", old["nickname_placement"] or "", new.nickname_placement or ""),
            ("Hometown", old["hometown"], new.hometown.strip()),
            ("Country", old["country"], new.country),
            ("Birthday", old["birthdate"], new.birthdate.isoformat()),
            ("Weight (lbs)", old["weight_lbs"], new.weight_lbs),
            ("Reach (in)", old["reach_in"], new.reach_in),
            ("Stance", old["stance"], new.stance),
            ("Style", old["style"], new.style),
        ]
        if EDIT_RECORD:
            pairs += [
                ("Wins", old["wins"] or 0, new.record.wins),
                ("KO wins", old["ko_wins"] or 0, new.record.ko_wins),
                ("Losses", old["losses"] or 0, new.record.losses),
                ("Draws", old["draws"] or 0, new.record.draws),
            ]

        def show(value: object) -> str:
            return "(none)" if value in ("", None) else str(value)

        lines = [f"{label}: {show(a)} \u2192 {show(b)}" for label, a, b in pairs if a != b]

        if new.weight_lbs != old["weight_lbs"]:
            new_class = self.api.get_weight_class_for(new.weight_lbs)
            if new_class and new_class["name"] != old["weight_class"]:
                lines.append(f"Weight class: {old['weight_class']} \u2192 {new_class['name']}")
        return lines

    def _update_fighter(self) -> None:
        if self._current_id is None or self._loaded is None:
            return
        new = self._form_fighter()
        if new is None:
            return

        changes = self._describe_changes(new)
        if not changes:
            QMessageBox.information(self, "No changes", "Nothing has been changed.")
            return
        if not self._confirm(
            "Update fighter?",
            f"Save these changes to fighter #{self._current_id}?",
            "\n".join(changes),
        ):
            return

        try:
            self.api.update_fighter(self._current_id, new, update_record=EDIT_RECORD)
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot update fighter", str(exc))
            return

        fighter_id = self._current_id
        self._run_search()               # names may have changed
        self._load_fighter(fighter_id)   # show what is actually stored
        self.status_label.setText(f"Updated fighter #{fighter_id}.")

    def _refresh_status_ui(self) -> None:
        """Show the loaded fighter's belts and gym contract, and enable the buttons that act on them."""
        belts = self.api.get_belts_held(self._current_id) if self._current_id is not None else []
        contract = self.api.get_active_contract(self._current_id) if self._current_id is not None else None
        label = self._base_label
        if belts:
            label += "\nChampion: " + ", ".join(b["weight_class"] for b in belts)
        if contract:
            until = date.fromisoformat(contract["expires_in_game_date"]).strftime("%d %b %Y")
            label += f"\nGym: {contract['gym_name']} (contract until {until})"
        self.editing_label.setText(label)
        can_vacate, why = self.api.get_vacate_status()   # never on a Saturday (fight night)
        self.vacate_button.setEnabled(bool(belts) and can_vacate)
        self.vacate_button.setToolTip("" if can_vacate or not belts else why)
        self.terminate_button.setEnabled(contract is not None)

    def _terminate_contract(self) -> None:
        if self._current_id is None or self._loaded is None:
            return
        fighter_id = self._current_id
        contract = self.api.get_active_contract(fighter_id)   # fresh, in case it changed since loading
        if contract is None:
            QMessageBox.information(self, "No contract", "This fighter has no active gym contract.")
            self._refresh_status_ui()
            return
        full_name = f"{self._loaded['first_name']} {self._loaded['last_name']}"
        expires = date.fromisoformat(contract["expires_in_game_date"]).strftime("%d %B %Y")
        if not confirm_warning(
            self,
            "Terminate gym contract?",
            f"End {full_name}'s contract with {contract['gym_name']} early?",
            f"The contract (#{contract['contract_id']}) would run until {expires}. It ends as of the "
            f"current in-game date and is kept as history.",
            confirm_label="Terminate contract",
            cancel_label="Keep contract",
        ):
            return
        try:
            self.api.terminate_contract(contract["contract_id"])
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot terminate contract", str(exc))
            self._refresh_status_ui()
            return
        self._refresh_status_ui()
        self.status_label.setText(f"{full_name} left {contract['gym_name']}; the contract was terminated.")

    def _vacate_belt(self) -> None:
        if self._current_id is None or self._loaded is None:
            return
        fighter_id = self._current_id
        belts = self.api.get_belts_held(fighter_id)   # fresh, in case it changed since loading
        if not belts:
            QMessageBox.information(self, "No belt", "This fighter doesn't hold a championship belt.")
            self._refresh_status_ui()
            return

        if len(belts) == 1:
            belt = belts[0]
        else:
            names = [b["weight_class"] for b in belts]
            choice, ok = QInputDialog.getItem(self, "Vacate belt", "Which championship?", names, 0, False)
            if not ok:
                return
            belt = belts[names.index(choice)]

        full_name = f"{self._loaded['first_name']} {self._loaded['last_name']}"
        if not confirm_warning(
            self,
            "Vacate championship?",
            f"Vacate the {belt['weight_class']} championship?",
            f"{full_name} will no longer be the {belt['weight_class']} champion and the belt will "
            f"be vacant as of {self.api.get_in_game_date().strftime(DATE_FORMAT)} (recorded in the belt history). "
            f"It can only be won again in a championship bout.",
            confirm_label="Vacate belt",
        ):
            return

        try:
            self.api.vacate_belt(belt["weight_class_id"], fighter_id)
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot vacate belt", str(exc))
            self._refresh_status_ui()
            return
        self._refresh_status_ui()
        self.status_label.setText(f"{full_name} vacated the {belt['weight_class']} championship.")

    def _retire_fighter(self) -> None:
        if self._current_id is None or self._loaded is None:
            return
        fighter_id = self._current_id
        full_name = f"{self._loaded['first_name']} {self._loaded['last_name']}"  # as saved, no nickname
        in_game_date = self.api.get_in_game_date().strftime(DATE_FORMAT)

        belts = self.api.get_belts_held(fighter_id)
        can_vacate, why = self.api.get_vacate_status()
        if belts and not can_vacate:                 # say so before the typed confirmation, not after
            names = ", ".join(b["weight_class"] for b in belts)
            QMessageBox.warning(self, "Cannot retire fighter",
                                f"{full_name} holds the {names} championship, and retiring vacates it. {why}")
            return
        belt_note = ""
        if belts:
            names = ", ".join(b["weight_class"] for b in belts)
            belt_note = (f" They currently hold the {names} championship, which will become vacant "
                         f"(recorded in the belt history).")
        contract = self.api.get_active_contract(fighter_id)
        if contract:
            belt_note += f" Their contract with {contract['gym_name']} will end."

        dialog = TypeToConfirmDialog(
            self,
            "Retire fighter?",
            f"You are about to retire fighter #{fighter_id}. They will be marked as retired as of "
            f"{in_game_date} (the current in-game date) and will no longer count as part of your "
            f"promotion.{belt_note} Any unsaved edits in the form are discarded.",
            full_name,
            "Type the fighter's full name to confirm:",
            "Retire fighter",
            "First name Last name",
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        try:
            self.api.retire_fighter(fighter_id)
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot retire fighter", str(exc))
            return

        self._clear_editor()  # a retired fighter can no longer be edited here
        self._run_search()
        self.status_label.setText(f"Retired {full_name} as of {in_game_date}.")

    def _confirm(self, title: str, text: str, detail: str) -> bool:
        """Warning pop-up with explicit Confirm/Cancel buttons (Cancel is the default)."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(title)
        box.setText(text)
        box.setInformativeText(detail)
        confirm = box.addButton("Confirm", QMessageBox.ButtonRole.AcceptRole)
        cancel = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        return box.clickedButton() == confirm
