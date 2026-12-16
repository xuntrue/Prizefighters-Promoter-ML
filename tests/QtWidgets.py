"""A tiny stand-in for PySide6.QtWidgets: just enough behaviour to run the tabs' logic without a display."""
import inspect
from types import SimpleNamespace
from unittest.mock import MagicMock


class _Signal:
    """connect/emit like Qt: a slot is called with as many arguments as it accepts."""
    def __init__(self, owner): self._slots = []; self._owner = owner
    def connect(self, fn): self._slots.append(fn)
    def emit(self, *args):
        if self._owner._blocked: return
        for fn in list(self._slots):
            try:
                params = list(inspect.signature(fn).parameters.values())
            except (TypeError, ValueError):
                fn(*args); continue
            if any(p.kind == p.VAR_POSITIONAL for p in params): fn(*args)
            else: fn(*args[:sum(p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD) for p in params)])


class QWidget:                       # strict: a typo on a tab's own attributes raises AttributeError
    def __init__(self, *a, **k): self._enabled = True; self._visible = True; self._blocked = False
    def setEnabled(self, v): self._enabled = bool(v)
    def isEnabled(self): return self._enabled
    def setVisible(self, v): self._visible = bool(v)
    def isVisible(self): return self._visible
    def setFocus(self, *a): pass
    def blockSignals(self, v): old = self._blocked; self._blocked = bool(v); return old
    def setToolTip(self, t): self._tip = t
    def toolTip(self): return self.__dict__.get("_tip", "")
    def __getattr__(self, name):    # real Qt widgets have hundreds of harmless setters; tabs' own attributes are never missing
        if name.startswith("set") or name in ("show", "resize", "update", "hide", "setFocus"):
            return lambda *a, **k: None
        raise AttributeError(name)


class _Permissive(QWidget):          # real widgets: unknown setters are harmless no-ops
    def __getattr__(self, name):
        m = MagicMock(name=name); object.__setattr__(self, name, m); return m


class QLabel(_Permissive):
    def __init__(self, text="", *a): super().__init__(); self._t = text
    def setText(self, t): self._t = t
    def text(self): return self._t
class QLineEdit(_Permissive):
    def __init__(self, *a): super().__init__(); self._t = ""; self.textChanged = _Signal(self)
    def setText(self, t):
        changed = t != self._t; self._t = t
        if changed: self.textChanged.emit(t)
    def text(self): return self._t
    def clear(self): self.setText("")
class QSpinBox(_Permissive):
    def __init__(self, *a): super().__init__(); self._v = 0; self._lo = 0; self._hi = 99; self.valueChanged = _Signal(self)
    def _set(self, v):
        v = min(max(v, self._lo), self._hi)
        if v != self._v: self._v = v; self.valueChanged.emit(v)
    def setRange(self, lo, hi): self._lo, self._hi = lo, hi; self._set(self._v)
    def setMaximum(self, hi): self._hi = hi; self._set(self._v)
    def setMinimum(self, lo): self._lo = lo; self._set(self._v)
    def setValue(self, v): self._set(v)
    def value(self): return self._v
class QDoubleSpinBox(QSpinBox):     # like a spin box, but holds floats (decimals are not modelled)
    def __init__(self, *a): super().__init__(); self._v = 0.0; self._hi = 99.99
class QSlider(QSpinBox):            # same value/range/valueChanged behaviour as a spin box
    TickPosition = MagicMock()
    def __init__(self, *a): super().__init__()
class QCheckBox(_Permissive):
    def __init__(self, *a): super().__init__(); self._c = False; self.toggled = _Signal(self)
    def setChecked(self, c):
        c = bool(c)
        if c != self._c: self._c = c; self.toggled.emit(c)
    def isChecked(self): return self._c
class QPushButton(_Permissive):
    def __init__(self, text="", *a): super().__init__(); self.clicked = _Signal(self); self._text = text if isinstance(text, str) else ""
    def setText(self, t): self._text = t
    def text(self): return self._text
    def click(self):
        if self._enabled: self.clicked.emit(False)
class QComboBox(_Permissive):
    InsertPolicy = MagicMock(); SizeAdjustPolicy = MagicMock()
    def __init__(self, *a): super().__init__(); self._items = []; self._i = -1; self.currentIndexChanged = _Signal(self)
    def addItem(self, *args):
        if len(args) == 3: _, text, data = args
        elif len(args) == 2: text, data = args
        else: text, data = args[0], None
        self._items.append((text, data))
        if len(self._items) == 1: self.setCurrentIndex(0)      # like Qt: the first item added becomes current
    def addItems(self, items):
        for t in items: self.addItem(t)
    def clear(self):
        had = self._i != -1; self._items = []; self._i = -1
        if had: self.currentIndexChanged.emit(-1)
    def count(self): return len(self._items)
    def findData(self, d):
        for i, (_, data) in enumerate(self._items):
            if data == d: return i
        return -1
    def findText(self, text, flags=None):
        for i, (t, _) in enumerate(self._items):
            if t.casefold() == text.casefold(): return i
        return -1
    def setCurrentIndex(self, i):
        i = i if -1 <= i < len(self._items) else -1
        if i != self._i: self._i = i; self.currentIndexChanged.emit(i)
    def currentIndex(self): return self._i
    def currentText(self): return self._items[self._i][0] if self._i >= 0 else self.__dict__.get("_typed", "")
    def setEditText(self, t): self._typed = t; self._i = -1
    def currentData(self): return self._items[self._i][1] if self._i >= 0 else None
    def itemData(self, i): return self._items[i][1]
    def itemText(self, i): return self._items[i][0]
    def sizeHint(self): return SimpleNamespace(width=lambda: 70, height=lambda: 24)
