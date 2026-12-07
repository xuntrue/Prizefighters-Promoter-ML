from __future__ import annotations

from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QCompleter,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from api.PrizeFighterAPI import (
    GYM_STRENGTHS,
    NewGym,
    PrizefighterAPI,
    format_fighter_name,
    game_date_from_parts,
    game_date_parts,
    is_valid_game_date,
    snap_forward,
)
from ui.dialogs import confirm_warning
from ui.widgets import GameDatePicker, make_table

DATE_FORMAT = "%A %d %B %Y"


def _short(iso: str | None) -> str:
    return date.fromisoformat(iso).strftime("%d %b %Y") if iso else ""


class GymsTab(QWidget):
    def __init__(self, api: PrizefighterAPI, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.api = api
        self._gyms: dict[int, dict] = {}            # gym_id -> row from the API
        self._selected_gym: int | None = None
        self._available: list[dict] = []            # fighters not under contract today
        self._expiry_ready = False                  # the expiry picker gets a default once, then is left alone

        layout = QHBoxLayout(self)
        layout.addWidget(self._build_gym_panel(), 1)
        layout.addWidget(self._build_contract_panel(), 1)

        self._connect_signals()
        self.refresh()

    # ------------------------------------------------------------------ #
    # Left side: gyms
    # ------------------------------------------------------------------ #
    def _build_gym_panel(self) -> QWidget:
        box = QGroupBox("Gyms")
        outer = QVBoxLayout(box)

        self.gym_table = make_table(
            ["Gym", "Country", "Strength", "Training", "Conditioning", "Promoter", "Fighters"], stretch_column=0
        )
        outer.addWidget(self.gym_table, 1)

        form = QFormLayout()
        self.gym_name = QLineEdit()
        self.gym_country = QComboBox()
        self.gym_country.setPlaceholderText("Select a country")
        for c in self.api.get_countries():
            self.gym_country.addItem(f"{c['a2']} - {c['name']}", c["a2"])
        self.gym_country.setCurrentIndex(-1)
        self.gym_strength = QComboBox()
        self.gym_strength.addItems(GYM_STRENGTHS)
        self.training = QSpinBox()
        self.conditioning = QSpinBox()
        self.promoter = QSpinBox()
        for spin in (self.training, self.conditioning, self.promoter):
            spin.setRange(0, 10)
            spin.setValue(5)
        form.addRow("Gym name", self.gym_name)
        form.addRow("Country", self.gym_country)
        form.addRow("Strength", self.gym_strength)
        form.addRow("Training coach (0-10)", self.training)
        form.addRow("Conditioning coach (0-10)", self.conditioning)
        form.addRow("Fight promoter (0-10)", self.promoter)
        outer.addLayout(form)

        buttons = QHBoxLayout()
        self.add_gym_button = QPushButton("Add as new")
        self.save_gym_button = QPushButton("Save changes")
        self.delete_gym_button = QPushButton("Delete")
        self.clear_gym_button = QPushButton("Clear")
        for b in (self.add_gym_button, self.save_gym_button, self.delete_gym_button, self.clear_gym_button):
            buttons.addWidget(b)
        outer.addLayout(buttons)

        self.gym_message = QLabel("Select a gym to edit it or to see its contracts.")
        self.gym_message.setWordWrap(True)
        outer.addWidget(self.gym_message)
        return box

    # ------------------------------------------------------------------ #
    # Right side: contracts of the selected gym
    # ------------------------------------------------------------------ #
    def _build_contract_panel(self) -> QWidget:
        box = QGroupBox("Contracts")
        outer = QVBoxLayout(box)

        self.contract_title = QLabel("Select a gym to see its contracts.")
        self.contract_title.setStyleSheet("font-weight: bold;")
        self.contract_title.setWordWrap(True)
        outer.addWidget(self.contract_title)
        self.show_past = QCheckBox("Show past contracts (expired or ended early)")
        outer.addWidget(self.show_past)

        self.contract_table = make_table(
            ["Contract #", "Fighter", "Signed", "Expires", "Status", "Ended early"], stretch_column=1
        )
        outer.addWidget(self.contract_table, 1)

        sign_box = QGroupBox("Sign a fighter to this gym")
        sign = QVBoxLayout(sign_box)
        form = QFormLayout()
        self.fighter_combo = QComboBox()
        self.fighter_combo.setEditable(True)
        self.fighter_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.fighter_combo.lineEdit().setPlaceholderText("Type a name (fighters without a gym contract)")
        completer = self.fighter_combo.completer()
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.expiry = GameDatePicker()
        self.expiry_label = QLabel("")
        form.addRow("Fighter", self.fighter_combo)
        form.addRow("Expires", self.expiry)
        form.addRow("", self.expiry_label)
        sign.addLayout(form)
        row = QHBoxLayout()
        self.sign_button = QPushButton("Sign contract")
        self.sign_button.setDefault(True)
        row.addStretch()
        row.addWidget(self.sign_button)
        sign.addLayout(row)
        self.sign_box = sign_box
        outer.addWidget(sign_box)

        self.contract_message = QLabel("")
        self.contract_message.setWordWrap(True)
        outer.addWidget(self.contract_message)
        return box

    def _connect_signals(self) -> None:
        self.gym_table.itemSelectionChanged.connect(self._on_gym_selected)
        self.add_gym_button.clicked.connect(self._add_gym)
        self.save_gym_button.clicked.connect(self._save_gym)
        self.delete_gym_button.clicked.connect(self._delete_gym)
        self.clear_gym_button.clicked.connect(self._clear_gym_form)
        self.show_past.toggled.connect(lambda *_: self._reload_contracts())
        self.expiry.on_change(self._update_expiry_label)
        self.sign_button.clicked.connect(self._sign_contract)

    # ------------------------------------------------------------------ #
    # Loading
    # ------------------------------------------------------------------ #
    def refresh(self) -> None:
        """Reload gyms, contracts and the fighters available to sign (called when this tab is shown)."""
        self._reload_gyms()
        self._reload_available()
        self._reload_contracts()
        if not self._expiry_ready:
            self._reset_expiry()

    def _reload_gyms(self) -> None:
        keep = self._selected_gym
        gyms = self.api.get_gyms()
        self._gyms = {g["gym_id"]: g for g in gyms}
        self.gym_table.blockSignals(True)
        self.gym_table.setRowCount(0)
        self.gym_table.setRowCount(len(gyms))
        chosen_row = None
        for r, g in enumerate(gyms):
            cells = [g["gym_name"], g["country"], g["strength"], str(g["training_coach"]),
                     str(g["conditioning_coach"]), str(g["fight_promoter"]), str(g["active_contracts"])]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if col >= 3:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, g["gym_id"])
                self.gym_table.setItem(r, col, item)
            if g["gym_id"] == keep:
                chosen_row = r
        if chosen_row is not None:
            self.gym_table.selectRow(chosen_row)
        self.gym_table.blockSignals(False)
        if chosen_row is None:
            self._selected_gym = None
        self._update_selection_state()

    def _on_gym_selected(self) -> None:
        rows = self.gym_table.selectionModel().selectedRows()
        self._selected_gym = self.gym_table.item(rows[0].row(), 0).data(Qt.ItemDataRole.UserRole) if rows else None
        if self._selected_gym is not None:
            g = self._gyms[self._selected_gym]
            self.gym_name.setText(g["gym_name"])
            self.gym_country.setCurrentIndex(self.gym_country.findData(g["country"]))
            self.gym_strength.setCurrentIndex(self.gym_strength.findText(g["strength"]))
            self.training.setValue(g["training_coach"])
            self.conditioning.setValue(g["conditioning_coach"])
            self.promoter.setValue(g["fight_promoter"])
        self._update_selection_state()
        self._reload_contracts()

    def _update_selection_state(self) -> None:
        has_gym = self._selected_gym is not None
        self.save_gym_button.setEnabled(has_gym)
        self.delete_gym_button.setEnabled(has_gym)
        self.sign_box.setEnabled(has_gym)

    def _reload_available(self) -> None:
        self._available = self.api.get_contractable_fighters()
        self.fighter_combo.blockSignals(True)
        self.fighter_combo.clear()
        for f in self._available:
            name = format_fighter_name(f["first_name"], f["last_name"], f["nickname"], f["nickname_placement"])
            self.fighter_combo.addItem(f"{name}  (#{f['fighter_id']})  {f['weight_class']}", f["fighter_id"])
        self.fighter_combo.setCurrentIndex(-1)
        self.fighter_combo.blockSignals(False)

    def _reload_contracts(self) -> None:
        self.contract_table.setRowCount(0)
        if self._selected_gym is None:
            self.contract_title.setText("Select a gym to see its contracts.")
            return
        gym = self._gyms[self._selected_gym]
        contracts = self.api.get_contracts(gym_id=self._selected_gym, include_past=self.show_past.isChecked())
        self.contract_title.setText(f"{gym['gym_name']}: {gym['active_contracts']} fighter(s) under contract today")
        self.contract_table.setRowCount(len(contracts))
        for r, c in enumerate(contracts):
            cells = [str(c["contract_id"]), f"{c['fighter_name']}  (#{c['fighter_id']})", _short(c["signed_in_game_date"]),
                     _short(c["expires_in_game_date"]), c["status"].capitalize(), _short(c["terminated_in_game_date"])]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if col != 1:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.contract_table.setItem(r, col, item)

    # ------------------------------------------------------------------ #
    # Gym form
    # ------------------------------------------------------------------ #
    def _gym_from_form(self) -> NewGym | None:
        country = self.gym_country.currentData()
        if country is None:
            QMessageBox.warning(self, "Cannot save gym", "Select a country.")
            return None
        return NewGym(
            gym_name=self.gym_name.text(), country=country, strength=self.gym_strength.currentText(),
            training_coach=self.training.value(), conditioning_coach=self.conditioning.value(),
            fight_promoter=self.promoter.value(),
        )

    def _clear_gym_form(self) -> None:
        self.gym_table.clearSelection()
        self.gym_name.clear()
        self.gym_country.setCurrentIndex(-1)
        self.gym_strength.setCurrentIndex(0)
        for spin in (self.training, self.conditioning, self.promoter):
            spin.setValue(5)
        self.gym_name.setFocus()

    def _after_gym_change(self, message: str) -> None:
        self._reload_gyms()
        self._clear_gym_form()
        self.gym_message.setText(message)

    def _add_gym(self) -> None:
        gym = self._gym_from_form()
        if gym is None:
            return
        try:
            self.api.create_gym(gym)
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot add gym", str(exc))
            return
        self._after_gym_change(f"Added '{gym.gym_name.strip()}'.")

    def _save_gym(self) -> None:
        gym = self._gym_from_form()
        if self._selected_gym is None or gym is None:
            return
        try:
            self.api.update_gym(self._selected_gym, gym)
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot save gym", str(exc))
            return
        self._after_gym_change(f"Saved '{gym.gym_name.strip()}'.")

    def _delete_gym(self) -> None:
        if self._selected_gym is None:
            return
        gym = self._gyms[self._selected_gym]
        if not confirm_warning(
            self, "Delete gym?", f"Delete '{gym['gym_name']}'?",
            "This cannot be undone. A gym that has ever had a contract can't be deleted: "
            "its contracts are kept as history.",
            confirm_label="Delete gym", cancel_label="Keep gym",
        ):
            return
        try:
            self.api.delete_gym(self._selected_gym)
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot delete gym", str(exc))
            return
        self._after_gym_change(f"Deleted '{gym['gym_name']}'.")

    # ------------------------------------------------------------------ #
    # Signing a contract
    # ------------------------------------------------------------------ #
    def _reset_expiry(self) -> None:
        """Default the expiry to a year from the current in-game date (the same week and day)."""
        today = self.api.get_in_game_date()
        year, month, week, weekday = game_date_parts(today if is_valid_game_date(today) else snap_forward(today))
        self.expiry.set_date(game_date_from_parts(year + 1, month, week, weekday))
        self._expiry_ready = True

    def _update_expiry_label(self) -> None:
        self.expiry_label.setText(f"Contract runs until {self.expiry.date().strftime(DATE_FORMAT)}")

    def _sign_contract(self) -> None:
        if self._selected_gym is None:
            return
        index = self.fighter_combo.findText(self.fighter_combo.currentText().strip(), Qt.MatchFlag.MatchFixedString)
        if index < 0:
            QMessageBox.warning(self, "Cannot sign contract", "Pick a fighter from the list.")
            return
        fighter_id = self.fighter_combo.itemData(index)
        fighter_text = self.fighter_combo.itemText(index).split("  (#")[0]
        gym = self._gyms[self._selected_gym]
        expires = self.expiry.date()
        try:
            contract_id = self.api.sign_contract(fighter_id, self._selected_gym, expires)
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot sign contract", str(exc))
            return
        self._reload_gyms()
        self._reload_available()
        self._reload_contracts()
        self._reset_expiry()
        self.contract_message.setText(
            f"Signed {fighter_text} to {gym['gym_name']} (contract #{contract_id}, until {expires.strftime('%d %B %Y')})."
        )