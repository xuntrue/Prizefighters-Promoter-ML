from __future__ import annotations

from PySide6.QtWidgets import QMainWindow, QTabWidget

from api.PrizeFighterAPI import PrizefighterAPI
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
        self.tabs.addTab(SettingsTab(api), "Settings")
        self.tabs.currentChanged.connect(self._on_tab_changed)

    def _on_tab_changed(self, index: int) -> None:
        """ Let a tab reload shared state (e.g. the in-game date) when it is shown """
        refresh = getattr(self.tabs.widget(index), "refresh", None)
        if callable(refresh):
            refresh()
