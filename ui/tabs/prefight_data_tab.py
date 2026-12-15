from __future__ import annotations

from datetime import date, timedelta

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from api.PrizeFighterAPI import (
    ATTRIBUTE_STEP,
    CAREER_STAT_FIELDS,
    MAX_ATTRIBUTE,
    MIN_ATTRIBUTE,
    PHYSICAL_ATTRIBUTE_FIELDS,
    PUNCH_ATTRIBUTE_FIELDS,
    Attributes,
    FighterProfile,
    ProfileBaseline,
    format_age,
    AttributesBaseline,
    attribute_field,
    MAX_LEVEL,
    MAX_TRAIT_LEVEL,
    MAX_TRAIT_XP,
    MIN_LEVEL,
    MIN_TRAIT_LEVEL,
    MIN_TRAIT_XP,
    MIN_XP,
    SIGNATURE_TRAIT_GROUPS,
    TENDENCY_MAX,
    TENDENCY_MIN,
    TENDENCY_PAIRS,
    CareerStatistics,
    PrefightBaseline,
    PrefightSheet,
    PrizefighterAPI,
    SignatureTrait,
    Skills,
    SkillsBaseline,
    Tendencies,
    TendencyBaseline,
    max_xp_for_level,
    xp_bar_length,
)

SECTIONS = ("Profile", "Attributes", "Skills", "Tendencies", "Career statistics")
CAREER_SECTION = "Career statistics"
TENDENCY_SECTION = "Tendencies"
SKILLS_SECTION = "Skills"
ATTRIBUTES_SECTION = "Attributes"
PROFILE_SECTION = "Profile"
NO_TRAIT = "(none)"
SAVE_HINT = "Save is available once none of the indicators is red."
FRIDAY = 4  # date.weekday()
CARD_PLACES = {"MAIN": "Main", "COMAIN": "Co-main", "UNDERCARD": "Undercard", "PRELIMINARY": "Prelim"}
RED_COLOUR, BLUE_COLOUR = "#d32f2f", "#1976d2"

# Profile colours: record numbers (wins, losses, draws; KOs stay the default colour), debut, champion.
WINS_COLOUR, LOSSES_COLOUR, DRAWS_COLOUR = "#2e7d32", "#d32f2f", "#1976d2"
DEBUT_COLOUR, CHAMPION_COLOUR = "#29b6f6", "#c9a227"

STATE_COLOURS = {"red": "#d32f2f", "amber": "#f9a825", "green": "#2e7d32"}
# Attribute bar colours: (lowest value of the band, colour). Below 4.0 red, then amber, green, and
# dark green only for a perfect 10.0.
ATTRIBUTE_BANDS = ((10.0, "#1b5e20"), (7.5, "#43a047"), (4.0, "#f9a825"), (MIN_ATTRIBUTE, "#d32f2f"))

STATE_TIPS = {
    "red": "Not filled in yet, or not allowed",
    "amber": "Loaded and unchanged: nothing to save",
    "green": "Changed and valid: will be saved",
}


