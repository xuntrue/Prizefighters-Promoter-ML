from __future__ import annotations
from datetime import date

import calendar

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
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
    GAME_WEEKDAYS,
    MAX_CLASS_LIMIT_LBS,
    WEIGHT_FLOOR_LBS,
    PrizefighterAPI,
    describe_game_date,
    game_date_from_parts,
    game_date_parts,
    is_valid_game_date,
    snap_forward,
)
from ui.dialogs import TypeToConfirmDialog

DATE_FORMAT = "%A %d %B %Y"


class SettingsTab(QWidget):
    def __init__(self, api: PrizefighterAPI, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.api = api
        self._rows: dict[int, dict] = {}        # weight_class_id -> row from the API
        self._selected_id: int | None = None

        layout = QVBoxLayout(self)
        layout.addWidget(self._build_date_section())
        layout.addWidget(self._build_weight_class_section(), 1)
        # Future settings: add another QGroupBox section here.

        self.refresh()

    # ------------------------------------------------------------------ #
    # In-game date
    # ------------------------------------------------------------------ #
    def _build_date_section(self) -> QGroupBox:
        box = QGroupBox("In-game date")
        layout = QVBoxLayout(box)

        self.current_date_label = QLabel()
        self.current_date_label.setWordWrap(True)
        layout.addWidget(self.current_date_label)

        # The game only has Mondays, Fridays and Saturdays of weeks 1-4 of each month,
        # so the new date is chosen by those parts instead of a free calendar.
        picker = QHBoxLayout()
        self.date_year = QSpinBox()
        self.date_year.setRange(1900, 2100)
        self.date_month = QComboBox()
        self.date_month.addItems(list(calendar.month_name)[1:])
        self.date_week = QComboBox()
        self.date_week.addItems([f"Week {n}" for n in range(1, 5)])
        self.date_weekday = QComboBox()
        self.date_weekday.addItems(list(GAME_WEEKDAYS))
        self.update_date_button = QPushButton("Update game date")
        picker.addWidget(QLabel("New date:"))
        for w in (self.date_year, self.date_month, self.date_week, self.date_weekday):
            picker.addWidget(w)
        picker.addStretch()
        picker.addWidget(self.update_date_button)
        layout.addLayout(picker)

        self.date_preview_label = QLabel()
        layout.addWidget(self.date_preview_label)

        self.date_year.valueChanged.connect(self._update_date_preview)
        for combo in (self.date_month, self.date_week, self.date_weekday):
            combo.currentIndexChanged.connect(self._update_date_preview)
        self.update_date_button.clicked.connect(self.update_game_date)
        return box

    def _chosen_date(self) -> date:
        return game_date_from_parts(
            self.date_year.value(),
            self.date_month.currentIndex() + 1,
            self.date_week.currentIndex() + 1,
            GAME_WEEKDAYS[self.date_weekday.currentText()],
        )

    def _update_date_preview(self) -> None:
        chosen = self._chosen_date()
        self.date_preview_label.setText(f"Real date: {chosen.strftime(DATE_FORMAT)}")

    def _load_date(self) -> None:
        current = self.api.get_in_game_date()
        if is_valid_game_date(current):
            text = f"Current in-game date: {current.strftime(DATE_FORMAT)} \u2014 {describe_game_date(current)}"
            target = current
        else:
            target = snap_forward(current)
            text = (
                f"Current in-game date: {current.strftime(DATE_FORMAT)} \u2014 this is not a valid "
                f"in-game date (only Mondays, Fridays and Saturdays of weeks 1-4 exist). "
                f"Pick a valid one and update."
            )
        self.current_date_label.setText(text)

        year, month, week, weekday = game_date_parts(target)
        self.date_year.setValue(year)
        self.date_month.setCurrentIndex(month - 1)
        self.date_week.setCurrentIndex(week - 1)
        self.date_weekday.setCurrentIndex(list(GAME_WEEKDAYS.values()).index(weekday))
        self._update_date_preview()

    def update_game_date(self) -> None:
        new_date = self._chosen_date()
        old_date = self.api.get_in_game_date()

        if new_date == old_date:
            QMessageBox.information(self, "No change", "The in-game date is already set to that date.")
            return

        detail = (
            "Changing the in-game date can leave gaps or inconsistencies in your recorded data "
            "(fights, rankings and signings that no longer line up with the calendar). "
            "Everything you record from now on will use the new date."
        )
        if new_date < old_date:
            detail += (
                "\n\nThis moves the date BACKWARDS, so records already dated after it "
                "will appear to be in the future."
            )
        confirmed = self._confirm(
            "Change in-game date?",
            f"Change the in-game date from {old_date.strftime(DATE_FORMAT)} "
            f"to {new_date.strftime(DATE_FORMAT)}?",
            detail,
        )
        if confirmed:
            try:
                self.api.set_in_game_date(new_date)
            except ValueError as exc:
                QMessageBox.warning(self, "Cannot change in-game date", str(exc))
            on_date_changed = getattr(self, "on_date_changed", None)   # set by the main window (its date corner)
            if callable(on_date_changed):
                on_date_changed()
        self._load_date()  # on cancel this also resets the picker to the saved date

    # ------------------------------------------------------------------ #
    # Weight classes
    # ------------------------------------------------------------------ #
    def _build_weight_class_section(self) -> QGroupBox:
        box = QGroupBox("Weight classes")
        layout = QHBoxLayout(box)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Weight class", "Minimum (lbs)", "Maximum (lbs)"])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        layout.addWidget(self.table, 3)

        side = QVBoxLayout()
        form = QFormLayout()
        self.wc_name = QLineEdit()
        self.wc_max = QSpinBox()
        self.wc_max.setRange(WEIGHT_FLOOR_LBS, MAX_CLASS_LIMIT_LBS)
        self.wc_max.setSuffix(" lbs")
        self.wc_unbounded = QCheckBox("No upper limit")
        self.wc_unbounded.toggled.connect(self.wc_max.setDisabled)
        form.addRow("Name", self.wc_name)
        form.addRow("Maximum", self.wc_max)
        form.addRow("", self.wc_unbounded)
        side.addLayout(form)

        hint = QLabel(
            f"The minimum is worked out automatically: one pound above the next lighter "
            f"class ({WEIGHT_FLOOR_LBS} lbs for the lightest). Select a row to edit or delete it."
        )
        hint.setWordWrap(True)
        side.addWidget(hint)

        buttons = QHBoxLayout()
        self.add_button = QPushButton("Add as new")
        self.save_button = QPushButton("Save changes")
        self.delete_button = QPushButton("Delete")
        self.clear_button = QPushButton("Clear")
        self.add_button.clicked.connect(self._add_weight_class)
        self.save_button.clicked.connect(self._save_weight_class)
        self.delete_button.clicked.connect(self._delete_weight_class)
        self.clear_button.clicked.connect(self._clear_form)
        for b in (self.add_button, self.save_button, self.delete_button, self.clear_button):
            buttons.addWidget(b)
        side.addLayout(buttons)

        self.wc_status = QLabel("")
        self.wc_status.setWordWrap(True)
        side.addWidget(self.wc_status)
        side.addStretch()
        layout.addLayout(side, 2)
        return box

    def _reload_table(self) -> None:
        classes = self.api.get_weight_classes()
        self._rows = {wc["weight_class_id"]: wc for wc in classes}
        self.table.setRowCount(0)
        self.table.setRowCount(len(classes))
        for row, wc in enumerate(classes):
            limit = wc["max_weight_lbs"]
            cells = [wc["name"], str(wc["min_weight_lbs"]), "No limit" if limit is None else str(limit)]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if col > 0:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, wc["weight_class_id"])
                self.table.setItem(row, col, item)
        self._on_selection_changed()

    def _on_selection_changed(self) -> None:
        selected = self.table.selectionModel().selectedRows()
        if selected:
            self._selected_id = self.table.item(selected[0].row(), 0).data(Qt.ItemDataRole.UserRole)
            wc = self._rows[self._selected_id]
            self.wc_name.setText(wc["name"])
            unbounded = wc["max_weight_lbs"] is None
            self.wc_unbounded.setChecked(unbounded)
            if not unbounded:
                self.wc_max.setValue(wc["max_weight_lbs"])
        else:
            self._selected_id = None
        has_selection = self._selected_id is not None
        self.save_button.setEnabled(has_selection)
        self.delete_button.setEnabled(has_selection)

    def _form_values(self) -> tuple[str, int | None]:
        limit = None if self.wc_unbounded.isChecked() else self.wc_max.value()
        return self.wc_name.text(), limit

    def _clear_form(self) -> None:
        self.table.clearSelection()
        self.wc_name.clear()
        self.wc_unbounded.setChecked(False)
        self.wc_max.setValue(WEIGHT_FLOOR_LBS)
        self.wc_name.setFocus()

    def _after_change(self, message: str) -> None:
        self._reload_table()
        self._clear_form()
        self.wc_status.setText(message)

    def _add_weight_class(self) -> None:
        name, limit = self._form_values()
        try:
            self.api.add_weight_class(name, limit)
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot add weight class", str(exc))
            return
        self._after_change(f"Added '{name.strip()}'. Its championship starts vacant.")

    def _save_weight_class(self) -> None:
        if self._selected_id is None:
            return
        current = self._rows[self._selected_id]
        name, limit = self._form_values()

        if current["fighter_count"] and limit != current["max_weight_lbs"]:
            if not self._confirm(
                "Change weight limit?",
                f"{current['fighter_count']} fighter(s) are in '{current['name']}'.",
                "Changing the limit does not move them or change their recorded weight, "
                "so some may end up outside the class's new range.",
            ):
                return
        try:
            self.api.update_weight_class(self._selected_id, name, limit)
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot save weight class", str(exc))
            return
        self._after_change(f"Saved '{name.strip()}'.")

    def _delete_weight_class(self) -> None:
        if self._selected_id is None:
            return
        weight_class_id = self._selected_id
        name = self._rows[weight_class_id]["name"]
        champion = self.api.get_champion(weight_class_id)
        if champion and champion["fighter_id"] is not None:
            belt_note = (
                f"The {name} championship will be relinquished: {champion['fighter_name']} "
                f"will no longer hold the belt."
            )
        else:
            belt_note = f"Its (vacant) championship will be removed with it."
        dialog = TypeToConfirmDialog(
            self,
            "Delete weight class?",
            f"You are about to delete the weight class '{name}'. {belt_note} The minimum weight of "
            f"the next class up will be recalculated. This cannot be undone.",
            name,
            "Type the weight class name to confirm:",
            "Delete weight class",
            name,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self.api.delete_weight_class(self._selected_id)
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot delete weight class", str(exc))
            return
        self._after_change(f"Deleted '{name}'.")

    # ------------------------------------------------------------------ #
    # Shared
    # ------------------------------------------------------------------ #
    def _confirm(self, title: str, text: str, detail: str, confirm_label: str = "Confirm") -> bool:
        """ Warning pop-up with explicit Confirm/Cancel buttons (Cancel is the default) """
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(title)
        box.setText(text)
        box.setInformativeText(detail)
        confirm = box.addButton(confirm_label, QMessageBox.ButtonRole.AcceptRole)
        cancel = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        return box.clickedButton() == confirm

    def refresh(self) -> None:
        """ Reload from the database (called when this tab is shown) """
        self._load_date()
        self._reload_table()
