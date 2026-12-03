from __future__ import annotations

from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableWidget

def make_table(headers: list[str], stretch_column: int) -> QTableWidget:
    """ A read-only, single-row-selection table that fills the available width """
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.verticalHeader().setVisible(False)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    table.horizontalHeader().setSectionResizeMode(stretch_column, QHeaderView.ResizeMode.Stretch)
    
    return table

def record_text(wins: int | None, ko_wins: int | None, losses: int | None, draws: int | None) -> str:
    """ Boxing-style record with knockouts, e.g. '12-1 (9 KO)' or '30-0-1 (17 KO)''"""
    return f"{wins or 0}-{losses or 0}{f'-{draws or 0}' if draws is not None else ''} ({ko_wins or 0} KO)"