class QTableWidgetItem:
    def __init__(self, text=""): self._text = text; self._data = {}
    def text(self): return self._text
    def setText(self, t): self._text = t
    def data(self, role): return self._data.get(role)
    def setData(self, role, value): self._data[role] = value
    def __getattr__(self, name): return MagicMock(name=name)
class QTableWidget(_Permissive):
    def __init__(self, rows=0, cols=0, *a): super().__init__(); self._rows = [dict() for _ in range(rows)]; self._sel = None; self._cols = cols; self.itemSelectionChanged = _Signal(self)
    def _select(self, r):
        if r != self._sel: self._sel = r; self.itemSelectionChanged.emit()
    def setRowCount(self, n): self._rows = [dict() for _ in range(n)]; self._select(None)
    def rowCount(self): return len(self._rows)
    def columnCount(self): return self._cols
    def setItem(self, r, c, item): self._rows[r][c] = item
    def columnWidth(self, c): return self.__dict__.setdefault("_widths", {}).get(c, 50)
    def setColumnWidth(self, c, w): self.__dict__.setdefault("_widths", {})[c] = w
    def setColumnHidden(self, c, hidden): self.__dict__.setdefault("_hidden", set()).symmetric_difference_update({c} if hidden != (c in self.__dict__["_hidden"]) else set())
    def isColumnHidden(self, c): return c in self.__dict__.get("_hidden", set())
    def item(self, r, c): return self._rows[r].get(c)
    def selectRow(self, r):
        if 0 <= r < len(self._rows): self._select(r)     # like Qt: selecting a row that does not exist does nothing
    def clearSelection(self): self._select(None)
    def selectionModel(self):
        sel = self._sel
        return SimpleNamespace(selectedRows=lambda: [SimpleNamespace(row=lambda: sel)] if sel is not None else [])
class QMessageBox(_Permissive):
    calls = []; auto_confirm = True
    Icon = MagicMock(); ButtonRole = MagicMock()
    @classmethod
    def warning(cls, parent, title, text, *a): cls.calls.append(("warning", title, text))
    @classmethod
    def information(cls, parent, title, text, *a): cls.calls.append(("information", title, text))
    @classmethod
    def critical(cls, parent, title, text, *a): cls.calls.append(("critical", title, text))
    def __init__(self, *a): super().__init__(); self._buttons = []
    def addButton(self, text, role): b = SimpleNamespace(text=text); self._buttons.append(b); return b
    def setText(self, t): self.shown_text = t
    def setInformativeText(self, t): self.shown_detail = t; QMessageBox.last_detail = t
    def exec(self): pass
    def clickedButton(self): return self._buttons[0] if QMessageBox.auto_confirm else self._buttons[1]
class QDialog(_Permissive):
    DialogCode = SimpleNamespace(Accepted=1, Rejected=0); next_result = 1
    def exec(self): return QDialog.next_result
class QInputDialog:
    next_choice = None
    @staticmethod
    def getItem(parent, title, label, items, current, editable): return (QInputDialog.next_choice or items[0], True)
class QTabWidget(_Permissive):
    def __init__(self, *a): super().__init__(); self._tabs = []; self._i = 0
    def addTab(self, widget, name): self._tabs.append((name, widget))
    def widget(self, i): return self._tabs[i][1]
    def count(self): return len(self._tabs)
    def tabText(self, i): return self._tabs[i][0]
    def currentIndex(self): return self._i
    def setCurrentIndex(self, i): self._i = i
class QScrollArea(_Permissive):
    def setWidget(self, w): self._w = w
    def widget(self): return self.__dict__.get("_w")
class QMainWindow(_Permissive):
    def screen(self): return None           # no display: the window keeps its preferred size
class QGroupBox(_Permissive):
    def __init__(self, *a): super().__init__()
for _name in ("QVBoxLayout", "QHBoxLayout", "QGridLayout", "QFormLayout", "QFrame", "QCompleter"):
    globals()[_name] = type(_name, (_Permissive,), {"Shape": MagicMock(), "Shadow": MagicMock(), "CompletionMode": MagicMock()})
for _name in ("QAbstractItemView", "QHeaderView", "QDateEdit", "QApplication"):
    globals()[_name] = MagicMock(name=_name)
