"""Settings tab: the in-game date and the weight class definitions."""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDateEdit,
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

from api.PrizeFighterAPI import MAX_CLASS_LIMIT_LBS, WEIGHT_FLOOR_LBS, PrizefighterAPI

DATE_FORMAT = "%d %B %Y"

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
        layout = QHBoxLayout(box)

        self.current_date_label = QLabel()
        self.date_edit = QDateEdit()
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("d MMMM yyyy")
        self.update_date_button = QPushButton("Update game date")
        self.update_date_button.clicked.connect(self.update_game_date)

        layout.addWidget(self.current_date_label)
        layout.addStretch()
        layout.addWidget(QLabel("New date:"))
        layout.addWidget(self.date_edit)
        layout.addWidget(self.update_date_button)
        return box

    def _load_date(self) -> None:
        d = self.api.get_in_game_date()
        self.current_date_label.setText(f"Current in-game date: {d.strftime(DATE_FORMAT)}")
        self.date_edit.setDate(QDate(d.year, d.month, d.day))

    def update_game_date(self) -> None:
        qd = self.date_edit.date()
        new_date = date(qd.year(), qd.month(), qd.day())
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
            self.api.set_in_game_date(new_date)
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
        self._after_change(f"Added '{name.strip()}'.")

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
        name = self._rows[self._selected_id]["name"]
        if not self._confirm(
            "Delete weight class?",
            f"Delete '{name}'?",
            "This cannot be undone. The minimum weight of the next class up will be recalculated.",
            confirm_label="Delete",
        ):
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
        """Warning pop-up with explicit Confirm/Cancel buttons (Cancel is the default)."""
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
        """Reload from the database (called when this tab is shown)."""
        self._load_date()
        self._reload_table()