class StatusIndicator(QWidget):
    """A coloured dot with a caption: red / amber / green."""

    def __init__(self, caption: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.dot = QLabel()
        self.dot.setFixedSize(14, 14)
        self.caption = QLabel(caption)
        layout.addWidget(self.dot)
        layout.addWidget(self.caption)
        self.state = "red"
        self.set_state("red")

    def set_state(self, state: str, reason: str = "") -> None:
        self.state = state
        self.dot.setStyleSheet(
            f"background-color: {STATE_COLOURS[state]}; border: 1px solid #555; border-radius: 7px;"
        )
        tip = f"{self.caption.text()}: {STATE_TIPS[state]}"
        self.setToolTip(f"{tip}\n{reason}" if reason else tip)


def _short_date(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d %b %Y")


class TendencyRow:
    """One tendency on the form: QSpinBox, label A, QSlider, label B (0 = all A, 100 = all B).

    The spin box is there for exact values; it and the slider always show the same number.
    `on_change` is called once per change, whichever of the two was used.
    """

    def __init__(self, label_a: str, label_b: str, on_change) -> None:
        self._on_change = on_change
        self.spin = QSpinBox()
        self.spin.setRange(TENDENCY_MIN, TENDENCY_MAX)
        self.label_a = QLabel(label_a)
        self.label_a.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(TENDENCY_MIN, TENDENCY_MAX)
        self.slider.setPageStep(10)
        self.slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.slider.setTickInterval(10)
        self.slider.setToolTip(f"{TENDENCY_MIN} = all {label_a}, {TENDENCY_MAX} = all {label_b}")
        self.label_b = QLabel(label_b)
        self.spin.valueChanged.connect(self._from_spin)
        self.slider.valueChanged.connect(self._from_slider)

    def _from_spin(self, value: int) -> None:
        self.slider.blockSignals(True)
        self.slider.setValue(value)
        self.slider.blockSignals(False)
        self._on_change()

    def _from_slider(self, value: int) -> None:
        self.spin.blockSignals(True)
        self.spin.setValue(value)
        self.spin.blockSignals(False)
        self._on_change()

    def value(self) -> int:
        return self.spin.value()

    def set_value(self, value: int) -> None:
        """Set both widgets without reporting a change (used when loading)."""
        for widget in (self.spin, self.slider):
            widget.blockSignals(True)
            widget.setValue(value)
            widget.blockSignals(False)


def record_html(profile: FighterProfile) -> str:
    """'12-3-1, 9 KO' with wins green, losses red, draws blue (draws only if any); 'debut' for 0-0-0."""
    if profile.is_debut:
        return f'<span style="color:{DEBUT_COLOUR}">debut</span>'
    text = (f'<span style="color:{WINS_COLOUR}">{profile.wins}</span>-'
            f'<span style="color:{LOSSES_COLOUR}">{profile.losses}</span>')
    if profile.draws:
        text += f'-<span style="color:{DRAWS_COLOUR}">{profile.draws}</span>'
    return text + f", {profile.ko_wins} KO"


def rank_html(profile: FighterProfile) -> str:
    """'CHAMPION' in gold, '#3', or '-' when not ranked."""
    if profile.is_champion:
        return f'<span style="color:{CHAMPION_COLOUR}">CHAMPION</span>'
    return f"#{profile.rank}" if profile.rank is not None else "-"


class ProfileView(QWidget):
    """The tale of the tape for one fighter: record, weight, reach, age, rank. Read-only.

    Weight and reach are DISABLED spin boxes rather than labels: they can be changed, just not here
    (in Edit Fighters). The other rows are labels because nobody edits them directly.
    """

    ROWS = ("Record", "Weight", "Reach", "Age", "Rank")
    SPIN_ROWS = {"Weight": " lbs", "Reach": " in"}          # row -> unit suffix

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setColumnStretch(2, 1)
        grid.setVerticalSpacing(10)
        self.values: dict[str, QLabel] = {}
        self.spins: dict[str, QSpinBox] = {}
        for row, name in enumerate(self.ROWS):
            caption = QLabel(name)
            caption.setStyleSheet("color: #666; font-size: 11pt;")
            grid.addWidget(caption, row, 0)
            if name in self.SPIN_ROWS:
                spin = QSpinBox()
                spin.setRange(0, 999)                       # wide: show whatever is stored, never clamp it
                spin.setSuffix(self.SPIN_ROWS[name])
                spin.setEnabled(False)
                spin.setToolTip("Change this in the Edit Fighters tab.")
                spin.setStyleSheet("font-size: 13pt;")
                spin.setMinimumWidth(110)
                grid.addWidget(spin, row, 1)
                self.spins[name] = spin
            else:
                value = QLabel("")
                value.setTextFormat(Qt.TextFormat.RichText)
                value.setStyleSheet("font-size: 15pt; font-weight: bold;")
                grid.addWidget(value, row, 1, 1, 2)
                self.values[name] = value
        self.source = QLabel("")                     # where the rank came from
        self.source.setStyleSheet("color: #666;")
        self.source.setWordWrap(True)
        grid.addWidget(self.source, len(self.ROWS), 1, 1, 2)

    def show_profile(self, profile: FighterProfile | None, source: str = "") -> None:
        texts = dict.fromkeys(self.values, "")
        if profile is not None:
            texts = {
                "Record": record_html(profile),
                "Age": format_age(profile.age_months),
                "Rank": rank_html(profile),
            }
        for name, label in self.values.items():
            label.setText(texts[name])
        numbers = {"Weight": profile.weight_lbs, "Reach": profile.reach_in} if profile else {"Weight": 0, "Reach": 0}
        for name, spin in self.spins.items():
            spin.setValue(numbers[name])
            spin.setSpecialValueText("" if profile else " ")   # no bout: show blank instead of "0 lbs"
        self.source.setText(source if profile is not None else "")


class TickBar(QWidget):
    """A filled bar with a tick at every tenth and a centred caption, painted by hand
    (QProgressBar has no ticks). Subclasses choose the fill colour and the caption."""

    TICKS = 10
    TRACK, EDGE = "#e6e6e6", "#8a8a8a"
    LIGHT_TEXT_FILLS: tuple[str, ...] = ()     # fills dark enough to need white text

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.value, self.maximum = 0, 1
        self.setMinimumSize(140, 22)

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt's name
        return QSize(220, 22)

    def fill_colour(self) -> str:
        raise NotImplementedError

    def text(self) -> str:
        raise NotImplementedError

    def setEnabled(self, enabled: bool) -> None:  # noqa: N802 - Qt's name; repaint greyed out
        super().setEnabled(enabled)
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt's name
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        bar = self.rect().adjusted(1, 1, -2, -2)
        enabled = self.isEnabled()
        painter.setPen(QPen(QColor(self.EDGE)))
        painter.setBrush(QColor(self.TRACK))
        painter.drawRoundedRect(bar, 4, 4)
        fill = self.fill_colour()
        filled = round(bar.width() * min(self.value, self.maximum) / self.maximum)
        if filled > 0 and enabled:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(fill))
            painter.drawRoundedRect(QRect(bar.left(), bar.top(), filled, bar.height()), 4, 4)
        painter.setPen(QPen(QColor(self.EDGE), 1))
        for i in range(1, self.TICKS):                   # short ticks on the edges, clear of the caption
            x = bar.left() + round(bar.width() * i / self.TICKS)
            painter.drawLine(x, bar.top(), x, bar.top() + 3)
            painter.drawLine(x, bar.bottom() - 3, x, bar.bottom())
        if not enabled:
            text_colour = "#9a9a9a"
        elif fill in self.LIGHT_TEXT_FILLS and self.value / self.maximum > 0.55:   # the caption sits on the fill
            text_colour = "#ffffff"
        else:
            text_colour = "#202020"
        painter.setPen(QColor(text_colour))
        painter.drawText(bar, Qt.AlignmentFlag.AlignCenter, self.text() if enabled else "")
        painter.end()


class XpBar(TickBar):
    """XP progress within a level, e.g. 340 / 400. Gold when full at the top level."""

    FILL, FULL = "#1976d2", "#f9a825"

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.maxed = False

    def set_progress(self, value: int, maximum: int, maxed: bool = False) -> None:
        """Show value / maximum; `maxed` = top level reached (the bar stays full)."""
        self.value, self.maximum, self.maxed = value, max(maximum, 1), maxed
        self.setToolTip(f"{self.text()} XP" + ("  (top level: the bar stays full)" if maxed else ""))
        self.update()

    def fill_colour(self) -> str:
        return self.FULL if self.maxed else self.FILL

    def text(self) -> str:
        return f"{self.value} / {self.maximum}"


def attribute_colour(value: float) -> str:
    """The bar colour for an attribute value (see ATTRIBUTE_BANDS)."""
    return next(colour for lowest, colour in ATTRIBUTE_BANDS if value >= lowest)


class AttributeBar(TickBar):
    """An attribute from 0.5 to 10.0, a tick at every 1.0, coloured red / amber / green / dark green."""


    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.maximum = MAX_ATTRIBUTE
        self.set_value(MIN_ATTRIBUTE)

    def set_value(self, value: float) -> None:
        self.value = value
        self.setToolTip(f"{value:.1f} / {MAX_ATTRIBUTE:.1f}")
        self.update()

    def fill_colour(self) -> str:
        return attribute_colour(self.value)

    def text(self) -> str:
        return ""                                    # the value is in the spin box right beside the bar


class AttributesForm(QWidget):
    """The five physical attributes, a gap, then the six punches: label | spin box | coloured bar.

    The spin boxes move in steps of 0.5; a typed value is snapped to the nearest 0.5 when editing
    finishes. `on_change` is called once per change.
    """

    def __init__(self, on_change, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._on_change = on_change
        self.spins: dict[str, QDoubleSpinBox] = {}
        self.bars: dict[str, AttributeBar] = {}
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setColumnStretch(2, 1)
        row = 0
        for group in (PHYSICAL_ATTRIBUTE_FIELDS, PUNCH_ATTRIBUTE_FIELDS):
            if row:                                  # the spacer between the two groups
                grid.setRowMinimumHeight(row, 14)
                row += 1
            for label in group:
                name = attribute_field(label)
                spin = QDoubleSpinBox()
                spin.setRange(MIN_ATTRIBUTE, MAX_ATTRIBUTE)
                spin.setSingleStep(ATTRIBUTE_STEP)
                spin.setDecimals(1)
                spin.setKeyboardTracking(False)      # typed values arrive when editing finishes
                spin.valueChanged.connect(lambda value, n=name: self._changed(n, value))
                bar = AttributeBar()
                grid.addWidget(QLabel(label), row, 0)
                grid.addWidget(spin, row, 1)
                grid.addWidget(bar, row, 2)
                self.spins[name], self.bars[name] = spin, bar
                row += 1

    def _changed(self, name: str, value: float) -> None:
        snapped = round(value / ATTRIBUTE_STEP) * ATTRIBUTE_STEP
        if snapped != value:                         # e.g. 7.3 typed -> 7.5
            spin = self.spins[name]
            spin.blockSignals(True)
            spin.setValue(snapped)
            spin.blockSignals(False)
        self.bars[name].set_value(snapped)
        self._on_change()

    def values(self) -> Attributes:
        return Attributes(**{name: spin.value() for name, spin in self.spins.items()})

    def set_values(self, values: Attributes) -> None:
        """Show a snapshot without reporting a change (used when loading)."""
        for name, spin in self.spins.items():
            spin.blockSignals(True)
            spin.setValue(getattr(values, name))
            spin.blockSignals(False)
            self.bars[name].set_value(getattr(values, name))


class SkillsForm(QWidget):
    """Experience level + XP, and the four signature-trait groups, each with its own level, XP and bar.

    Rules shown by the form (the API checks them again):
    * XP runs 0 .. max_xp_for_level(level); at level 10 it is fixed at 1000 (the spin box is disabled);
    * a trait group is only enabled when the previous group has a trait; clearing a group clears the
      groups after it;
    * a trait's XP runs 0-10; at trait level 5 it is fixed at 10.
    `on_change` is called once per user change.
    """

    def __init__(self, on_change, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._on_change = on_change
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        experience = QGridLayout()
        experience.setColumnStretch(4, 1)
        self.level_spin = QSpinBox()
        self.level_spin.setRange(MIN_LEVEL, MAX_LEVEL)
        self.xp_spin = QSpinBox()
        self.xp_bar = XpBar()
        experience.addWidget(QLabel("Level"), 0, 0)
        experience.addWidget(self.level_spin, 0, 1)
        experience.addWidget(QLabel("XP"), 0, 2)
        experience.addWidget(self.xp_spin, 0, 3)
        experience.addWidget(self.xp_bar, 0, 4)
        layout.addLayout(experience)

        caption = QLabel("Signature traits")
        caption.setStyleSheet("font-weight: bold; margin-top: 10px;")
        layout.addWidget(caption)
        traits = QGridLayout()
        traits.setColumnStretch(6, 1)
        self.trait_combos: list[QComboBox] = []
        self.trait_level_spins: list[QSpinBox] = []
        self.trait_xp_spins: list[QSpinBox] = []
        self.trait_bars: list[XpBar] = []
        for row, (group, names) in enumerate(SIGNATURE_TRAIT_GROUPS.items()):
            combo = QComboBox()
            combo.addItem(NO_TRAIT, None)
            for name in names:
                combo.addItem(name, name)
            level, xp, bar = QSpinBox(), QSpinBox(), XpBar()
            level.setRange(MIN_TRAIT_LEVEL, MAX_TRAIT_LEVEL)
            xp.setRange(MIN_TRAIT_XP, MAX_TRAIT_XP)
            traits.addWidget(QLabel(f"Group {row + 1}"), row, 0)
            traits.addWidget(combo, row, 1)
            traits.addWidget(QLabel("Lv"), row, 2)
            traits.addWidget(level, row, 3)
            traits.addWidget(QLabel("XP"), row, 4)
            traits.addWidget(xp, row, 5)
            traits.addWidget(bar, row, 6)
            combo.currentIndexChanged.connect(lambda _i, n=row: self._trait_chosen(n))
            level.valueChanged.connect(self._user_changed)
            xp.valueChanged.connect(self._user_changed)
            self.trait_combos.append(combo)
            self.trait_level_spins.append(level)
            self.trait_xp_spins.append(xp)
            self.trait_bars.append(bar)
        layout.addLayout(traits)

        self.level_spin.valueChanged.connect(self._user_changed)
        self.xp_spin.valueChanged.connect(self._user_changed)
        self.set_values(Skills())

    # ---- keeping the widgets consistent ----------------------------------
    def _all_spins(self) -> list[QSpinBox]:
        return [self.level_spin, self.xp_spin, *self.trait_level_spins, *self.trait_xp_spins]

    def _apply_rules(self) -> None:
        """Ranges, fixed values at the top levels, enabled groups and the bars. Emits nothing."""
        for spin in self._all_spins():
            spin.blockSignals(True)
        for combo in self.trait_combos:
            combo.blockSignals(True)

        level = self.level_spin.value()
        if level == MAX_LEVEL:
            self.xp_spin.setRange(xp_bar_length(MAX_LEVEL), xp_bar_length(MAX_LEVEL))
        else:
            self.xp_spin.setRange(MIN_XP, max_xp_for_level(level))
        self.xp_spin.setEnabled(level != MAX_LEVEL)
        self.xp_bar.set_progress(self.xp_spin.value(), xp_bar_length(level), maxed=level == MAX_LEVEL)

        previous_has_trait = True
        for combo, level_spin, xp_spin, bar in zip(
            self.trait_combos, self.trait_level_spins, self.trait_xp_spins, self.trait_bars
        ):
            if not previous_has_trait and combo.currentIndex() != 0:
                combo.setCurrentIndex(0)                  # no gaps: clearing a group clears the later ones
            combo.setEnabled(previous_has_trait)
            has_trait = combo.currentData() is not None
            if not has_trait:
                level_spin.setValue(MIN_TRAIT_LEVEL)
                xp_spin.setValue(MIN_TRAIT_XP)
            top = level_spin.value() == MAX_TRAIT_LEVEL
            if top:
                xp_spin.setValue(MAX_TRAIT_XP)
            level_spin.setEnabled(has_trait)
            xp_spin.setEnabled(has_trait and not top)
            bar.setEnabled(has_trait)
            bar.set_progress(xp_spin.value(), MAX_TRAIT_XP, maxed=top)
            previous_has_trait = has_trait

        for spin in self._all_spins():
            spin.blockSignals(False)
        for combo in self.trait_combos:
            combo.blockSignals(False)

    def _trait_chosen(self, _n: int) -> None:
        self._user_changed()

    def _user_changed(self, *_args) -> None:
        self._apply_rules()
        self._on_change()

    # ---- values ------------------------------------------------------------
    def values(self) -> Skills:
        traits = tuple(
            None if combo.currentData() is None else SignatureTrait(combo.currentData(), level.value(), xp.value())
            for combo, level, xp in zip(self.trait_combos, self.trait_level_spins, self.trait_xp_spins)
        )
        return Skills(self.level_spin.value(), self.xp_spin.value(), traits)

    def set_values(self, skills: Skills) -> None:
        """Show a snapshot without reporting a change (used when loading)."""
        for widget in (*self._all_spins(), *self.trait_combos):
            widget.blockSignals(True)
        self.level_spin.setValue(skills.level)
        self._apply_rules()                               # sets the XP range for this level first
        for widget in (*self._all_spins(), *self.trait_combos):
            widget.blockSignals(True)
        self.xp_spin.setValue(skills.xp)
        for combo, level, xp, trait in zip(self.trait_combos, self.trait_level_spins, self.trait_xp_spins, skills.traits):
            combo.setCurrentIndex(0 if trait is None else max(combo.findData(trait.name), 0))
            level.setValue(trait.level if trait else MIN_TRAIT_LEVEL)
            xp.setValue(trait.xp if trait else MIN_TRAIT_XP)
        for widget in (*self._all_spins(), *self.trait_combos):
            widget.blockSignals(False)
        self._apply_rules()


class CornerPanel(QGroupBox):
    """One fighter's data for the selected bout, split over five small tabs."""

    def __init__(self, corner: str, colour: str, parent: QWidget | None = None) -> None:
        super().__init__(f"{corner} corner", parent)
        self.baseline: PrefightBaseline | None = None      # what the career statistics fields were loaded with
        self.career_spins: dict[str, QSpinBox] = {}
        self.tendency_baseline: TendencyBaseline | None = None   # what the tendencies were loaded with
        self.tendency_rows: dict[str, TendencyRow] = {}
        self.skills_baseline: SkillsBaseline | None = None         # what the skills were loaded with
        self.attributes_baseline: AttributesBaseline | None = None # what the attributes were loaded with
        self.profile_baseline: ProfileBaseline | None = None       # the tale of the tape as read
        self._change_callbacks: list = []

        layout = QVBoxLayout(self)
        self.fighter_label = QLabel("No bout selected")
        self.fighter_label.setStyleSheet(f"font-weight: bold; font-size: 13pt; color: {colour};")
        layout.addWidget(self.fighter_label)

        self.sections = QTabWidget()
        self.pages: dict[str, QWidget] = {}
        for name in SECTIONS:
            page = self._build_page(name)
            self.pages[name] = page
            scroll = QScrollArea()               # a section scrolls on a small screen, so the panel can shrink
            scroll.setWidgetResizable(True)      # and the indicators and Save stay in view
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidget(page)
            self.sections.addTab(scroll, name)
        layout.addWidget(self.sections, 1)

    # ---- layout ----------------------------------------------------------
    def _build_page(self, name: str) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        if name == CAREER_SECTION:
            form = QFormLayout()
            for field in CAREER_STAT_FIELDS:
                spin = QSpinBox()
                spin.setRange(0, 2_000_000_000)
                spin.valueChanged.connect(self._changed)
                self.career_spins[field] = spin
                form.addRow(field.replace("_", " ").capitalize(), spin)
            layout.addLayout(form)
            self.career_note = QLabel("")
            self.career_note.setWordWrap(True)
            layout.addWidget(self.career_note)
        elif name == ATTRIBUTES_SECTION:
            self.attributes_form = AttributesForm(self._changed)
            layout.addWidget(self.attributes_form)
            self.attributes_note = QLabel("")
            self.attributes_note.setWordWrap(True)
            layout.addWidget(self.attributes_note)
        elif name == SKILLS_SECTION:
            self.skills_form = SkillsForm(self._changed)
            layout.addWidget(self.skills_form)
            self.skills_note = QLabel("")
            self.skills_note.setWordWrap(True)
            layout.addWidget(self.skills_note)
        elif name == TENDENCY_SECTION:
            layout.addLayout(self._build_tendencies())
            self.tendency_note = QLabel("")
            self.tendency_note.setWordWrap(True)
            layout.addWidget(self.tendency_note)
        elif name == PROFILE_SECTION:
            self.profile_view = ProfileView()
            layout.addWidget(self.profile_view)
            self.profile_note = QLabel("")
            self.profile_note.setWordWrap(True)
            layout.addWidget(self.profile_note)
        layout.addStretch()
        return page

    def _build_tendencies(self) -> QGridLayout:
        """The five whole-bout tendencies, then 'First half' and 'Second half' groups of two.

        One grid for all rows, so the spin boxes, labels and sliders line up in columns.
        """
        grid = QGridLayout()
        grid.setColumnStretch(2, 1)          # the sliders take the spare width
        row, group = 0, ""
        for field, label_a, label_b, row_group in TENDENCY_PAIRS:
            if row_group != group:           # the spacer and caption before each half
                caption = QLabel(row_group)
                caption.setStyleSheet("font-weight: bold; margin-top: 10px;")
                grid.addWidget(caption, row, 0, 1, 4)
                row += 1
                group = row_group
            tendency = TendencyRow(label_a, label_b, self._changed)
            tendency.set_value(getattr(Tendencies(), field))
            grid.addWidget(tendency.spin, row, 0)
            grid.addWidget(tendency.label_a, row, 1)
            grid.addWidget(tendency.slider, row, 2)
            grid.addWidget(tendency.label_b, row, 3)
            self.tendency_rows[field] = tendency
            row += 1
        return grid

    # ---- fighter and career statistics ------------------------------------
    def set_fighter(self, text: str, active: bool) -> None:
        self.fighter_label.setText(text)
        self.sections.setEnabled(active)

    def load_career(self, baseline: PrefightBaseline | None) -> None:
        """Fill the career statistics fields from a baseline (None = no bout selected: zeros)."""
        self.baseline = baseline
        values = baseline.loaded if baseline else CareerStatistics()
        for field, spin in self.career_spins.items():
            spin.blockSignals(True)
            spin.setValue(getattr(values, field))
            spin.blockSignals(False)
        if baseline is None:
            self.career_note.setText("")
        elif baseline.has_recent_record:
            self.career_note.setText(
                f"Loaded from the record of {_short_date(baseline.latest_recorded_on)} (within the last in-game year)."
            )
        elif baseline.latest_recorded_on:
            self.career_note.setText(
                f"The last record ({_short_date(baseline.latest_recorded_on)}) is older than "
                f"an in-game year, so the fields start at 0. Enter the current numbers; they can't go below that record "
                f"(except total fans)."
            )
        else:
            self.career_note.setText("No career statistics yet: the fields start at 0. Enter the current numbers.")

    def career_values(self) -> CareerStatistics:
        return CareerStatistics(**{field: spin.value() for field, spin in self.career_spins.items()})

    def reset_career(self) -> None:
        """Put the career statistics fields back as they were loaded."""
        self.load_career(self.baseline)

    # ---- tendencies --------------------------------------------------------
    def load_tendencies(self, baseline: TendencyBaseline | None) -> None:
        """Fill the tendencies from a baseline (None = no bout selected: all 50) and say where they came from."""
        self.tendency_baseline = baseline
        values = baseline.loaded if baseline else Tendencies()
        for field, tendency in self.tendency_rows.items():
            tendency.set_value(getattr(values, field))
        if baseline is None:
            self.tendency_note.setText("")
        elif baseline.has_recent_record:
            self.tendency_note.setText(
                f"Loaded from the record of {_short_date(baseline.latest_recorded_on)} (within the last in-game year)."
            )
        elif baseline.latest_recorded_on:
            self.tendency_note.setText(
                f"The last record ({_short_date(baseline.latest_recorded_on)}) is older than an in-game year, "
                f"so every tendency starts at 50. Set the fighter's current tendencies."
            )
        else:
            self.tendency_note.setText(
                "No tendencies recorded yet: every tendency starts at 50. Set the fighter's current tendencies."
            )

    def tendency_values(self) -> Tendencies:
        return Tendencies(**{field: tendency.value() for field, tendency in self.tendency_rows.items()})

    def reset_tendencies(self) -> None:
        self.load_tendencies(self.tendency_baseline)

    # ---- skills ------------------------------------------------------------
    def load_skills(self, baseline: SkillsBaseline | None) -> None:
        """Fill the skills from a baseline (None = no bout selected: the minimums) and say where they came from."""
        self.skills_baseline = baseline
        self.skills_form.set_values(baseline.loaded if baseline else Skills())
        if baseline is None:
            self.skills_note.setText("")
        elif baseline.has_recent_record:
            self.skills_note.setText(
                f"Loaded from the record of {_short_date(baseline.latest_recorded_on)} (within the last in-game year)."
            )
        elif baseline.latest_recorded_on:
            self.skills_note.setText(
                f"The last record ({_short_date(baseline.latest_recorded_on)}) is older than an in-game year, so the "
                f"form starts at level 0 with no traits. Enter the fighter's current level, XP and traits."
            )
        else:
            self.skills_note.setText(
                "No skills recorded yet: the form starts at level 0 with no traits. "
                "Enter the fighter's current level, XP and traits."
            )

    def skills_values(self) -> Skills:
        return self.skills_form.values()

    def reset_skills(self) -> None:
        self.load_skills(self.skills_baseline)

    # ---- attributes --------------------------------------------------------
    def load_attributes(self, baseline: AttributesBaseline | None) -> None:
        """Fill the attributes from a baseline (None = no bout selected: all 0.5) and say where they came from."""
        self.attributes_baseline = baseline
        self.attributes_form.set_values(baseline.loaded if baseline else Attributes())
        if baseline is None:
            self.attributes_note.setText("")
        elif baseline.has_recent_record:
            self.attributes_note.setText(
                f"Loaded from the record of {_short_date(baseline.latest_recorded_on)} (within the last in-game year)."
            )
        elif baseline.latest_recorded_on:
            self.attributes_note.setText(
                f"The last record ({_short_date(baseline.latest_recorded_on)}) is older than an in-game year, so every "
                f"attribute starts at {MIN_ATTRIBUTE}. Enter the fighter's current attributes."
            )
        else:
            self.attributes_note.setText(
                f"No attributes recorded yet: every attribute starts at {MIN_ATTRIBUTE}. "
                f"Enter the fighter's current attributes."
            )

    def attributes_values(self) -> Attributes:
        return self.attributes_form.values()

    def reset_attributes(self) -> None:
        self.load_attributes(self.attributes_baseline)

    # ---- profile (read-only) -------------------------------------------------
    def load_profile(self, baseline: ProfileBaseline | None) -> None:
        """Show the tale of the tape (None = no bout selected)."""
        self.profile_baseline = baseline
        self.profile_view.show_profile(baseline.current if baseline else None, baseline.division_label if baseline else "")
        if baseline is None:
            self.profile_note.setText("")
        elif baseline.current is None:
            self.profile_note.setText(" ".join(baseline.problems))
        elif baseline.saved is not None and baseline.saved == baseline.current:
            self.profile_note.setText(f"Read from the database; already saved for this bout on {_short_date(baseline.saved_on)}.")
        else:
            self.profile_note.setText("Read from the database (nothing to enter); saved with the bout's pre-fight data.")

    # ---- all sections --------------------------------------------------------
    def clear(self) -> None:
        """Reset this corner's built sections to what they were loaded with."""
        self.reset_career()
        self.reset_tendencies()
        self.reset_skills()
        self.reset_attributes()

    def on_changed(self, callback) -> None:
        """Call `callback` whenever any field on this panel changes."""
        self._change_callbacks.append(callback)

    def _changed(self, *_args) -> None:
        for callback in self._change_callbacks:
            callback()


class PreFightDataTab(QWidget):
    def __init__(self, api: PrizefighterAPI, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.api = api
        self._bouts: dict[int, dict] = {}
        self._loaded_bout_id: int | None = None     # the bout whose data is on screen

        layout = QVBoxLayout(self)
        layout.addWidget(self._build_navigator())

        panels = QHBoxLayout()
        self.red = CornerPanel("Red", RED_COLOUR)
        self.blue = CornerPanel("Blue", BLUE_COLOUR)
        panels.addWidget(self.red, 1)
        panels.addWidget(self.blue, 1)
        layout.addLayout(panels, 1)

        layout.addWidget(self._build_bottom_panel())

        self.bout_combo.currentIndexChanged.connect(self._on_bout_changed)
        self.previous_button.clicked.connect(lambda: self._step(-1))
        self.next_button.clicked.connect(lambda: self._step(1))
        self.clear_button.clicked.connect(self.clear)
        self.save_button.clicked.connect(self.save)
        self.red.on_changed(self.refresh_indicators)
        self.blue.on_changed(self.refresh_indicators)
        self.refresh()

    # ------------------------------------------------------------------ #
    # Layout
    # ------------------------------------------------------------------ #
    def _build_navigator(self) -> QWidget:
        box = QGroupBox("Bout")
        outer = QVBoxLayout(box)
        self.banner = QLabel("")
        self.banner.setWordWrap(True)
        outer.addWidget(self.banner)

        row = QHBoxLayout()
        self.previous_button = QPushButton("< Previous")
        self.next_button = QPushButton("Next >")
        self.bout_combo = QComboBox()
        self.bout_combo.setPlaceholderText("Select a bout")
        row.addWidget(self.previous_button)
        row.addWidget(self.bout_combo, 1)
        row.addWidget(self.next_button)
        outer.addLayout(row)
        return box

    def _build_bottom_panel(self) -> QWidget:
        box = QGroupBox()
        row = QHBoxLayout(box)

        self.red_indicators: dict[str, StatusIndicator] = {}
        self.blue_indicators: dict[str, StatusIndicator] = {}
        row.addLayout(self._indicator_group("Red corner", RED_COLOUR, self.red_indicators))
        row.addStretch()

        self.clear_button = QPushButton("Clear")
        self.save_button = QPushButton("Save")
        self.save_button.setDefault(True)
        self.save_button.setEnabled(False)
        buttons = QVBoxLayout()
        button_row = QHBoxLayout()
        button_row.addWidget(self.clear_button)
        button_row.addWidget(self.save_button)
        buttons.addLayout(button_row)
        self.status_label = QLabel(SAVE_HINT)
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_label.setWordWrap(True)
        buttons.addWidget(self.status_label)
        row.addLayout(buttons)

        row.addStretch()
        row.addLayout(self._indicator_group("Blue corner", BLUE_COLOUR, self.blue_indicators))
        return box

    @staticmethod
    def _indicator_group(title: str, colour: str, store: dict[str, StatusIndicator]) -> QVBoxLayout:
        group = QVBoxLayout()
        caption = QLabel(title)
        caption.setStyleSheet(f"font-weight: bold; color: {colour};")
        group.addWidget(caption)
        indicators = QHBoxLayout()
        for name in SECTIONS:
            store[name] = StatusIndicator(name)
            indicators.addWidget(store[name])
        group.addLayout(indicators)
        return group

    # ------------------------------------------------------------------ #
    # Navigator (reads the bouts waiting for pre-fight data)
    # ------------------------------------------------------------------ #
    def refresh(self) -> None:
        today = self.api.get_in_game_date()
        fight_night = today + timedelta(days=1)
        # Pre-fight data is recorded only on the Friday before a card: list just tomorrow's evented bouts.
        evented = [b for b in self.api.get_prefight_bouts()   # card by card, in each card's running order
                   if b["bout_date"] == fight_night.isoformat()]
        if evented:
            when = f"Pre-fight data for tomorrow's card ({fight_night.strftime('%A %d %B')})."
        elif today.weekday() == FRIDAY:
            when = "No evented bouts tomorrow, so there is no pre-fight data to record today."
        else:
            when = "Pre-fight data is recorded on the Friday before a card; come back then."
        self.banner.setText(f"In-game date: {today.strftime('%A %d %B %Y')}. {when}")
        self.bout_combo.setPlaceholderText("Select a bout" if evented else "No bouts to prepare today")
        keep = self.bout_combo.currentData()
        self._bouts = {b["bout_id"]: b for b in evented}
        self.bout_combo.blockSignals(True)
        self.bout_combo.clear()
        for b in evented:
            day = date.fromisoformat(b["bout_date"]).strftime("%d %b %Y")
            place = CARD_PLACES.get(b["category"], b["category"].title())
            self.bout_combo.addItem(
                f"{day}  -  {place}: {b['red_name']} vs {b['blue_name']}  "
                f"({b['weight_class']}, {b['scheduled_rounds']} rounds)",
                b["bout_id"],
            )
        self.bout_combo.setCurrentIndex(self.bout_combo.findData(keep) if keep is not None else -1)
        self.bout_combo.blockSignals(False)
        self._on_bout_changed()   # the same bout stays loaded, so edits in progress are kept
        bout = self._current_bout()
        if bout is not None:      # ... but the read-only profiles are re-read (e.g. rankings recorded meanwhile)
            self._load_profiles(bout)
            self.refresh_indicators()

    def _step(self, delta: int) -> None:
        target = self.bout_combo.currentIndex() + delta
        if 0 <= target < self.bout_combo.count():
            self.bout_combo.setCurrentIndex(target)

    def _current_bout(self) -> dict | None:
        return self._bouts.get(self.bout_combo.currentData())

    def _on_bout_changed(self, *_args) -> None:
        bout = self._current_bout()
        bout_id = bout["bout_id"] if bout else None
        if bout_id != self._loaded_bout_id:
            self._load_panels(bout)
        self.previous_button.setEnabled(self.bout_combo.currentIndex() > 0)
        self.next_button.setEnabled(0 <= self.bout_combo.currentIndex() < self.bout_combo.count() - 1)

    def _load_panels(self, bout: dict | None) -> None:
        """Show a bout: each fighter's name and every built section, loaded fresh from the database."""
        self._loaded_bout_id = bout["bout_id"] if bout else None
        self.status_label.setText(SAVE_HINT)   # a message about another bout (or an earlier save) no longer applies
        if bout is None:
            self.red.set_fighter("No bout selected", active=False)
            self.blue.set_fighter("No bout selected", active=False)
            self.red.load_career(None)
            self.blue.load_career(None)
            self.red.load_tendencies(None)
            self.blue.load_tendencies(None)
            self.red.load_skills(None)
            self.blue.load_skills(None)
            self.red.load_attributes(None)
            self.blue.load_attributes(None)
            self.red.load_profile(None)
            self.blue.load_profile(None)
        else:
            self.red.set_fighter(f"{bout['red_name']}  (#{bout['red_fighter_id']})", active=True)
            self.blue.set_fighter(f"{bout['blue_name']}  (#{bout['blue_fighter_id']})", active=True)
            self.red.load_career(self.api.get_prefight_career_baseline(bout["red_fighter_id"]))
            self.blue.load_career(self.api.get_prefight_career_baseline(bout["blue_fighter_id"]))
            self.red.load_tendencies(self.api.get_prefight_tendency_baseline(bout["red_fighter_id"]))
            self.blue.load_tendencies(self.api.get_prefight_tendency_baseline(bout["blue_fighter_id"]))
            self.red.load_skills(self.api.get_prefight_skills_baseline(bout["red_fighter_id"]))
            self.blue.load_skills(self.api.get_prefight_skills_baseline(bout["blue_fighter_id"]))
            self.red.load_attributes(self.api.get_prefight_attributes_baseline(bout["red_fighter_id"]))
            self.blue.load_attributes(self.api.get_prefight_attributes_baseline(bout["blue_fighter_id"]))
            self._load_profiles(bout)
        self.refresh_indicators()

    # ------------------------------------------------------------------ #
    # Indicators, clear and save
    # ------------------------------------------------------------------ #
    def _career_verdict(self, panel: CornerPanel) -> dict:
        if panel.baseline is None:
            return {"state": "red", "reason": "No bout selected."}
        return self.api.evaluate_career_update(panel.baseline, panel.career_values())

    def _tendency_verdict(self, panel: CornerPanel) -> dict:
        if panel.tendency_baseline is None:
            return {"state": "red", "reason": "No bout selected."}
        return self.api.evaluate_tendency_update(panel.tendency_baseline, panel.tendency_values())

    def _skills_verdict(self, panel: CornerPanel) -> dict:
        if panel.skills_baseline is None:
            return {"state": "red", "reason": "No bout selected."}
        return self.api.evaluate_skills_update(panel.skills_baseline, panel.skills_values())

    def _load_profiles(self, bout: dict) -> None:
        """The profiles are read-only, so they can always be re-read (age, record and rank stay current)."""
        self.red.load_profile(self.api.get_prefight_profile_baseline(bout["bout_id"], bout["red_fighter_id"]))
        self.blue.load_profile(self.api.get_prefight_profile_baseline(bout["bout_id"], bout["blue_fighter_id"]))

    def _profile_verdict(self, panel: CornerPanel) -> dict:
        if panel.profile_baseline is None:
            return {"state": "red", "reason": "No bout selected."}
        return self.api.evaluate_profile(panel.profile_baseline)

    def _attributes_verdict(self, panel: CornerPanel) -> dict:
        if panel.attributes_baseline is None:
            return {"state": "red", "reason": "No bout selected."}
        return self.api.evaluate_attributes_update(panel.attributes_baseline, panel.attributes_values())

    def refresh_indicators(self) -> None:
        """Every section follows its API rules (red / amber / green)."""
        verdicts = {
            PROFILE_SECTION: self._profile_verdict,
            ATTRIBUTES_SECTION: self._attributes_verdict,
            SKILLS_SECTION: self._skills_verdict,
            TENDENCY_SECTION: self._tendency_verdict,
            CAREER_SECTION: self._career_verdict,
        }
        for panel, indicators in ((self.red, self.red_indicators), (self.blue, self.blue_indicators)):
            for name, indicator in indicators.items():
                verdict = verdicts[name](panel)
                indicator.set_state(verdict["state"], verdict["reason"])
        self._update_save_enabled()

    def _all_states(self) -> list[str]:
        return [i.state for d in (self.red_indicators, self.blue_indicators) for i in d.values()]

    def _update_save_enabled(self) -> None:
        """Save needs a bout and no red indicator among the ten."""
        self.save_button.setEnabled(self._current_bout() is not None and "red" not in self._all_states())

    def clear(self) -> None:
        """Put the fields back as loaded: the records from the last in-game year, or the starting values."""
        self.red.clear()
        self.blue.clear()
        self.refresh_indicators()
        self.status_label.setText("Reset to the loaded values.")

    def save(self) -> None:
        """Save the bout's pre-fight data for both fighters in one transaction. The API writes the green
        sections, reuses the amber ones and links the bout to the exact rows used (bout_prefight)."""
        bout = self._current_bout()
        if bout is None or "red" in self._all_states():
            return
        panels = {bout["red_fighter_id"]: self.red, bout["blue_fighter_id"]: self.blue}
        sheets = {
            fighter_id: PrefightSheet(
                career=panel.career_values(),
                tendencies=panel.tendency_values(),
                skills=panel.skills_values(),
                attributes=panel.attributes_values(),
            )
            for fighter_id, panel in panels.items()
        }
        try:
            result = self.api.save_bout_prefight(bout["bout_id"], sheets)
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot save", str(exc))
            return
        self._load_panels(bout)   # the saved records are now the loaded ones (amber)
        if not result["changed"]:
            self.status_label.setText("Nothing to save: every section is unchanged and already linked to this bout.")
            return
        names = {bout["red_fighter_id"]: bout["red_name"], bout["blue_fighter_id"]: bout["blue_name"]}
        lines = []
        for fighter_id, outcome in result["fighters"].items():
            written = ", ".join(s.replace("_", " ") for s in outcome["written"]) or "nothing new"
            lines.append(f"{names[fighter_id]}: saved {written}")
        self.status_label.setText("Pre-fight data linked to this bout. " + "; ".join(lines) + ". The rest was reused.")
