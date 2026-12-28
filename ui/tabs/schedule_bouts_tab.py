"""Schedule Bouts tab: pick a division, two fighters, a Saturday and the scheduled rounds.

Under the two corners: a star rating from each fighter's latest attributes (sum / STAR_DIVISOR, at most 6
stars, the last one partly filled), their stats side by side (weight with the gap on the heavier one, age, record, rank, gym), then each fighter's last
RECENT_BOUTS recorded results (W/L/D, method, opponent with flag, date) to help matchmaking.
With GYM_POLICY on, two fighters under contract with the same gym can't be booked against each other. A fighter
stopped (KO/TKO) in their last bout can't fight again within the medical suspension (api/bouts.py,
MEDICAL_SUSPENSION / MEDICAL_SUSPENSION_DAYS); the note under the pickers says so, the pickers aren't filtered,
and Schedule bout / Save changes is disabled while the chosen date is too soon (or, with GYM_POLICY on, while the
two share a gym), with the reason in its tooltip. When the two have met before (recorded or still booked), the
note says so: "Rematch: this would be fight II" and each earlier meeting with its date and result.

Edit mode: select a 'scheduled' bout on the right and press Edit selected bout. The form on the left then
edits that bout (date, rounds, title, corners; the division is locked) until Save changes or Discard changes.
"""

from __future__ import annotations

from datetime import date

import calendar

from PySide6.QtCore import Qt, QUrl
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
    MAX_STARS,
    ROUND_OPTIONS,
    NewBout,
    PrizefighterAPI,
    comparison_stats,
    describe_game_date,
    format_fighter_name,
    star_rating,
)
from ui.dialogs import confirm_warning
from ui.widgets import ColumnFilterBar, FlagIcons, StarRating

BOUT_DATE_CHOICES = 26   # how many upcoming Saturdays the date list offers
DEFAULT_ROUNDS = 10
STATUS_ROLE = int(Qt.ItemDataRole.UserRole) + 1   # extra item data: the bout's status
EMPTY = "\u2014"
RED_COLOR, BLUE_COLOR = "#d32f2f", "#1976d2"
COMPARE_ROWS = ("weight", "age", "record", "rank", "gym")  # the rows compared under the two corners (weight first,
                                                           # right under the star rating)
WINS_COLOUR, LOSSES_COLOUR, DRAWS_COLOUR, CHAMPION_COLOUR = "#2e7d32", "#d32f2f", "#1976d2", "#c9a227"
RECENT_BOUTS = 3                                            # how many recent results each corner shows
OUTCOME_COLOURS = {"W": "#2e7d32", "L": "#d32f2f", "D": None}
BOUT_COLUMNS = ["Date", "Weight class", "Red corner", "Blue corner", "Rounds", "Title", "Status"]
DATE_COL, DIVISION_COL, TITLE_COL, STATUS_COL = 0, 1, 5, 6
STATUS_ORDER = ("scheduled", "evented", "meta")
DIVISION_FILTER_CHARS = 6   # the division filter box is sized for this many characters, not its longest name
SHOW_WEIGHT_GAP = False     # True: the heavier fighter's Weight row also shows the gap in grey, e.g. '150 lbs (+3 lbs)'
GYM_POLICY = True           # True: two fighters with active contracts at the same gym can't be booked against each other
GYM_ENDING_MONTHS = 3       # a gym contract ending within this many months of the in-game date shows its end date
GYM_CLASH_COLOUR = "#d32f2f"
REMATCH_COLOUR = "#e0a000"  # the rematch lines under the pickers (a warning, not a block)
NEW_TITLE, SCHEDULE_LABEL, CLEAR_LABEL = "Schedule a bout", "Schedule bout", "Clear"
SAVE_LABEL, DISCARD_LABEL = "Save changes", "Discard changes"   # the same buttons while editing a bout

