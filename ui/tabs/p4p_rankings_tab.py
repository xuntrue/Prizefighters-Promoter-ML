from __future__ import annotations

from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QCompleter,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from api.PrizeFighterAPI import MAX_P4P, PrizefighterAPI, format_fighter_name
from ui.dialogs import confirm_warning
from ui.widgets import FlagIcons, make_table, rank_change_item, record_text

class P4PRankingsTab(QWidget):
    def __init__(self, api: PrizefighterAPI, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.api = api
        self._order: list[int] = []         # the working top 15, best first (fighter ids)
        self._recorded = False              # already recorded for the current game month?
        self._month_label = ""
        self._initialised_month: str | None = None   # month the working list was last started for
        self._active: list[dict] = []       # every active fighter (for the 'add' picker)
        self._previous_ranks: dict[int, int] = {}   # fighter id -> rank in the previous P4P ranking (for Chg)
        self._flag = FlagIcons(api)

        layout = QHBoxLayout(self)
        layout.addWidget(self._build_record_panel(), 1)
        layout.addWidget(self._build_history_panel(), 1)

        self._connect_signals()
        self.refresh()

    # ------------------------------------------------------------------ #
    # Left side: record this month's P4P ranking
    # ------------------------------------------------------------------ #
    def _build_record_panel(self) -> QWidget:
        box = QGroupBox(f"Record pound-for-pound rankings (top {MAX_P4P})")
        outer = QVBoxLayout(box)

        self.banner = QLabel()
        self.banner.setWordWrap(True)
        self.banner.setStyleSheet("font-weight: bold;")
        outer.addWidget(self.banner)

        self.info_label = QLabel("")
        self.info_label.setWordWrap(True)
        outer.addWidget(self.info_label)

        self.work_widget = QWidget()   # disabled when recording is closed or this month is done
        work = QVBoxLayout(self.work_widget)
        work.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.work_widget, 1)

        self.working = make_table(["Rank", "Chg", "Fighter", "Division", "Record", "Belts held"], stretch_column=2)
        work.addWidget(self.working, 1)

        move_row = QHBoxLayout()
        self.up_button = QPushButton("Move up")
        self.down_button = QPushButton("Move down")
        self.remove_button = QPushButton("Remove")
        self.reset_button = QPushButton("Reset to previous")
        self.count_label = QLabel("")
        for w in (self.up_button, self.down_button, self.remove_button, self.reset_button):
            move_row.addWidget(w)
        move_row.addStretch()
        move_row.addWidget(self.count_label)
        work.addLayout(move_row)

        add_row = QHBoxLayout()
        self.add_combo = QComboBox()
        self.add_combo.setEditable(True)
        self.add_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.add_combo.lineEdit().setPlaceholderText("Type a name to find a fighter (any division)")
        completer = self.add_combo.completer()
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.add_button = QPushButton("Add to bottom")
        add_row.addWidget(self.add_combo, 1)
        add_row.addWidget(self.add_button)
        work.addLayout(add_row)

        save_row = QHBoxLayout()
        self.save_button = QPushButton("Record P4P rankings")
        self.save_button.setDefault(True)
        save_row.addStretch()
        save_row.addWidget(self.save_button)
        work.addLayout(save_row)

        self.message_label = QLabel("")
        self.message_label.setWordWrap(True)
        outer.addWidget(self.message_label)   # outside the disabled part so it is never greyed out
        return box

    # ------------------------------------------------------------------ #
    # Right side: history
    # ------------------------------------------------------------------ #
    def _build_history_panel(self) -> QWidget:
        box = QGroupBox("Pound-for-pound history")
        outer = QVBoxLayout(box)

        self.history_table = make_table(["Month", "Recorded on"], stretch_column=1)
        outer.addWidget(self.history_table, 1)

        self.detail_label = QLabel("Select a ranking above to see it.")
        self.detail_label.setWordWrap(True)
        self.detail_label.setStyleSheet("font-weight: bold;")
        outer.addWidget(self.detail_label)

        self.detail_table = make_table(
            ["Rank", "Chg", "Fighter", "Division then", "Record then", "Belts then"], stretch_column=2
        )
        outer.addWidget(self.detail_table, 2)

        row = QHBoxLayout()
        row.addStretch()
        self.delete_button = QPushButton("Delete selected ranking")
        self.delete_button.setEnabled(False)
        row.addWidget(self.delete_button)
        outer.addLayout(row)
        return box

    # ------------------------------------------------------------------ #
    # Wiring
    # ------------------------------------------------------------------ #
    def _connect_signals(self) -> None:
        self.up_button.clicked.connect(lambda: self._move(-1))
        self.down_button.clicked.connect(lambda: self._move(1))
        self.remove_button.clicked.connect(self._remove)
        self.reset_button.clicked.connect(self._load_previous)
        self.add_button.clicked.connect(self._add_fighter)
        self.save_button.clicked.connect(self._save)
        self.history_table.itemSelectionChanged.connect(self._on_history_selected)
        self.delete_button.clicked.connect(self._delete_ranking)

    def refresh(self) -> None:
        """Reload everything that can change elsewhere (called when this tab is shown)."""
        overview = self.api.get_p4p_overview()
        self.banner.setText(overview["message"])
        self._recorded = overview["recorded"]
        self._month_label = overview["month_label"]
        self._active = self.api.list_fighters(active_only=True)

        active_ids = {f["fighter_id"] for f in self._active}
        self._order = [fid for fid in self._order if fid in active_ids]   # drop anyone who retired

        editable = overview["open"] and not self._recorded
        self.work_widget.setEnabled(editable)
        if self._recorded:
            self.info_label.setText(
                f"The pound-for-pound ranking for {self._month_label} is already recorded: see the history on the right."
            )
        elif not overview["open"]:
            self.info_label.setText("")
        # Start each game month from the previous ranking (once per month, so edits aren't wiped).
        if editable and self._initialised_month != self._month_label:
            self._initialised_month = self._month_label
            self._load_previous()
        else:
            self._render()
        self._reload_history()

    # ------------------------------------------------------------------ #
    # Working list
    # ------------------------------------------------------------------ #
    def _load_previous(self) -> None:
        """Start from the previous P4P ranking (retired fighters are left out)."""
        self._order = []
        previous = self.api.get_previous_p4p()
        # Chg compares with it (everyone is NEW without one)
        self._previous_ranks = {e["fighter_id"]: e["rank"] for e in previous["entries"]} if previous else {}
        if previous is None:
            self.info_label.setText("No earlier P4P ranking: add fighters from the list below.")
        else:
            self._order = [e["fighter_id"] for e in previous["entries"] if e["is_active"]]
            note = f"Copied from {previous['month_label']}. Reorder, remove or add fighters, then record."
            retired = [e["fighter_name"] for e in previous["entries"] if not e["is_active"]]
            if retired:
                note += f" Left out (retired): {', '.join(retired)}."
            self.info_label.setText(note)
        self._render()

    def _selected_row(self) -> int | None:
        rows = self.working.selectionModel().selectedRows()
        return rows[0].row() if rows else None

    def _render(self, select_row: int | None = None) -> None:
        self.working.setRowCount(0)
        self.working.setRowCount(len(self._order))
        for r, fighter_id in enumerate(self._order):
            f = self.api.get_fighter(fighter_id)
            name = format_fighter_name(f["first_name"], f["last_name"], f["nickname"], f["nickname_placement"])
            self._fill_row(self.working, r, r + 1, self._previous_ranks.get(fighter_id), f"{name}  (#{fighter_id})",
                           f["country"], [
                               f["weight_class"],   # the division they are in right now: this is what gets saved
                               record_text(f["wins"], f["ko_wins"], f["losses"], f["draws"]),
                               ", ".join(b["weight_class"] for b in self.api.get_belts_held(fighter_id)),
                           ])
        if select_row is not None and 0 <= select_row < len(self._order):
            self.working.selectRow(select_row)
        self.count_label.setText(f"{len(self._order)} of {MAX_P4P}")
        self._fill_add_combo()

    def _fill_row(self, table, row: int, rank: int, previous_rank: int | None, name: str, country: str | None,
                  rest: list[str]) -> None:
        """Rank | Chg (against the previous P4P ranking) | flag + fighter | the remaining columns."""
        rank_item = QTableWidgetItem(str(rank))
        rank_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        table.setItem(row, 0, rank_item)
        table.setItem(row, 1, rank_change_item(previous_rank, rank))
        name_item = QTableWidgetItem(name)
        name_item.setIcon(self._flag(country))
        table.setItem(row, 2, name_item)
        for col, text in enumerate(rest, start=3):
            table.setItem(row, col, QTableWidgetItem(text))

    def _fill_add_combo(self) -> None:
        """Offer every active fighter who isn't ranked yet: P4P ignores weight."""
        ranked = set(self._order)
        self.add_combo.blockSignals(True)
        self.add_combo.clear()
        for f in sorted(self._active, key=lambda f: (f["last_name"].casefold(), f["first_name"].casefold())):
            if f["fighter_id"] in ranked:
                continue
            # name = format_fighter_name(f["first_name"], f["last_name"], f["nickname"], f["nickname_placement"])
            name = f"{f['first_name']} {f['last_name']}"
            label = f"{name} {f['weight_class']}  {record_text(f['wins'], f['ko_wins'], f['losses'], f['draws'])}"
            self.add_combo.addItem(label, f["fighter_id"])
        self.add_combo.setCurrentIndex(-1)
        self.add_combo.blockSignals(False)

    def _move(self, delta: int) -> None:
        row = self._selected_row()
        if row is None:
            return
        target = row + delta
        if not 0 <= target < len(self._order):
            return
        self._order[row], self._order[target] = self._order[target], self._order[row]
        self._render(select_row=target)

    def _remove(self) -> None:
        row = self._selected_row()
        if row is None:
            return
        del self._order[row]
        self._render(select_row=min(row, len(self._order) - 1))

    def _add_fighter(self) -> None:
        index = self.add_combo.findText(self.add_combo.currentText().strip(), Qt.MatchFlag.MatchFixedString)
        if index < 0:
            QMessageBox.warning(self, "Cannot add fighter", "Pick a fighter from the list.")
            return
        if len(self._order) >= MAX_P4P:
            QMessageBox.warning(self, "Cannot add fighter", f"Only the top {MAX_P4P} are tracked.")
            return
        self._order.append(self.add_combo.itemData(index))
        self._render(select_row=len(self._order) - 1)

    def _save(self) -> None:
        try:
            ranking_id = self.api.record_p4p(list(self._order))
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot record rankings", str(exc))
            return
        self.refresh()   # marks this month as recorded and adds it to the history
        self.message_label.setText(
            f"Recorded the pound-for-pound ranking for {self._month_label} (ranking #{ranking_id})."
        )

    # ------------------------------------------------------------------ #
    # History
    # ------------------------------------------------------------------ #
    def _reload_history(self) -> None:
        rankings = self.api.get_p4p_rankings()
        self.history_table.blockSignals(True)
        self.history_table.setRowCount(0)
        self.history_table.setRowCount(len(rankings))
        for r, h in enumerate(rankings):
            cells = [h["month_label"], date.fromisoformat(h["recorded_in_game_date"]).strftime("%d %b %Y")]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, h["p4p_ranking_id"])
                self.history_table.setItem(r, col, item)
        self.history_table.blockSignals(False)
        self._on_history_selected()

    def _selected_ranking_id(self) -> int | None:
        rows = self.history_table.selectionModel().selectedRows()
        if not rows:
            return None
        return self.history_table.item(rows[0].row(), 0).data(Qt.ItemDataRole.UserRole)

    def _on_history_selected(self) -> None:
        ranking_id = self._selected_ranking_id()
        self.delete_button.setEnabled(ranking_id is not None)
        self.detail_table.setRowCount(0)
        ranking = self.api.get_p4p_ranking(ranking_id) if ranking_id is not None else None
        if ranking is None:
            self.detail_label.setText("Select a ranking above to see it.")
            return
        month = (ranking["game_year"], ranking["game_month"])
        earlier = [h for h in self.api.get_p4p_rankings() if (h["game_year"], h["game_month"]) < month]
        previous = self.api.get_p4p_ranking(earlier[0]["p4p_ranking_id"]) if earlier else None
        previous_ranks = {e["fighter_id"]: e["rank"] for e in previous["entries"]} if previous else {}
        self.detail_label.setText(f"Pound-for-pound, {ranking['month_label']}"
                                  + (f"  (Chg: against {previous['month_label']})" if previous else "  (Chg: no earlier ranking)"))
        self.detail_table.setRowCount(len(ranking["entries"]))
        for r, e in enumerate(ranking["entries"]):
            fighter = self.api.get_fighter(e["fighter_id"])
            self._fill_row(self.detail_table, r, e["rank"], previous_ranks.get(e["fighter_id"]), e["fighter_name"],
                           fighter["country"] if fighter else None, [
                               e["weight_class_name"],
                               record_text(e["wins"], e["ko_wins"], e["losses"], e["draws"]),
                               ", ".join(e["belts"]),
                           ])

    def _delete_ranking(self) -> None:
        ranking_id = self._selected_ranking_id()
        if ranking_id is None:
            return
        ranking = self.api.get_p4p_ranking(ranking_id)
        if ranking is None:
            self.refresh()
            return
        if not confirm_warning(
            self,
            "Delete ranking?",
            f"Delete the pound-for-pound ranking for {ranking['month_label']}?",
            "This removes the whole snapshot (its entries, divisions, records and belts). If it is "
            "still the current month you can then record it again.",
            confirm_label="Delete ranking",
            cancel_label="Keep ranking",
        ):
            return
        try:
            self.api.delete_p4p_ranking(ranking_id)
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot delete ranking", str(exc))
            return
        self.refresh()
        self.message_label.setText(f"Deleted the pound-for-pound ranking for {ranking['month_label']}.")
