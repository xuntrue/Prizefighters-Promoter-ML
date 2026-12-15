from __future__ import annotations
from datetime import date

import calendar
import random

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QFont, QIcon, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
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
    age_years_months,
    format_fighter_name,
)

# False: every new fighter signs as a debut fighter (record 0-0-0) and the
# record inputs are hidden. True: the record inputs come back.
ADD_RECORD = False

EMPTY = "\u2014"  # em dash, shown for unfilled preview fields
FLAG_SIZE = QSize(128, 86)
DEFAULT_AGE_FOR_BIRTH_YEAR = 25
RECORD_SPIN_MAX = 999  # UI limit for each record field

def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"

def _format_record(wins: int, ko_wins: int, losses: int, draws: int) -> str:
    """ Boxing-style W-L-D with knockouts, e.g. '12-1-0 (9 KOs)' """
    return f"{wins}-{losses}-{draws} ({_plural(ko_wins, 'KO')})"

class AddFightersTab(QWidget):
    def __init__(self, api: PrizefighterAPI, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.api = api
        self._in_game_date: date = api.get_in_game_date()
        self._country_names: dict[str, str] = {}

        layout = QHBoxLayout(self)
        layout.addWidget(self._build_input_panel(), 1)
        layout.addWidget(self._build_preview_panel(), 1)

        self._connect_signals()
        self.refresh()
        self._reset_form()

    # ------------------------------------------------------------------ #
    # Left side: inputs
    # ------------------------------------------------------------------ #
    def _build_input_panel(self) -> QWidget:
        box = QGroupBox("New fighter")
        outer = QVBoxLayout(box)
        form = QFormLayout()
        outer.addLayout(form)

        self.first_name = QLineEdit()
        self.last_name = QLineEdit()
        self.nickname = QLineEdit()
        self.nickname.setPlaceholderText("Optional")
        self.placement = QComboBox()
        self.placement.addItems(NICKNAME_PLACEMENTS)
        self.hometown = QLineEdit()

        self.country = QComboBox()
        self.country.setPlaceholderText("Select a country")
        for c in self.api.get_countries():
            self._country_names[c["a2"]] = c["name"]
            flag = self.api.get_flag_path(c["a2"])
            icon = QIcon(str(flag)) if flag else QIcon()
            self.country.addItem(icon, f"{c['a2']} - {c['name']}", c["a2"])

        self.birth_month = QComboBox()
        self.birth_month.addItems(list(calendar.month_name)[1:])
        self.birth_day = QSpinBox()
        self.birth_day.setRange(0, 31)
        self.birth_day.setSpecialValueText(EMPTY)  # 0 means "not chosen yet"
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

        form.addRow("First name *", self.first_name)
        form.addRow("Last name *", self.last_name)
        form.addRow("Nickname", self.nickname)
        form.addRow("Nickname placement", self.placement)
        form.addRow("Hometown *", self.hometown)
        form.addRow("Country *", self.country)
        form.addRow("Birthday *", birthday_row)
        form.addRow("Weight *", self.weight)
        form.addRow("Reach *", self.reach)
        form.addRow("Stance *", self.stance)
        form.addRow("Style *", self.style)

        if ADD_RECORD:
            self._build_record_inputs(form)

        buttons = QHBoxLayout()
        self.clear_button = QPushButton("Clear")
        self.sign_button = QPushButton("Sign fighter")
        self.sign_button.setDefault(True)
        buttons.addStretch()
        buttons.addWidget(self.clear_button)
        buttons.addWidget(self.sign_button)
        outer.addLayout(buttons)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        outer.addWidget(self.status_label)
        outer.addStretch()
        return box

    def _build_record_inputs(self, form: QFormLayout) -> None:
        """Professional record: spacer, heading, then a 2x2 grid (only when ADD_RECORD)."""
        self.wins = QSpinBox()
        self.ko_wins = QSpinBox()
        self.losses = QSpinBox()
        self.draws = QSpinBox()
        for spin in self._record_spins():
            spin.setRange(0, RECORD_SPIN_MAX)

        spacer = QWidget()
        spacer.setFixedHeight(12)
        form.addRow(spacer)
        record_heading = QLabel("Professional record")
        record_heading.setStyleSheet("font-weight: bold;")
        form.addRow(record_heading)

        record_grid = QGridLayout()
        record_grid.addWidget(QLabel("Wins"), 0, 0)
        record_grid.addWidget(self.wins, 0, 1)
        record_grid.addWidget(QLabel("KO wins"), 0, 2)
        record_grid.addWidget(self.ko_wins, 0, 3)
        record_grid.addWidget(QLabel("Losses"), 1, 0)
        record_grid.addWidget(self.losses, 1, 1)
        record_grid.addWidget(QLabel("Draws"), 1, 2)
        record_grid.addWidget(self.draws, 1, 3)
        record_grid.setColumnStretch(1, 1)
        record_grid.setColumnStretch(3, 1)
        form.addRow(record_grid)

    def _record_spins(self) -> tuple[QSpinBox, ...]:
        """The record spin boxes, or none when ADD_RECORD is off."""
        if not ADD_RECORD:
            return ()
        return (self.wins, self.ko_wins, self.losses, self.draws)

    def _record(self) -> FighterRecord:
        """The record to sign with: all zeros (a debut fighter) unless ADD_RECORD is on."""
        if not ADD_RECORD:
            return FighterRecord()
        return FighterRecord(
            wins=self.wins.value(),
            ko_wins=self.ko_wins.value(),
            losses=self.losses.value(),
            draws=self.draws.value(),
        )

    # ------------------------------------------------------------------ #
    # Right side: in-game date + preview
    # ------------------------------------------------------------------ #
    def _build_preview_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)

        self.date_label = QLabel()
        layout.addWidget(self.date_label)

        preview_box = QGroupBox("Preview")
        preview_layout = QVBoxLayout(preview_box)

        self.flag_label = QLabel()
        self.flag_label.setFixedSize(FLAG_SIZE)
        self.flag_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview_layout.addWidget(self.flag_label, alignment=Qt.AlignmentFlag.AlignHCenter)

        self.name_label = QLabel(EMPTY)
        name_font = QFont()
        name_font.setPointSize(18)
        name_font.setBold(True)
        self.name_label.setFont(name_font)
        self.name_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.name_label.setWordWrap(True)
        preview_layout.addWidget(self.name_label)

        details = QFormLayout()
        self.origin_label = QLabel(EMPTY)
        self.age_label = QLabel(EMPTY)
        self.class_label = QLabel(EMPTY)
        self.reach_label = QLabel(EMPTY)
        self.stance_label = QLabel(EMPTY)
        self.style_label = QLabel(EMPTY)
        self.record_label = QLabel(EMPTY)
        details.addRow("From", self.origin_label)
        details.addRow("Age", self.age_label)
        details.addRow("Weight class", self.class_label)
        details.addRow("Reach", self.reach_label)
        details.addRow("Stance", self.stance_label)
        details.addRow("Style", self.style_label)
        details.addRow("Record", self.record_label)
        preview_layout.addLayout(details)
        preview_layout.addStretch()

        layout.addWidget(preview_box, 1)
        return panel

    # ------------------------------------------------------------------ #
    # Wiring
    # ------------------------------------------------------------------ #
    def _connect_signals(self) -> None:
        # Keep the day range valid for the chosen month/year before refreshing the preview.
        self.birth_month.currentIndexChanged.connect(self._sync_day_range)
        self.birth_year.valueChanged.connect(self._sync_day_range)
        self.nickname.textChanged.connect(self._sync_placement_enabled)
        if ADD_RECORD:
            self.wins.valueChanged.connect(self._sync_ko_range)

        for line_edit in (self.first_name, self.last_name, self.nickname, self.hometown):
            line_edit.textChanged.connect(self._update_preview)
        for combo in (self.placement, self.country, self.birth_month, self.stance, self.style):
            combo.currentIndexChanged.connect(self._update_preview)
        for spin in (self.birth_day, self.birth_year, self.weight, self.reach,
                     *self._record_spins()):
            spin.valueChanged.connect(self._update_preview)

        self.random_day_button.clicked.connect(self._random_day)
        self.clear_button.clicked.connect(self._reset_form)
        self.sign_button.clicked.connect(self._sign_fighter)

    def refresh(self) -> None:
        """Reload the saved in-game date (called when this tab is shown)."""
        self._in_game_date = self.api.get_in_game_date()
        self.date_label.setText(
            f"In-game date: {self._in_game_date.strftime('%d %B %Y')} (change it in Settings)"
        )
        self._update_preview()

    # ------------------------------------------------------------------ #
    # Behaviour
    # ------------------------------------------------------------------ #
    def _sync_placement_enabled(self) -> None:
        self.placement.setEnabled(bool(self.nickname.text().strip()))

    def _sync_ko_range(self) -> None:
        if ADD_RECORD:
            self.ko_wins.setMaximum(self.wins.value())  # KO wins can never exceed wins

    def _sync_day_range(self) -> None:
        days = calendar.monthrange(self.birth_year.value(), self.birth_month.currentIndex() + 1)[1]
        self.birth_day.setMaximum(days)  # Qt clamps the current value if needed

    def _random_day(self) -> None:
        days = calendar.monthrange(self.birth_year.value(), self.birth_month.currentIndex() + 1)[1]
        self.birth_day.setValue(random.randint(1, days))

    def _birthdate(self) -> date | None:
        if self.birth_day.value() == 0:
            return None
        return date(self.birth_year.value(), self.birth_month.currentIndex() + 1, self.birth_day.value())

    def _reset_form(self) -> None:
        for line_edit in (self.first_name, self.last_name, self.nickname, self.hometown):
            line_edit.clear()
        self.placement.setCurrentIndex(0)
        self.country.setCurrentIndex(-1)
        self.birth_month.setCurrentIndex(0)
        self.birth_year.setValue(self._in_game_date.year - DEFAULT_AGE_FOR_BIRTH_YEAR)
        self.birth_day.setValue(0)
        self.weight.setValue(147)
        self.reach.setValue(69)
        self.stance.setCurrentIndex(0)
        self.style.setCurrentIndex(0)
        for spin in self._record_spins():
            spin.setValue(0)
        self._sync_ko_range()
        self._sync_day_range()
        self._sync_placement_enabled()
        self._update_preview()
        self.first_name.setFocus()

    def _update_preview(self) -> None:
        nickname = self.nickname.text().strip()
        name = format_fighter_name(
            self.first_name.text(),
            self.last_name.text(),
            nickname,
            self.placement.currentText() if nickname else None,
        )
        self.name_label.setText(name or EMPTY)

        code = self.country.currentData()
        country_name = self._country_names.get(code, "") if code else ""
        origin = ", ".join(p for p in (self.hometown.text().strip(), country_name) if p)
        self.origin_label.setText(origin or EMPTY)
        self._show_flag(code)

        birthdate = self._birthdate()
        if birthdate is None:
            self.age_label.setText(EMPTY)
        elif birthdate >= self._in_game_date:
            self.age_label.setText("Birthday is after the in-game date")
        else:
            years, months = age_years_months(birthdate, self._in_game_date)
            self.age_label.setText(f"{_plural(years, 'year')}, {_plural(months, 'month')}")

        weight_class = self.api.get_weight_class_for(self.weight.value())
        if weight_class is None:
            self.class_label.setText(EMPTY)
        elif weight_class["max_weight_lbs"] is None:
            self.class_label.setText(f"{weight_class['name']} (no upper limit)")
        else:
            self.class_label.setText(f"{weight_class['name']} (up to {weight_class['max_weight_lbs']} lbs)")

        self.reach_label.setText(f"{self.reach.value()} in")
        self.stance_label.setText(self.stance.currentText())
        self.style_label.setText(self.style.currentText())
        record = self._record()
        text = _format_record(record.wins, record.ko_wins, record.losses, record.draws)
        if not ADD_RECORD:
            text += " \u2014 debut"
        self.record_label.setText(text)

    def _show_flag(self, code: str | None) -> None:
        pixmap = QPixmap()
        if code:
            path = self.api.get_flag_path(code)
            if path is not None:
                pixmap = QPixmap(str(path))
        if pixmap.isNull():
            self.flag_label.setText("No flag" if code else "")
        else:
            self.flag_label.setPixmap(
                pixmap.scaled(
                    FLAG_SIZE,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )

    def _sign_fighter(self) -> None:
        birthdate = self._birthdate()
        code = self.country.currentData()

        # (widget to focus, label shown to the user, is it missing?)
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
                "Cannot sign fighter",
                "Please fill in:\n\n" + "\n".join(f"\u2022 {label}" for _, label in missing),
            )
            missing[0][0].setFocus()
            return

        nickname = self.nickname.text().strip() or None
        fighter = NewFighter(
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
            record=self._record(),
        )
        try:
            fighter_id = self.api.sign_fighter(fighter)
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot sign fighter", str(exc))
            return

        name = self.name_label.text()
        self._reset_form()
        self.status_label.setText(f"Signed {name} (Fighter #{fighter_id}).")