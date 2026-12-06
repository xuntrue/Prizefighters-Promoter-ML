from __future__ import annotations
from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from api.PrizeFighterAPI import CARD_CATEGORIES, PrizefighterAPI
from ui.dialogs import confirm_warning
from ui.widgets import make_table

CATEGORY_LABELS = {"MAIN": "Main event", "COMAIN": "Co-main", "UNDERCARD": "Undercard", "PRELIMINARY": "Preliminary"}
CATEGORY_BUTTONS = (
    ("Main ->", "MAIN"),
    ("Co-main ->", "COMAIN"),
    ("Undercard ->", "UNDERCARD"),
    ("Preliminary ->", "PRELIMINARY"),
)
SINGLE_SLOT = ("MAIN", "COMAIN")   # at most one bout each

class CardsTab(QWidget):
    def __init__(self, api: PrizefighterAPI, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.api = api
        self._date: date | None = None
        self._bouts: dict[int, dict] = {}                             # bout_id -> bout row, for this date
        self._available: list[int] = []                               # scheduled bouts not on the card
        self._card: dict[str, list[int]] = {c: [] for c in CARD_CATEGORIES}
        self._existing_card: dict | None = None                       # the saved card for this date, if any
        self._selected_arena_id: int | None = None
        self._last_side = "left"                                      # which table the user last picked from

        layout = QHBoxLayout(self)
        layout.addWidget(self._build_left_panel(), 5)
        layout.addLayout(self._build_middle_buttons())
        layout.addWidget(self._build_right_panel(), 6)

        self._connect_signals()
        self.refresh()

    # ------------------------------------------------------------------ #
    # Building the panels
    # ------------------------------------------------------------------ #
    def _build_left_panel(self) -> QWidget:
        box = QGroupBox("Scheduled bouts")
        outer = QVBoxLayout(box)

        form = QFormLayout()
        self.date_combo = QComboBox()
        self.date_combo.setPlaceholderText("Select a date")
        form.addRow("Date", self.date_combo)
        outer.addLayout(form)

        self.available_table = make_table(
            ["Rounds", "Weight class", "Red corner", "Blue corner", "Title", "Bout #"], stretch_column=2
        )
        outer.addWidget(self.available_table, 1)
        self.available_label = QLabel("")
        outer.addWidget(self.available_label)
        return box

    def _build_middle_buttons(self) -> QVBoxLayout:
        column = QVBoxLayout()
        column.addStretch()
        self.category_buttons: list[tuple[QPushButton, str]] = []
        for label, category in CATEGORY_BUTTONS:
            button = QPushButton(label)
            button.setMinimumWidth(110)
            button.clicked.connect(lambda _checked=False, c=category: self._assign(c))
            column.addWidget(button)
            self.category_buttons.append((button, category))
        self.remove_button = QPushButton("<- Remove")
        self.remove_button.setMinimumWidth(110)
        column.addWidget(self.remove_button)
        column.addStretch()
        return column

    def _build_right_panel(self) -> QWidget:
        box = QGroupBox("Boxing card")
        outer = QVBoxLayout(box)

        self.card_table = make_table(["#", "Category", "Bout", "Rounds", "Weight class"], stretch_column=2)
        outer.addWidget(self.card_table, 3)

        move_row = QHBoxLayout()
        self.up_button = QPushButton("Move up")
        self.down_button = QPushButton("Move down")
        self.card_count_label = QLabel("")
        move_row.addWidget(self.up_button)
        move_row.addWidget(self.down_button)
        move_row.addStretch()
        move_row.addWidget(self.card_count_label)
        outer.addLayout(move_row)

        form = QFormLayout()
        self.headline_label = QLabel("")
        self.headline_label.setStyleSheet("font-weight: bold;")
        self.slogan = QLineEdit()
        self.slogan.setPlaceholderText("Optional, e.g. Rumble in the Jungle")
        form.addRow("Headline", self.headline_label)
        form.addRow("Slogan", self.slogan)
        outer.addLayout(form)

        self.fans_label = QLabel("")
        self.fans_label.setWordWrap(True)
        outer.addWidget(self.fans_label)
        self.venue_table = make_table(["Venue", "City", "Country", "Capacity", "Why"], stretch_column=0)
        outer.addWidget(self.venue_table, 2)

        buttons = QHBoxLayout()
        self.delete_button = QPushButton("Delete card")
        self.save_button = QPushButton("Save card")
        self.save_button.setDefault(True)
        buttons.addWidget(self.delete_button)
        buttons.addStretch()
        buttons.addWidget(self.save_button)
        outer.addLayout(buttons)

        self.message_label = QLabel("")
        self.message_label.setWordWrap(True)
        outer.addWidget(self.message_label)
        return box

    def _connect_signals(self) -> None:
        self.date_combo.currentIndexChanged.connect(lambda *_: self._load_date())
        self.available_table.itemSelectionChanged.connect(lambda: self._picked("left"))
        self.card_table.itemSelectionChanged.connect(lambda: self._picked("right"))
        self.remove_button.clicked.connect(self._remove)
        self.up_button.clicked.connect(lambda: self._move(-1))
        self.down_button.clicked.connect(lambda: self._move(1))
        self.venue_table.itemSelectionChanged.connect(self._on_venue_selected)
        self.save_button.clicked.connect(self._save_card)
        self.delete_button.clicked.connect(self._delete_card)

    # ------------------------------------------------------------------ #
    # Loading
    # ------------------------------------------------------------------ #
    def refresh(self) -> None:
        """Reload the list of dates (called when this tab is shown) without losing work in progress."""
        keep = self.date_combo.currentData()
        self.date_combo.blockSignals(True)
        self.date_combo.clear()
        for d in self.api.get_card_dates():
            day = date.fromisoformat(d["bout_date"])
            suffix = "  (card saved)" if d["has_card"] else ""
            self.date_combo.addItem(f"{day.strftime('%a %d %b %Y')}  -  {d['scheduled_count']} scheduled{suffix}", d["bout_date"])
        index = self.date_combo.findData(keep) if keep is not None else -1
        self.date_combo.setCurrentIndex(index)
        self.date_combo.blockSignals(False)

        if index >= 0 and self._date is not None and self._date.isoformat() == keep:
            self._sync_with_database()   # same date: keep the card being assembled
        else:
            self._load_date()

    def _load_date(self) -> None:
        """Start from what the database has for the chosen date: its saved card and its scheduled bouts."""
        iso = self.date_combo.currentData()
        self._date = date.fromisoformat(iso) if iso else None
        self._bouts = {}
        self._available = []
        self._card = {c: [] for c in CARD_CATEGORIES}
        self._existing_card = None
        self._selected_arena_id = None
        self.slogan.clear()
        self.message_label.setText("")
        if self._date is not None:
            self._existing_card = self.api.get_card_for_date(self._date)
            if self._existing_card:
                for b in self._existing_card["bouts"]:
                    self._bouts[b["bout_id"]] = b
                    self._card[b["category"]].append(b["bout_id"])
                self.slogan.setText(self._existing_card["slogan"] or "")
                self._selected_arena_id = self._existing_card["arena_id"]
            for b in self.api.get_scheduled_bouts_for_date(self._date):
                self._bouts[b["bout_id"]] = b
                self._available.append(b["bout_id"])
        self._render()

    def _sync_with_database(self) -> None:
        """Pick up bouts scheduled or cancelled elsewhere, keeping the card as the user has arranged it."""
        scheduled = self.api.get_scheduled_bouts_for_date(self._date)
        self._existing_card = self.api.get_card_for_date(self._date)
        valid = {b["bout_id"] for b in scheduled}
        if self._existing_card:
            valid |= {b["bout_id"] for b in self._existing_card["bouts"]}
            for b in self._existing_card["bouts"]:
                self._bouts[b["bout_id"]] = b
        for b in scheduled:
            self._bouts[b["bout_id"]] = b
        for category in CARD_CATEGORIES:
            self._card[category] = [i for i in self._card[category] if i in valid]
        on_card = {i for ids in self._card.values() for i in ids}
        self._available = [b["bout_id"] for b in scheduled if b["bout_id"] not in on_card]
        self._render()

    # ------------------------------------------------------------------ #
    # Moving bouts around
    # ------------------------------------------------------------------ #
    def _flat(self) -> list[tuple[str, int]]:
        """The card in running order: [(category, bout_id), ...], main event first."""
        return [(category, bout_id) for category in CARD_CATEGORIES for bout_id in self._card[category]]

    def _picked(self, side: str) -> None:
        table = self.available_table if side == "left" else self.card_table
        if table.selectionModel().selectedRows():
            self._last_side = side

    @staticmethod
    def _selected_id(table) -> int | None:
        rows = table.selectionModel().selectedRows()
        return table.item(rows[0].row(), 0).data(Qt.ItemDataRole.UserRole) if rows else None

    def _category_of(self, bout_id: int) -> str | None:
        return next((c for c in CARD_CATEGORIES if bout_id in self._card[c]), None)

    def _assign(self, category: str) -> None:
        """Put the selected bout into a category (from the left panel, or from another category)."""
        if self._date is None:
            return
        order = (self.available_table, self.card_table) if self._last_side == "left" else (self.card_table, self.available_table)
        bout_id = next((i for i in (self._selected_id(t) for t in order) if i is not None), None)
        if bout_id is None:
            self.message_label.setText("Select a bout first.")
            return

        old = self._category_of(bout_id)
        if old == category:
            return
        if category in SINGLE_SLOT and self._card[category]:
            occupant = self._card[category][0]
            if old is None:
                QMessageBox.warning(
                    self, "Slot taken",
                    f"The card already has a {CATEGORY_LABELS[category].lower()}. Move or remove that bout first.",
                )
                return
            # a bout already on the card takes the slot and the occupant takes its place (a swap)
            slot = self._card[old].index(bout_id)
            self._card[old][slot] = occupant
            self._card[category] = [bout_id]
        else:
            if old is None:
                self._available.remove(bout_id)
            else:
                self._card[old].remove(bout_id)
            self._card[category].append(bout_id)
        self.message_label.setText("")
        self._render(select_bout=bout_id)

    def _remove(self) -> None:
        bout_id = self._selected_id(self.card_table)
        if self._date is None or bout_id is None:
            self.message_label.setText("Select a bout on the card first.")
            return
        self._card[self._category_of(bout_id)].remove(bout_id)
        self._available.append(bout_id)
        self._available.sort(key=lambda i: (-self._bouts[i]["scheduled_rounds"], i))   # rounds, then bout_id
        self.message_label.setText("")
        self._render()

    def _move(self, delta: int) -> None:
        """Reorder within a category (the category order itself is fixed)."""
        bout_id = self._selected_id(self.card_table)
        if bout_id is None:
            return
        ids = self._card[self._category_of(bout_id)]
        index = ids.index(bout_id)
        target = index + delta
        if 0 <= target < len(ids):
            ids[index], ids[target] = ids[target], ids[index]
            self._render(select_bout=bout_id)

    # ------------------------------------------------------------------ #
    # Drawing
    # ------------------------------------------------------------------ #
    def _bout_text(self, bout_id: int) -> str:
        b = self._bouts[bout_id]
        return f"{b['red_name']} vs {b['blue_name']}" + ("  (title)" if b["is_championship"] else "")

    def _render(self, select_bout: int | None = None) -> None:
        self.available_table.blockSignals(True)
        self.available_table.setRowCount(0)
        self.available_table.setRowCount(len(self._available))
        for r, bout_id in enumerate(self._available):
            b = self._bouts[bout_id]
            cells = [str(b["scheduled_rounds"]), b["weight_class"], b["red_name"], b["blue_name"],
                     "Yes" if b["is_championship"] else "", str(bout_id)]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if col in (0, 4, 5):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, bout_id)
                self.available_table.setItem(r, col, item)
        self.available_table.blockSignals(False)
        self.available_label.setText(f"{len(self._available)} bout(s) not on the card")

        flat = self._flat()
        self.card_table.blockSignals(True)
        self.card_table.setRowCount(0)
        self.card_table.setRowCount(len(flat))
        for r, (category, bout_id) in enumerate(flat):
            b = self._bouts[bout_id]
            cells = [str(r + 1), CATEGORY_LABELS[category], self._bout_text(bout_id),
                     str(b["scheduled_rounds"]), b["weight_class"]]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if col in (0, 3):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, bout_id)
                self.card_table.setItem(r, col, item)
            if select_bout == bout_id:
                self.card_table.selectRow(r)
                self._last_side = "right"
        self.card_table.blockSignals(False)
        self.card_count_label.setText(f"{len(flat)} bout(s) on the card")

        has_date = self._date is not None
        self.delete_button.setVisible(self._existing_card is not None)
        self.save_button.setEnabled(has_date)
        self._update_headline_and_venues()

    def _update_headline_and_venues(self) -> None:
        main = self._card["MAIN"][0] if self._card["MAIN"] else None
        comain = self._card["COMAIN"][0] if self._card["COMAIN"] else None
        self.venue_table.blockSignals(True)
        self.venue_table.setRowCount(0)
        if main is None:
            self.headline_label.setText("(choose a main event)")
            self.fans_label.setText("Choose a main event to see venue options.")
            self.venue_table.blockSignals(False)
            self._selected_arena_id = None
            return

        self.headline_label.setText(self.api.get_headline(main))
        keep = self._existing_card["arena_id"] if self._existing_card else None   # the venue already booked
        result = self.api.get_venue_options(main, comain, keep_arena_id=keep)

        who = ", ".join(f"{f['fighter_name']} {f['fans']:,}" for f in result["fans"])
        note = (
            "" if result["mode"] == "sellout"
            else " No arena can be sold out at this fan count, so the smallest arenas are shown."
        )
        self.fans_label.setText(f"Fan base of the main and co-main fighters: {result['total_fans']:,} ({who}).{note}")

        options = result["options"]
        self.venue_table.setRowCount(len(options))
        chosen_row = None
        for r, a in enumerate(options):
            cells = [a["arena_name"], a["city"], a["country_name"], f"{a['capacity']:,}", ", ".join(a["why"])]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if col == 3:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, a["arena_id"])
                self.venue_table.setItem(r, col, item)
            if a["arena_id"] == self._selected_arena_id:
                chosen_row = r
        if chosen_row is not None:
            self.venue_table.selectRow(chosen_row)
        else:
            self._selected_arena_id = None   # the earlier choice is no longer on offer
        self.venue_table.blockSignals(False)

    def _on_venue_selected(self) -> None:
        self._selected_arena_id = self._selected_id(self.venue_table)

    # ------------------------------------------------------------------ #
    # Saving and deleting
    # ------------------------------------------------------------------ #
    def _summary_text(self, headline: str) -> str:
        arena = next(
            (self.venue_table.item(r, 0).text(), self.venue_table.item(r, 1).text(), self.venue_table.item(r, 3).text())
            for r in range(self.venue_table.rowCount())
            if self.venue_table.item(r, 0).data(Qt.ItemDataRole.UserRole) == self._selected_arena_id
        )
        lines = [f"{self._date.strftime('%A %d %B %Y')}: {headline}"]
        slogan = self.slogan.text().strip()
        if slogan:
            lines.append(f'Slogan: "{slogan}"')
        lines.append(f"Venue: {arena[0]}, {arena[1]} (capacity {arena[2]})")
        lines.append("")
        for position, (category, bout_id) in enumerate(self._flat(), start=1):
            b = self._bouts[bout_id]
            label = {"COMAIN": "CO-MAIN"}.get(category, category)
            title = ", title bout" if b["is_championship"] else ""
            lines.append(f"{position}. {label}: {self._bout_text(bout_id).replace('  (title)', '')} "
                         f"({b['scheduled_rounds']} rounds, {b['weight_class']}{title})")
        return "\n".join(lines)

    def _save_card(self) -> None:
        if self._date is None:
            return
        if not self._card["MAIN"]:
            QMessageBox.warning(self, "Cannot save card", "Choose a main event first.")
            return
        if self._selected_arena_id is None:
            QMessageBox.warning(self, "Cannot save card", "Choose a venue for the card.")
            return

        entries = [(bout_id, category) for category, bout_id in self._flat()]
        if not confirm_warning(
            self,
            "Save card?",
            "Please check that the order of the bouts and the label of each bout are correct.",
            self._summary_text(self.headline_label.text()),
            confirm_label="Save card",
            cancel_label="Go back",
        ):
            return
        try:
            card_id = self.api.save_card(self._date, entries, self._selected_arena_id, self.slogan.text())
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot save card", str(exc))
            return
        saved_for = self._date
        headline = self.api.get_card_for_date(saved_for)["headline"]
        self.refresh()
        self._load_date()   # show the card exactly as stored
        self.message_label.setText(f"Saved card #{card_id} for {saved_for.strftime('%d %B %Y')}: {headline}. Its bouts are now evented.")

    def _delete_card(self) -> None:
        if self._existing_card is None:
            return
        card = self._existing_card
        if not confirm_warning(
            self,
            "Delete card?",
            f"Delete the card for {self._date.strftime('%d %B %Y')} ({card['headline']})?",
            "Its bouts go back to 'scheduled' and can be carded again. This only works while "
            "every bout on the card is still 'evented'.",
            confirm_label="Delete card",
            cancel_label="Keep card",
        ):
            return
        try:
            self.api.delete_card(card["card_id"])
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot delete card", str(exc))
            return
        self.refresh()
        self._load_date()
        self.message_label.setText(f"Deleted the card for {card['card_date']}; its bouts are scheduled again.")