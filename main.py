from PySide6.QtWidgets import QApplication, QMessageBox

import logging
import sys

from analysis.run_analysis import run_analysis
from api.PrizeFighterAPI import PrizefighterAPI
from ui.main_window import MainWindow

def run_application() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    app = QApplication(sys.argv)

    try:
        api = PrizefighterAPI()
    except Exception as exc:  # e.g. file missing or malformed
        QMessageBox.critical(None, "Startup error", str(exc))
        return 1

    window = MainWindow(api)
    window.show()

    return app.exec()

if __name__ == "__main__":
    # Pick one, comment out the other

    # the tracker (record data)
    sys.exit(run_application())

    # print the analysis to the terminal 
    #sys.exit(run_analysis())       

    #arr = [14, 15, 19, 24, 30, 37, 42, 46, 47, 48]