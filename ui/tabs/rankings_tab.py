from __future__ import annotations

from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QCompleter,
    QFormLayout,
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

from api.PrizeFighterAPI import MAX_RANKED, PrizefighterAPI, format_fighter_name
from ui.dialogs import confirm_warning
from ui.widgets import FlagIcons, make_table as _make_table, rank_change_item, record_text as _record_text

class RankingsTab(QWidget):
    def __init__(self, api: PrizefighterAPI, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.api = api
        self._order: list[int] = []               # the working top 10, best first (fighter ids)
        self._recorded: dict[int, bool] = {}      # division id -> already recorded this game month?
        self._division_names: dict[int, str] = {}
        self._month_label = ""
        self._limits: dict[int, dict] = {}        # division id -> weight limits
        self._eligible: list[dict] = []           # fighters within the chosen division's weight limits
        self._previous_ranks: dict[int, int] = {} # fighter id -> rank in the division's previous ranking (for Chg)
        self._flag = FlagIcons(api)

        layout = QHBoxLayout(self)
        layout.addWidget(self._build_record_panel(), 1)
        layout.addWidget(self._build_history_panel(), 1)

        self._connect_signals()
        self.refresh()

    # ------------------------------------------------------------------ #
    # Left side: record this month's rankings
    # ------------------------------------------------------------------ #
    def _build_record_panel(self) -> QWidget:
        box = QGroupBox("Record rankings")
        outer = QVBoxLayout(box)

        self.banner = QLabel()
        self.banner.setWordWrap(True)
        self.banner.setStyleSheet("font-weight: bold;")
        outer.addWidget(self.banner)

        self.form_widget = QWidget()   # disabled whenever recording is closed
        form_layout = QVBoxLayout(self.form_widget)
        form_layout.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.form_widget)

        form = QFormLayout()
        self.division = QComboBox()
        self.division.setPlaceholderText("Select a division")
        form.addRow("Division", self.division)
        form_layout.addLayout(form)

        self.info_label = QLabel("")
        self.info_label.setWordWrap(True)
        form_layout.addWidget(self.info_label)

        self.work_widget = QWidget()   # disabled when the division is already recorded
        work = QVBoxLayout(self.work_widget)
        work.setContentsMargins(0, 0, 0, 0)
        form_layout.addWidget(self.work_widget, 1)

        self.working = _make_table(["Rank", "Chg", "Fighter", "Record", "Belts held"], stretch_column=2)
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
        self.add_combo.lineEdit().setPlaceholderText("Type a name (fighters within this division's weight limits)")
        completer = self.add_combo.completer()
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.add_button = QPushButton("Add to bottom")
        add_row.addWidget(self.add_combo, 1)
        add_row.addWidget(self.add_button)
        work.addLayout(add_row)

        save_row = QHBoxLayout()
        self.save_button = QPushButton("Record rankings")
        self.save_button.setDefault(True)
        save_row.addStretch()
        save_row.addWidget(self.save_button)
        work.addLayout(save_row)

        self.message_label = QLabel("")
        self.message_label.setWordWrap(True)
        outer.addWidget(self.message_label)   # outside the disabled parts so it is never greyed out
        return box

    # ------------------------------------------------------------------ #
    # Right side: history
    # ------------------------------------------------------------------ #
    def _build_history_panel(self) -> QWidget:
        box = QGroupBox("Ranking history")
        outer = QVBoxLayout(box)

        top = QHBoxLayout()
        top.addWidget(QLabel("Division"))
        self.history_division = QComboBox()
        top.addWidget(self.history_division, 1)
        outer.addLayout(top)

        self.history_table = _make_table(["Month", "Division", "Recorded on", "Champion"], stretch_column=3)
        outer.addWidget(self.history_table, 1)

        self.detail_label = QLabel("Select a ranking above to see it.")
        self.detail_label.setWordWrap(True)
        self.detail_label.setStyleSheet("font-weight: bold;")
        outer.addWidget(self.detail_label)

        self.detail_table = _make_table(["Rank", "Chg", "Fighter", "Record then", "Belts then"], stretch_column=2)
        self.detail_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        outer.addWidget(self.detail_table, 1)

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
        self.division.currentIndexChanged.connect(self._on_division_changed)
        self.up_button.clicked.connect(lambda: self._move(-1))
        self.down_button.clicked.connect(lambda: self._move(1))
        self.remove_button.clicked.connect(self._remove)
        self.reset_button.clicked.connect(self._load_previous)
        self.add_button.clicked.connect(self._add_fighter)
        self.save_button.clicked.connect(self._save)

        self.history_division.currentIndexChanged.connect(lambda *_: self._reload_history())
        self.history_table.itemSelectionChanged.connect(self._on_history_selected)
        self.delete_button.clicked.connect(self._delete_ranking)

    def refresh(self) -> None:
        """Reload everything that can change elsewhere (called when this tab is shown)."""
        overview = self.api.get_ranking_overview()
        self.banner.setText(overview["message"])
        self.form_widget.setEnabled(overview["open"])
        self._month_label = overview["month_label"]

        keep = self.division.currentData()
        self._recorded = {d["weight_class_id"]: d["recorded"] for d in overview["divisions"]}
        self._division_names = {d["weight_class_id"]: d["name"] for d in overview["divisions"]}
        self.division.blockSignals(True)
        self.division.clear()
        self._limits = {w["weight_class_id"]: w for w in self.api.get_weight_classes()}
        for d in overview["divisions"]:
            suffix = "  (recorded)" if d["recorded"] else ""
            self.division.addItem(f"{d['name']} ({self._span(d['weight_class_id'])}){suffix}", d["weight_class_id"])
        self.division.setCurrentIndex(self.division.findData(keep) if keep is not None else -1)
        self.division.blockSignals(False)

        self._load_eligible()
        eligible_ids = {f["fighter_id"] for f in self._eligible}
        # drop anyone who retired or whose weight has moved out of this division since
        self._order = [fid for fid in self._order if fid in eligible_ids]
        self._update_division_state()
        self._render()

        self._reload_history_filter()
        self._reload_history()

    # ------------------------------------------------------------------ #
    # Working list
    # ------------------------------------------------------------------ #
    def _update_division_state(self) -> None:
        class_id = self.division.currentData()
        if class_id is None:
            self.info_label.setText("Select a division to start.")
            self.work_widget.setEnabled(False)
        elif self._recorded.get(class_id):
            self.info_label.setText(
                f"The {self._division_names[class_id]} rankings for {self._month_label} are already recorded: see the history on the right."
            )
            self.work_widget.setEnabled(False)
        else:
            self.work_widget.setEnabled(True)

    def _span(self, weight_class_id: int) -> str:
        wc = self._limits[weight_class_id]
        return f"{wc['min_weight_lbs']}+ lbs" if wc["max_weight_lbs"] is None else f"{wc['min_weight_lbs']}-{wc['max_weight_lbs']} lbs"

    def _load_eligible(self) -> None:
        """Only fighters whose current weight is within the chosen division's limits can be ranked in it."""
        class_id = self.division.currentData()
        self._eligible = self.api.get_ranking_eligible_fighters(class_id) if class_id is not None else []

    def _on_division_changed(self, *_args) -> None:
        self._load_eligible()
        self._update_division_state()
        self._load_previous()

    def _load_previous(self) -> None:
        """Start from the division's previous ranking (retired fighters are left out)."""
        class_id = self.division.currentData()
        self._order = []
        self._previous_ranks = {}
        note = ""
        if class_id is not None and not self._recorded.get(class_id):
            previous = self.api.get_previous_ranking(class_id)
            if previous is not None:              # Chg compares with it (everyone is NEW without one)
                self._previous_ranks = {e["fighter_id"]: e["rank"] for e in previous["entries"]}
            if previous is None:
                note = "No earlier ranking for this division: add fighters from the list below."
            else:
                self._order = [e["fighter_id"] for e in previous["entries"] if e["is_active"] and e["in_division"]]
                note = f"Copied from {previous['month_label']}. Reorder, remove or add fighters, then record."
                retired = [e["fighter_name"] for e in previous["entries"] if not e["is_active"]]
                moved = [e["fighter_name"] for e in previous["entries"] if e["is_active"] and not e["in_division"]]
                if retired:
                    note += f" Left out (retired): {', '.join(retired)}."
                if moved:
                    note += f" Left out (weight now outside this division): {', '.join(moved)}."
        if note:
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
            #name = format_fighter_name(f["first_name"], f["last_name"], f["nickname"], f["nickname_placement"])
            name = f"{f["first_name"]} {f["last_name"]}"
            belts = ", ".join(b["weight_class"] for b in self.api.get_belts_held(fighter_id))
            self._fill_row(self.working, r, r + 1, self._previous_ranks.get(fighter_id), name, f["country"],
                           [_record_text(f["wins"], f["ko_wins"], f["losses"], f["draws"]), belts])
        if select_row is not None and 0 <= select_row < len(self._order):
            self.working.selectRow(select_row)
        self.count_label.setText(f"{len(self._order)} of {MAX_RANKED}")
        self._fill_add_combo()

    def _fill_row(self, table, row: int, rank: int, previous_rank: int | None, name: str, country: str | None,
                  rest: list[str]) -> None:
        """Rank | Chg (against the previous ranking) | flag + fighter | the remaining columns."""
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
        """ Offer the fighters within this division's weight limits who aren't ranked yet """
        ranked = set(self._order)
        self.add_combo.blockSignals(True)
        self.add_combo.clear()
        for f in self._eligible:   # already sorted by name
            if f["fighter_id"] in ranked:
                continue
            #name = format_fighter_name(f["first_name"], f["last_name"], f["nickname"], f["nickname_placement"])
            name = f"{f["first_name"]} {f["last_name"]}"
            #label = f"{name}  (#{f['fighter_id']})  {f['weight_lbs']} lbs  {_record_text(f['wins'], f['ko_wins'], f['losses'], f['draws'])}"
            label = f"{name}  {f['weight_lbs']} lbs  {_record_text(f['wins'], f['ko_wins'], f['losses'], f['draws'])}"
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
        if len(self._order) >= MAX_RANKED:
            QMessageBox.warning(self, "Cannot add fighter", f"Only the top {MAX_RANKED} are tracked.")
            return
        self._order.append(self.add_combo.itemData(index))
        self._render(select_row=len(self._order) - 1)

    def _save(self) -> None:
        class_id = self.division.currentData()
        if class_id is None:
            QMessageBox.warning(self, "Cannot record rankings", "Select a division first.")
            return
        try:
            ranking_id = self.api.record_ranking(class_id, list(self._order))
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot record rankings", str(exc))
            return
        name = self._division_names[class_id]
        self.refresh()   # marks the division as recorded and adds it to the history
        self.message_label.setText(
            f"Recorded the {name} rankings for {self._month_label} (ranking #{ranking_id})."
        )

    # ------------------------------------------------------------------ #
    # History
    # ------------------------------------------------------------------ #
    def _reload_history_filter(self) -> None:
        keep = self.history_division.currentData()
        self.history_division.blockSignals(True)
        self.history_division.clear()
        self.history_division.addItem("All divisions", None)
        for d in self.api.get_ranking_divisions():
            self.history_division.addItem(d["weight_class_name"], d["weight_class_id"])
        index = self.history_division.findData(keep) if keep is not None else 0
        self.history_division.setCurrentIndex(max(index, 0))
        self.history_division.blockSignals(False)

    def _reload_history(self) -> None:
        rankings = self.api.get_rankings(self.history_division.currentData())
        self.history_table.blockSignals(True)
        self.history_table.setRowCount(0)
        self.history_table.setRowCount(len(rankings))
        for r, h in enumerate(rankings):
            cells = [
                h["month_label"],
                h["weight_class_name"],
                date.fromisoformat(h["recorded_in_game_date"]).strftime("%d %b %Y"),
                h["champion_name"] or "Vacant",
            ]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, h["ranking_id"])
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
        ranking = self.api.get_ranking(ranking_id) if ranking_id is not None else None
        if ranking is None:
            self.detail_label.setText("Select a ranking above to see it.")
            return
        previous = self._ranking_before(ranking)
        previous_ranks = {e["fighter_id"]: e["rank"] for e in previous["entries"]} if previous else {}
        self.detail_label.setText(
            f"{ranking['weight_class_name']}, {ranking['month_label']} - champion: "
            f"{ranking['champion_name'] or 'vacant'}"
            + (f"  (Chg: against {previous['month_label']})" if previous else "  (Chg: no earlier ranking)")
        )
        self.detail_table.setRowCount(len(ranking["entries"]))
        for r, e in enumerate(ranking["entries"]):
            fighter = self.api.get_fighter(e["fighter_id"])
            self._fill_row(self.detail_table, r, e["rank"], previous_ranks.get(e["fighter_id"]), e["fighter_name"],
                           fighter["country"] if fighter else None,
                           [_record_text(e["wins"], e["ko_wins"], e["losses"], e["draws"]), ", ".join(e["belts"])])

    def _ranking_before(self, ranking: dict) -> dict | None:
        """The same division's latest ranking from an earlier game month, or None."""
        month = (ranking["game_year"], ranking["game_month"])
        earlier = [h for h in self.api.get_rankings(ranking["weight_class_id"]) if (h["game_year"], h["game_month"]) < month]
        return self.api.get_ranking(earlier[0]["ranking_id"]) if earlier else None

    def _delete_ranking(self) -> None:
        ranking_id = self._selected_ranking_id()
        if ranking_id is None:
            return
        ranking = self.api.get_ranking(ranking_id)
        if ranking is None:
            self.refresh()
            return
        if not confirm_warning(
            self,
            "Delete ranking?",
            f"Delete the {ranking['weight_class_name']} ranking for {ranking['month_label']}?",
            "This removes the whole snapshot (its entries, records and belts). If it is still the "
            "current month you can then record it again.",
            confirm_label="Delete ranking",
            cancel_label="Keep ranking",
        ):
            return
        try:
            self.api.delete_ranking(ranking_id)
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot delete ranking", str(exc))
            return
        self.refresh()
        self.message_label.setText(f"Deleted the {ranking['weight_class_name']} ranking for {ranking['month_label']}.")
