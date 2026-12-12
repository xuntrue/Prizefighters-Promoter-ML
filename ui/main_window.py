from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QWidget,
)

from api.PrizeFighterAPI import PrizefighterAPI
from ui.dialogs import confirm_warning
from ui.tabs.add_fighters_tab import AddFightersTab
from ui.tabs.cards_tab import CardsTab
from ui.tabs.edit_fighters_tab import EditFightersTab
from ui.tabs.gyms_tab import GymsTab
from ui.tabs.p4p_rankings_tab import P4PRankingsTab
from ui.tabs.prefight_data_tab import PreFightDataTab
from ui.tabs.rankings_tab import RankingsTab
from ui.tabs.results_tab import ResultsTab
from ui.tabs.schedule_bouts_tab import ScheduleBoutsTab
from ui.tabs.settings_tab import SettingsTab


PREFERRED_SIZE = (1320, 780)


class MainWindow(QMainWindow):
    def __init__(self, api: PrizefighterAPI) -> None:
        super().__init__()
        self.api = api
        self.setWindowTitle("Prizefighters 2 - Promoter Tracker")

        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        self.pages: dict[str, QWidget] = {}      # tab name -> the tab itself (each sits in a scroll area)
        self.settings_tab = SettingsTab(api)
        self.settings_tab.on_date_changed = self.refresh_date   # keep the corner in step with Settings
        for page, name in (
            (AddFightersTab(api), "Add Fighters"),
            (EditFightersTab(api), "Edit Fighters"),
            (GymsTab(api), "Gyms"),
            (ScheduleBoutsTab(api), "Schedule Bouts"),
            (CardsTab(api), "Cards"),
            (PreFightDataTab(api), "Pre-fight Data"),
            (ResultsTab(api), "Results"),
            (RankingsTab(api), "Rankings"),
            (P4PRankingsTab(api), "P4P Rankings"),
            (self.settings_tab, "Settings"),
        ):
            self.tabs.addTab(self._scrollable(page), name)
            self.pages[name] = page
        self._fit_to_screen()
        self.tabs.setCornerWidget(self._build_date_corner(), Qt.Corner.TopRightCorner)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.refresh_date()

    # ------------------------------------------------------------------ #
    # Fitting small or scaled screens
    # ------------------------------------------------------------------ #
    @staticmethod
    def _scrollable(page: QWidget) -> QScrollArea:
        """Each tab sits in a scroll area, so the window is never forced to be larger than the screen:
        the biggest tabs (Pre-fight Data, Results) get scroll bars instead on a small or scaled display."""
        area = QScrollArea()
        area.setWidgetResizable(True)            # the tab still grows with the window
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setWidget(page)
        return area

    def _fit_to_screen(self) -> None:
        """Open at the preferred size, or the screen's free area if that is smaller (e.g. 150% scaling)."""
        width, height = PREFERRED_SIZE
        screen = self.screen()
        if screen is not None:
            free = screen.availableGeometry()
            frame = 60                           # room for the title bar and borders
            width, height = min(width, free.width() - 20), min(height, free.height() - frame)
        self.resize(width, height)

    # ------------------------------------------------------------------ #
    # The in-game date, top right: shown on every tab, advanced one step at a time
    # ------------------------------------------------------------------ #
    def _build_date_corner(self) -> QWidget:
        corner = QWidget()
        row = QHBoxLayout(corner)
        row.setContentsMargins(8, 2, 4, 2)
        self.date_label = QLabel("")
        self.date_label.setStyleSheet("font-weight: bold;")
        self.next_day_button = QPushButton("Next day >")
        self.next_day_button.clicked.connect(self.advance_date)
        row.addWidget(self.date_label)
        row.addWidget(self.next_day_button)
        return corner

    def refresh_date(self) -> None:
        """Show today's in-game date, and on the button whether anything must be done before moving on."""
        status = self.api.get_advance_status()
        today = status["today"]
        self.date_label.setText(today.strftime("%a %d %b %Y"))
        self.date_label.setToolTip(status["today_label"])
        blockers = status["blockers"]
        if blockers:
            self.next_day_button.setText(f"Next day ({len(blockers)} to do)")
            self.next_day_button.setToolTip("Before moving on:\n" + "\n".join(
                f"- {b['message']} ({b['tab']} tab)" for b in blockers))
        else:
            self.next_day_button.setText("Next day >")
            self.next_day_button.setToolTip(f"Go to {status['next_label']}")

    def advance_date(self) -> None:
        """Move to the next in-game date; if today's work isn't done, say what is left and offer to go there."""
        status = self.api.get_advance_status()
        blockers = status["blockers"]
        if blockers:
            first = blockers[0]["tab"]
            if confirm_warning(
                self, "Not done yet",
                f"Finish today's work before moving on to {status['next_label'] or 'the next day'}:",
                "\n".join(f"- {b['message']} ({b['tab']} tab)" for b in blockers),
                confirm_label=f"Go to {first}",
            ):
                self._show_tab(first)
            return
        try:
            self.api.advance_in_game_date()
        except ValueError as exc:            # something changed in between: show what the API says
            QMessageBox.warning(self, "Cannot move on", str(exc))
        self.refresh_date()
        self._on_tab_changed(self.tabs.currentIndex())   # the open tab re-reads the date

    def _show_tab(self, name: str) -> None:
        for index in range(self.tabs.count()):
            if self.tabs.tabText(index) == name:
                self.tabs.setCurrentIndex(index)
                return

    def _on_tab_changed(self, index: int) -> None:
        """ Let a tab reload shared state (e.g. the in-game date) when it is shown """
        page = self.pages.get(self.tabs.tabText(index)) if index >= 0 else None
        refresh = getattr(page, "refresh", None)
        if callable(refresh):
            refresh()
        self.refresh_date()                  # work done on that tab may have cleared a blocker
