from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMainWindow, QMessageBox, QPushButton, QTabWidget, QWidget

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


class MainWindow(QMainWindow):
    def __init__(self, api: PrizefighterAPI) -> None:
        super().__init__()
        self.api = api
        self.setWindowTitle("Prizefighters 2 - Promoter Tracker")
        self.resize(1320, 780)

        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        self.tabs.addTab(AddFightersTab(api), "Add Fighters")
        self.tabs.addTab(EditFightersTab(api), "Edit Fighters")
        self.tabs.addTab(GymsTab(api), "Gyms")
        self.tabs.addTab(ScheduleBoutsTab(api), "Schedule Bouts")
        self.tabs.addTab(CardsTab(api), "Cards")
        self.tabs.addTab(PreFightDataTab(api), "Pre-fight Data")
        self.tabs.addTab(ResultsTab(api), "Results")
        self.tabs.addTab(RankingsTab(api), "Rankings")
        self.tabs.addTab(P4PRankingsTab(api), "P4P Rankings")
        self.settings_tab = SettingsTab(api)
        self.settings_tab.on_date_changed = self.refresh_date   # keep the corner in step with Settings
        self.tabs.addTab(self.settings_tab, "Settings")
        self.tabs.setCornerWidget(self._build_date_corner(), Qt.Corner.TopRightCorner)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.refresh_date()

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
        refresh = getattr(self.tabs.widget(index), "refresh", None)
        if callable(refresh):
            refresh()
        self.refresh_date()                  # work done on that tab may have cleared a blocker