def roman(number: int) -> str:
    """1 -> 'I', 2 -> 'II', 4 -> 'IV', 14 -> 'XIV'."""
    out = ""
    for value, letters in ((1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"), (50, "L"),
                           (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
        count, number = divmod(number, value)
        out += letters * count
    return out


class ScheduleBoutsTab(QWidget):
    def __init__(self, api: PrizefighterAPI, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.api = api
        self._eligible: list[dict] = []          # active fighters in the chosen division
        self._bouts: list[dict] = []             # bouts not yet completed (before the filters)
        self._rounds_before_title: int | None = None
        self._flag = FlagIcons(api)
        self._editing: dict | None = None        # the pending-bout row being edited (None = scheduling a new bout)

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
        box = QGroupBox(NEW_TITLE)
        self.form_box = box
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

        self.championship = QCheckBox("Championship bout")
        self.title_info = QLabel("")             # why a title bout is or isn't possible, on the same row
        self.title_info.setWordWrap(True)
        self.title_info.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        title_row = QHBoxLayout()
        title_row.addWidget(self.championship)
        title_row.addWidget(self.title_info, 1)
        form_layout.addLayout(title_row)

        # --- the two corners side by side, with their stats and recent results underneath ---
        form_layout.addLayout(self._build_corners_grid())

        buttons = QHBoxLayout()
        self.swap_button = QPushButton("Swap corners")
        self.clear_button = QPushButton(CLEAR_LABEL)
        self.schedule_button = QPushButton(SCHEDULE_LABEL)
        self.schedule_button.setDefault(True)
        buttons.addWidget(self.swap_button)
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
        self.gym_note = QLabel("")               # same gym, rematch and medical suspensions, for the chosen pair
        self.gym_note.setWordWrap(True)
        self.gym_note.setTextFormat(Qt.TextFormat.RichText)
        grid.addWidget(self.gym_note, 2, 0, 1, 2)

        divider = QFrame()
        divider.setFrameShape(QFrame.Shape.HLine)
        divider.setFrameShadow(QFrame.Shadow.Sunken)
        grid.addWidget(divider, 3, 0, 1, 2)

        # the star rating, above the stats: stars, then a grey note (the number, or why there is none)
        self._red_stars, self._blue_stars = StarRating(MAX_STARS), StarRating(MAX_STARS)
        self._red_star_note, self._blue_star_note = QLabel(""), QLabel("")
        for column, (stars, note) in enumerate(((self._red_stars, self._red_star_note),
                                                (self._blue_stars, self._blue_star_note))):
            note.setStyleSheet("color: #888;")
            cell = QHBoxLayout()
            cell.addWidget(QLabel("Rating:"))
            cell.addWidget(stars)
            cell.addWidget(note)
            cell.addStretch()
            grid.addLayout(cell, 4, column)

        # one label per stat per corner, laid out so each stat sits on the same row for both fighters
        self._red_stats: dict[str, QLabel] = {}
        self._blue_stats: dict[str, QLabel] = {}
        for row, key in enumerate(COMPARE_ROWS, start=5):
            for column, stats in enumerate((self._red_stats, self._blue_stats)):
                label = QLabel()
                label.setTextFormat(Qt.TextFormat.RichText)
                stats[key] = label
                grid.addWidget(label, row, column)

        # each corner's last RECENT_BOUTS results, one line per bout, newest first
        row = 5 + len(COMPARE_ROWS)
        heading = QLabel(f"Last {RECENT_BOUTS} bouts")
        heading.setStyleSheet("font-weight: bold; margin-top: 8px;")
        grid.addWidget(heading, row, 0, 1, 2)
        self._red_recent: list[QLabel] = []
        self._blue_recent: list[QLabel] = []
        for i in range(RECENT_BOUTS):
            for column, lines in enumerate((self._red_recent, self._blue_recent)):
                label = QLabel()
                label.setTextFormat(Qt.TextFormat.RichText)
                lines.append(label)
                grid.addWidget(label, row + 1 + i, column)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        return grid

    # ------------------------------------------------------------------ #
    # Right side: pending bouts
    # ------------------------------------------------------------------ #
    def _build_bouts_panel(self) -> QWidget:
        box = QGroupBox("Upcoming bouts")
        outer = QVBoxLayout(box)

        self.table = QTableWidget(0, len(BOUT_COLUMNS))
        self.table.setHorizontalHeaderLabels(BOUT_COLUMNS)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        for col in (2, 3):
            self.table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
        # Filters: one box directly above the Date, Weight class, Title and Status columns.
        self.date_filter, self.division_filter = QComboBox(), QComboBox()
        self.title_filter, self.status_filter = QComboBox(), QComboBox()
        # Don't let the longest division name widen its column: the box can be narrower than its items
        # (the drop-down list still shows them in full, see _refill).
        self.division_filter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.division_filter.setMinimumContentsLength(DIVISION_FILTER_CHARS)
        self.title_filter.addItem("All", None)
        self.title_filter.addItem("Yes", True)
        self.title_filter.addItem("No", False)
        self.column_filters = ColumnFilterBar(
            self.table, {DATE_COL: self.date_filter, DIVISION_COL: self.division_filter,
                         TITLE_COL: self.title_filter, STATUS_COL: self.status_filter}
        )
        outer.addWidget(self.column_filters)
        outer.addWidget(self.table, 1)

        row = QHBoxLayout()
        self.count_label = QLabel("")
        self.count_label.setWordWrap(True)   # never widens the panel
        self.edit_bout_button = QPushButton("Edit selected bout")
        self.edit_bout_button.setEnabled(False)
        self.cancel_bout_button = QPushButton("Cancel selected bout")
        self.cancel_bout_button.setEnabled(False)
        self.reset_filters_button = QPushButton("Show all")
        row.addWidget(self.count_label, 1)
        row.addWidget(self.reset_filters_button)
        row.addWidget(self.edit_bout_button)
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
        self.bout_date.currentIndexChanged.connect(self._update_gym_note)   # a suspension depends on the date
        self.championship.toggled.connect(self._on_championship_toggled)
        self.clear_button.clicked.connect(self._on_clear)
        self.schedule_button.clicked.connect(self._schedule_bout)
        self.swap_button.clicked.connect(self._swap_corners)
        self.edit_bout_button.clicked.connect(self._start_edit)
        self.table.itemSelectionChanged.connect(self._on_bout_selected)
        self.cancel_bout_button.clicked.connect(self._cancel_bout)
        for combo in self._filters():
            combo.currentIndexChanged.connect(self._show_bouts)
        self.reset_filters_button.clicked.connect(self._reset_filters)

    def refresh(self) -> None:
        """Reload everything that can change elsewhere (called when this tab is shown)."""
        is_open, message = self.api.get_scheduling_status()
        self.banner.setText(message)
        self.form_widget.setEnabled(is_open)
        self._load_weight_classes()
        self._load_dates(is_open)
        self._on_weight_class_changed(keep_corners=True)
        self._reload_bouts()
        if self._editing is not None:      # the bout may have moved on (put on a card, cancelled) or the day changed
            still = next((b for b in self._bouts if b["bout_id"] == self._editing["bout_id"]), None)
            if not is_open or still is None or still["status"] != "scheduled":
                self._end_edit(f"Stopped editing bout #{self._editing['bout_id']}: it can no longer be changed here.")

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
                self.bout_date.addItem(self._date_text(d), d.isoformat())
        self.bout_date.setCurrentIndex(self.bout_date.findData(keep) if keep is not None else -1)
        self.bout_date.blockSignals(False)

    @staticmethod
    def _date_text(d: date) -> str:
        return f"{d.strftime('%d %b %Y')}  -  {describe_game_date(d)}"

    @staticmethod
    def _display_name(fighter: dict) -> str:
        #name = format_fighter_namefighter["first_name"], fighter["last_name"], fighter["nickname"], fighter["nickname_placement"])
        name = f"{fighter['first_name']} {fighter['last_name']}"
        return name
        

    def _fill_corner(self, combo: QComboBox, keep_id: int | None, exclude_id: int | None) -> None:
        """List the division's fighters A-Z by the name shown, with their flags, leaving out the one in the
        other corner."""
        combo.blockSignals(True)
        combo.clear()
        own = {self._editing["red_fighter_id"], self._editing["blue_fighter_id"]} if self._editing else set()
        for f in sorted(self._eligible, key=lambda f: self._display_name(f).casefold()):
            if f["fighter_id"] == exclude_id:
                continue
            if f.get("booked_bout_date") and f["fighter_id"] not in own:   # one bout at a time (the edited bout's own pair stays)
                continue
            label = f"{self._display_name(f)}"  #{f['fighter_id']})"
            combo.addItem(self._flag(f.get("country")), label, f["fighter_id"])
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
        class_id = self.weight_class.currentData()
        for combo, labels in ((self.red, self._red_stats), (self.blue, self._blue_stats)):
            fighter_id = combo.currentData()
            fighter = next((f for f in self._eligible if f["fighter_id"] == fighter_id), None)
            standing = self.api.get_division_standing(class_id, fighter_id) if fighter and class_id is not None else None
            texts = self._comparison_texts(comparison_stats(fighter, today) if fighter else None, standing)
            texts["gym"] = self._gym_text(self.api.get_active_contract(fighter_id) if fighter else None, today, bool(fighter))
            if fighter and SHOW_WEIGHT_GAP:
                texts["weight"] += self._weight_gap(fighter, self._other_fighter(combo))
            for key, label in labels.items():
                label.setText(texts[key])
        for combo, stars, note in ((self.red, self._red_stars, self._red_star_note),
                                   (self.blue, self._blue_stars, self._blue_star_note)):
            self._show_rating(combo.currentData(), stars, note)
        self._update_gym_note()
        for combo, lines in ((self.red, self._red_recent), (self.blue, self._blue_recent)):
            fighter_id = combo.currentData()
            recent = self.api.get_recent_results(fighter_id, RECENT_BOUTS) if fighter_id is not None else []
            for i, label in enumerate(lines):
                if i < len(recent):
                    label.setText(self._recent_html(recent[i]))
                elif i == 0 and fighter_id is not None:
                    label.setText('<span style="color:#888;">No recorded bouts yet</span>')
                else:
                    label.setText("")

    def _show_rating(self, fighter_id: int | None, stars: StarRating, note: QLabel) -> None:
        """Stars from the fighter's latest attributes record; empty stars and a note when there is none."""
        attributes = self.api.get_attributes(fighter_id) if fighter_id is not None else None
        if attributes is None:
            stars.setValue(None)
            note.setText("no attributes yet" if fighter_id is not None else "")
            stars.setToolTip("")
            return
        rating = star_rating(attributes)
        stars.setValue(rating)
        note.setText("")
        stars.setToolTip(f"{rating:.2f} of {MAX_STARS} stars ({int(100 * (rating % 1))}% of the way to the next star)"
                         if rating < MAX_STARS else f"{MAX_STARS} of {MAX_STARS} stars")

    def _recent_html(self, bout: dict) -> str:
        """'W  KO 7/12  vs [flag] Opponent  20 Jan 1990' (rounds lasted / scheduled; W green, L red, D plain)."""
        outcome = bout["outcome"]
        colour = OUTCOME_COLOURS[outcome]
        letter = f'<b style="color:{colour};">{outcome}</b>' if colour else f"<b>{outcome}</b>"
        method = (bout["draw_type"] or "decision") if bout["method"] == "DRAW" else bout["method"]
        how = f"{method} {bout['end_round']}/{bout['scheduled_rounds']}"   # rounds lasted / scheduled
        flag = self.api.get_flag_path(bout["opponent_country"]) if bout["opponent_country"] else None
        img = f'<img src="{QUrl.fromLocalFile(str(flag)).toString()}" width="16" height="11"> ' if flag else ""
        when = date.fromisoformat(bout["bout_date"]).strftime("%d %b %Y")
        return (f'{letter}&nbsp;&nbsp;{how}&nbsp;&nbsp;vs {img}{bout["opponent_name"]}'
                f'&nbsp;&nbsp;<span style="color:#888;">{when}</span>')

    @staticmethod
    def _comparison_texts(stats: dict | None, standing: dict | None = None) -> dict[str, str]:
        """Age; Record as Wins(KOs)-Losses-Draws (green, red, blue); Rank in the division's latest ranking
        (#n, '-' if not ranked, 'Champion' in gold)."""
        if stats is None:
            return {"weight": f"Weight: {EMPTY}", "age": f"Age: {EMPTY}", "record": f"Record: {EMPTY}", "rank": f"Rank: {EMPTY}", "gym": f"Gym: {EMPTY}"}

        def plural(n: int, word: str) -> str:
            return f"{n} {word}{'' if n == 1 else 's'}"

        record = (f'<span style="color:{WINS_COLOUR};">{stats["wins"]}({stats["ko_wins"]})</span>-'
                  f'<span style="color:{LOSSES_COLOUR};">{stats["losses"]}</span>-'
                  f'<span style="color:{DRAWS_COLOUR};">{stats["draws"]}</span>')
        if standing and standing["is_champion"]:
            rank = f'<b style="color:{CHAMPION_COLOUR};">Champion</b>'
        elif standing and standing["rank"] is not None:
            rank = f"#{standing['rank']}"
        else:
            rank = "-"
        return {
            "weight": f"Weight: {stats['weight_lbs']} lbs",
            "age": f"Age: {plural(stats['age_years'], 'year')}, {plural(stats['age_months'], 'month')}",
            "record": f"Record: {record}",
            "rank": f"Rank: {rank}",
            "gym": f"Gym: {EMPTY}",
        }

    def _other_fighter(self, combo: QComboBox) -> dict | None:
        """The eligible-fighters row chosen in the other corner, or None."""
        other_id = (self.blue if combo is self.red else self.red).currentData()
        return next((f for f in self._eligible if f["fighter_id"] == other_id), None)

    @staticmethod
    def _weight_gap(fighter: dict, other: dict | None) -> str:
        """' (+n lbs)' in grey on the heavier fighter when both corners are chosen; '' otherwise."""
        if other is None or fighter["weight_lbs"] <= other["weight_lbs"]:
            return ""
        return f' <span style="color:#888;">(+{fighter["weight_lbs"] - other["weight_lbs"]} lbs)</span>'

    def _gym_text(self, contract: dict | None, today: date, chosen: bool) -> str:
        """'Gym: [flag] Name', plus the end date when it ends within GYM_ENDING_MONTHS; 'Gym: -' with no contract."""
        if not chosen:
            return f"Gym: {EMPTY}"
        if contract is None:
            return "Gym: -"
        flag = self.api.get_flag_path(contract["gym_country"]) if contract.get("gym_country") else None
        img = f'<img src="{QUrl.fromLocalFile(str(flag)).toString()}" width="16" height="11"> ' if flag else ""
        ends = date.fromisoformat(contract["expires_in_game_date"])
        soon = f' <span style="color:#888;">({ends.strftime("%d %b %Y")})</span>' if ends <= _add_months(today, GYM_ENDING_MONTHS) else ""
        return f"Gym: {img}{contract['gym_name']}{soon}"

    def _gym_clash(self) -> str | None:
        """The gym both chosen fighters have an active contract with, or None (end dates don't matter)."""
        red_id, blue_id = self.red.currentData(), self.blue.currentData()
        if red_id is None or blue_id is None:
            return None
        red, blue = self.api.get_active_contract(red_id), self.api.get_active_contract(blue_id)
        if red and blue and red["gym_id"] == blue["gym_id"]:
            return red["gym_name"]
        return None

    def _update_gym_note(self, *_args) -> None:
        """Under the pickers: same gym (an error with GYM_POLICY on), a rematch, then any medical suspension: red
        when the chosen date is too soon, grey when no date is chosen yet, nothing once the date is clear of it.
        Then enables or disables the schedule button: off for a red line (gym under GYM_POLICY, suspension)."""
        lines, blockers = [], []
        gym = self._gym_clash()
        if gym is not None and GYM_POLICY:
            lines.append(f'<span style="color:{GYM_CLASH_COLOUR};">Both fighters are under contract with '
                         f"{gym}, so they can't be booked against each other.</span>")
            blockers.append(f"Both fighters are under contract with {gym} (GYM_POLICY).")
        elif gym is not None:
            lines.append(f'<span style="color:#888;">Both fighters are under contract with {gym}.</span>')
        lines += self._rematch_lines()
        chosen = self.bout_date.currentData()
        for combo in (self.red, self.blue):
            fighter_id = combo.currentData()
            suspension = self.api.get_medical_suspension(fighter_id) if fighter_id is not None else None
            if suspension is None or (chosen is not None and chosen >= suspension["cleared_on"]):
                continue
            cleared = date.fromisoformat(suspension["cleared_on"]).strftime("%d %b %Y")
            lost = date.fromisoformat(suspension["bout_date"]).strftime("%d %b %Y")
            colour = GYM_CLASH_COLOUR if chosen is not None else "#888"
            lines.append(f'<span style="color:{colour};">{combo.currentText()} is on a medical suspension '
                         f"(lost by {suspension['method']} on {lost}): no bout before {cleared}.</span>")
            if chosen is not None:
                blockers.append(f"{combo.currentText()} is on a medical suspension until {cleared}.")
        self.gym_note.setText("<br>".join(lines))
        self.schedule_button.setEnabled(not blockers)
        self.schedule_button.setToolTip("\n".join(blockers))

    def _rematch_lines(self) -> list[str]:
        """'Rematch: this would be fight II', then one line per earlier meeting (date and result, or 'booked'),
        when the two corners have met before; [] otherwise."""
        red_id, blue_id = self.red.currentData(), self.blue.currentData()
        if red_id is None or blue_id is None or red_id == blue_id:
            return []
        meetings = self.api.get_head_to_head(red_id, blue_id, self._editing["bout_id"] if self._editing else None)
        if not meetings:
            return []
        names = {red_id: self.red.currentText(), blue_id: self.blue.currentText()}
        style = f'<span style="color:{REMATCH_COLOUR};">'
        lines = [f"{style}Rematch: these two have met before, so this would be fight "
                 f"{roman(len(meetings) + 1)}.</span>"]
        for n, m in enumerate(meetings, start=1):
            when = date.fromisoformat(m["bout_date"]).strftime("%d %b %Y")
            lines.append(f"{style}&nbsp;&nbsp;{roman(n)}: {when}, {self._meeting_result(m, names)}</span>")
        return lines

    @staticmethod
    def _meeting_result(meeting: dict, names: dict[int, str]) -> str:
        """'Perez won by MD', 'Perez won by TKO in round 5', 'draw (SD)', 'no result recorded' or 'booked'."""
        if meeting["status"] != "completed":
            return "booked (no result yet)"
        if meeting["method"] is None:
            return "no result recorded"
        if meeting["winner_fighter_id"] is None:
            return f"draw ({meeting['draw_type']})" if meeting["draw_type"] else meeting["method"].lower()
        text = f"{names.get(meeting['winner_fighter_id'], '?')} won by {meeting['method']}"
        if meeting["method"] in ("KO", "TKO", "RTD", "DQ") and meeting["end_round"]:
            text += f" in round {meeting['end_round']}"
        return text

    def _update_championship(self) -> None:
        class_id = self.weight_class.currentData()
        if class_id is None:
            allowed, reason = False, "Select a weight class first."
        else:
            status = self.api.get_championship_status(class_id, self.red.currentData(), self.blue.currentData(),
                                                      self._editing["bout_id"] if self._editing else None)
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

    def _swap_corners(self) -> None:
        red_id, blue_id = self.red.currentData(), self.blue.currentData()
        self._fill_corner(self.red, blue_id, red_id)
        self._fill_corner(self.blue, red_id, blue_id)
        self._on_corner_changed()

    def _on_clear(self) -> None:
        if self._editing is not None:
            self._end_edit(f"Discarded the changes to bout #{self._editing['bout_id']}.")
        else:
            self._reset_form()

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

        gym = self._gym_clash()
        if GYM_POLICY and gym is not None:
            QMessageBox.warning(self, "Cannot schedule bout",
                                f"Both fighters are under contract with {gym}, and two fighters from the same gym "
                                f"can't be booked against each other (GYM_POLICY).")
            return

        if self._editing is not None:
            self._save_edit(class_id, red_id, blue_id, date.fromisoformat(date_iso))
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

    # ------------------------------------------------------------------ #
    # Editing a scheduled bout
    # ------------------------------------------------------------------ #
    def _start_edit(self) -> None:
        """Load the selected 'scheduled' bout into the form; the form now edits it."""
        selected = self._selected_bout()
        if selected is None or selected[1] != "scheduled":
            return
        bout = next(b for b in self._bouts if b["bout_id"] == selected[0])
        self._editing = bout
        self.form_box.setTitle(f"Edit bout #{bout['bout_id']}")
        self.schedule_button.setText(SAVE_LABEL)
        self.clear_button.setText(DISCARD_LABEL)
        self.championship.setChecked(False)
        self.weight_class.setCurrentIndex(self.weight_class.findData(bout["weight_class_id"]))
        self.weight_class.setEnabled(False)                  # the division can't change
        day = date.fromisoformat(bout["bout_date"])
        if self.bout_date.findData(day.isoformat()) < 0:     # further out than the list reaches
            self.bout_date.addItem(self._date_text(day), day.isoformat())
        self.bout_date.setCurrentIndex(self.bout_date.findData(day.isoformat()))
        self._fill_corner(self.red, bout["red_fighter_id"], bout["blue_fighter_id"])
        self._fill_corner(self.blue, bout["blue_fighter_id"], bout["red_fighter_id"])
        self.rounds.setCurrentIndex(self.rounds.findData(bout["scheduled_rounds"]))
        self._on_corner_changed()                            # stats, gym note, title rules for this pair
        if bout["is_championship"]:
            self.championship.setChecked(True)
            self._rounds_before_title = None                 # unticking keeps 12 rounds rather than guessing
        self.message_label.setText(f"Editing bout #{bout['bout_id']}: change what you need, then {SAVE_LABEL}.")

    def _save_edit(self, class_id: int, red_id: int, blue_id: int, bout_date: date) -> None:
        old = self._editing
        bout = NewBout(class_id, red_id, blue_id, bout_date, self.rounds.currentData(), self.championship.isChecked())
        names = {f["fighter_id"]: self._display_name(f) for f in self._eligible}
        names.setdefault(old["red_fighter_id"], old["red_name"])
        names.setdefault(old["blue_fighter_id"], old["blue_name"])

        def day(iso: str) -> str:
            return date.fromisoformat(iso).strftime("%d %b %Y")

        changes = [
            (label, before, after) for label, before, after in (
                ("Red corner", names[old["red_fighter_id"]], names[red_id]),
                ("Blue corner", names[old["blue_fighter_id"]], names[blue_id]),
                ("Date", day(old["bout_date"]), day(bout_date.isoformat())),
                ("Rounds", str(old["scheduled_rounds"]), str(bout.scheduled_rounds)),
                ("Championship", "Yes" if old["is_championship"] else "No", "Yes" if bout.is_championship else "No"),
            ) if before != after
        ]
        if not changes:
            self.message_label.setText(f"Nothing has changed on bout #{old['bout_id']}.")
            return
        detail = "\n".join(f"{label}: {before} -> {after}" for label, before, after in changes)
        if not confirm_warning(self, "Save changes?", f"Save these changes to bout #{old['bout_id']}?", detail,
                               confirm_label=SAVE_LABEL, cancel_label="Keep editing"):
            return
        try:
            self.api.update_bout(old["bout_id"], bout)
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot save changes", str(exc))
            return
        self._end_edit(f"Saved bout #{old['bout_id']}: " + "; ".join(f"{l} {b} -> {a}" for l, b, a in changes) + ".")

    def _end_edit(self, message: str) -> None:
        """Back to scheduling new bouts."""
        self._editing = None
        self.form_box.setTitle(NEW_TITLE)
        self.schedule_button.setText(SCHEDULE_LABEL)
        self.clear_button.setText(CLEAR_LABEL)
        self.weight_class.setEnabled(True)
        is_open, _ = self.api.get_scheduling_status()
        self._load_dates(is_open)                            # drops a far-off date added for the edit
        self._reset_form()
        self._reload_bouts()
        self.message_label.setText(message)

    def _reset_corners(self) -> None:
        """After scheduling, keep the division/date for the next bout but clear the fighters."""
        self.championship.setChecked(False)
        self._on_weight_class_changed()

    # ------------------------------------------------------------------ #
    # Pending bouts table
    # ------------------------------------------------------------------ #
    def _reload_bouts(self) -> None:
        """Re-read the bouts not yet completed, refresh the filter choices (keeping the picks) and show them."""
        self._bouts = self.api.get_pending_bouts()
        for combo in self._filters():
            combo.blockSignals(True)
        self._refill(self.division_filter, "All",
                     [(wc["name"], wc["weight_class_id"]) for wc in self.api.get_weight_classes()])
        dates = sorted({b["bout_date"] for b in self._bouts})
        self._refill(self.date_filter, "All", [(date.fromisoformat(d).strftime("%d %b %Y"), d) for d in dates])
        present = {b["status"] for b in self._bouts}
        self._refill(self.status_filter, "All", [(s.capitalize(), s) for s in STATUS_ORDER if s in present])
        for combo in self._filters():
            combo.blockSignals(False)
        self._show_bouts()

    @staticmethod
    def _refill(combo: QComboBox, all_label: str, choices: list[tuple[str, object]]) -> None:
        """'All' first, then the choices; keeps the current pick if it is still offered, else back to 'All'."""
        keep = combo.currentData()
        combo.clear()
        combo.addItem(all_label, None)
        for text, data in choices:
            combo.addItem(text, data)
        index = combo.findData(keep) if keep is not None else 0
        combo.setCurrentIndex(index if index >= 0 else 0)
        view = combo.view()           # the drop-down list is never narrower than its longest item
        view.setMinimumWidth(view.sizeHintForColumn(0) + 2 * view.frameWidth())

    def _filters(self) -> tuple[QComboBox, ...]:
        return (self.division_filter, self.date_filter, self.title_filter, self.status_filter)

    def _reset_filters(self) -> None:
        for combo in self._filters():
            combo.blockSignals(True)
            combo.setCurrentIndex(0)
            combo.blockSignals(False)
        self._show_bouts()

    def _matches(self, bout: dict) -> bool:
        division, day = self.division_filter.currentData(), self.date_filter.currentData()
        title, status = self.title_filter.currentData(), self.status_filter.currentData()
        return ((division is None or bout["weight_class_id"] == division)
                and (day is None or bout["bout_date"] == day)
                and (title is None or bool(bout["is_championship"]) == title)
                and (status is None or bout["status"] == status))

    def _show_bouts(self, *_args) -> None:
        """Fill the table with the bouts that pass every filter (soonest first)."""
        bouts = [b for b in self._bouts if self._matches(b)]
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        self.table.setRowCount(len(bouts))
        for r, b in enumerate(bouts):
            cells = [
                date.fromisoformat(b["bout_date"]).strftime("%d %b %Y"),
                b["weight_class"],
                b["red_name"],
                b["blue_name"],
                str(b["scheduled_rounds"]),
                "Yes" if b["is_championship"] else "",
                b["status"].capitalize(),
            ]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if col in (DATE_COL, 4, TITLE_COL, STATUS_COL):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if col == DATE_COL:
                    item.setData(Qt.ItemDataRole.UserRole, b["bout_id"])
                    item.setData(STATUS_ROLE, b["status"])
                self.table.setItem(r, col, item)
        self.table.blockSignals(False)
        self.column_filters.fit_columns()
        total = len(self._bouts)
        if len(bouts) == total:
            self.count_label.setText(f"{total} bout(s) not yet completed")
        else:
            self.count_label.setText(f"Showing {len(bouts)} of {total} bout(s)")
        self._on_bout_selected()

    def _selected_bout(self) -> tuple[int, str] | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        item = self.table.item(rows[0].row(), 0)
        return item.data(Qt.ItemDataRole.UserRole), item.data(STATUS_ROLE)

    def _on_bout_selected(self) -> None:
        selected = self._selected_bout()
        scheduled = selected is not None and selected[1] == "scheduled"
        self.cancel_bout_button.setEnabled(scheduled)
        self.edit_bout_button.setEnabled(scheduled and self.form_widget.isEnabled())   # editing follows the Mon/Fri rule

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
        if self._editing is not None and self._editing["bout_id"] == bout_id:
            self._end_edit("")
        self._reload_bouts()
        self._update_championship()   # a cancelled title bout frees the division again
        self.message_label.setText(f"Cancelled bout #{bout_id}.")


def _add_months(day: date, months: int) -> date:
    """The same day `months` calendar months later (clamped to the month's last day)."""
    month_index = day.month - 1 + months
    year, month = day.year + month_index // 12, month_index % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))
