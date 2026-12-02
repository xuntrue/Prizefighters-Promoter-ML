from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

def _normalise(text: str) -> str:
    """ Compare typed text ignoring case and stray/extra spaces """
    return " ".join(text.split()).casefold()

class TypeToConfirmDialog(QDialog):
    """ Pop-up whose confirm button stays disabled until `expected_text` has been typed """

    def __init__(
        self,
        parent: QWidget,
        title: str,
        message: str,
        expected_text: str,
        prompt: str,
        confirm_label: str,
        placeholder: str = "",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(440)
        self._expected = _normalise(expected_text)

        layout = QVBoxLayout(self)
        text = QLabel(message)
        text.setWordWrap(True)
        layout.addWidget(text)

        shown = QLabel(expected_text)
        shown.setStyleSheet("font-weight: bold; font-size: 14pt;")
        shown.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(shown, alignment=Qt.AlignmentFlag.AlignHCenter)

        layout.addWidget(QLabel(prompt))
        self.text_input = QLineEdit()
        self.text_input.setPlaceholderText(placeholder)
        layout.addWidget(self.text_input)

        buttons = QHBoxLayout()
        buttons.addStretch()
        self.confirm_button = QPushButton(confirm_label)
        self.confirm_button.setEnabled(False)
        self.confirm_button.setAutoDefault(False)
        cancel_button = QPushButton("Cancel")
        cancel_button.setDefault(True)  # pressing Enter cancels rather than confirms
        buttons.addWidget(self.confirm_button)
        buttons.addWidget(cancel_button)
        layout.addLayout(buttons)

        self.text_input.textChanged.connect(
            lambda t: self.confirm_button.setEnabled(_normalise(t) == self._expected)
        )
        self.confirm_button.clicked.connect(self.accept)
        cancel_button.clicked.connect(self.reject)

def confirm_warning(
    parent: QWidget,
    title: str,
    text: str,
    detail: str,
    confirm_label: str = "Confirm",
    cancel_label: str = "Cancel",
) -> bool:
    """ Warning pop-up with explicit buttons; the cancel button is the default """
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Warning)
    box.setWindowTitle(title)
    box.setText(text)
    box.setInformativeText(detail)
    confirm = box.addButton(confirm_label, QMessageBox.ButtonRole.AcceptRole)
    cancel = box.addButton(cancel_label, QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(cancel)
    box.exec()
    return box.clickedButton() == confirm
