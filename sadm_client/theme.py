from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout, QWidget)

ASSETS = Path(__file__).with_name("assets")
RED = "#ff3445"
GREEN = "#62dd80"
MUTED = "#a9abb5"
WHITE = "#f4f4f7"

PATHS = {
    "flag": "M5 22V3M5 4c5-5 9 4 15 0v11c-6 4-10-5-15 0",
    "crown": "M4 17L2 6l6 5 4-8 4 8 6-5-2 11zM5 21h14",
    "server": "M4 3H20Q22 3 22 5V8Q22 10 20 10H4Q2 10 2 8V5Q2 3 4 3Z M4 14H20Q22 14 22 16V19Q22 21 20 21H4Q2 21 2 19V16Q2 14 4 14Z M16 6.5h.2M19 6.5h.2M16 17.5h.2M19 17.5h.2",
    "domain": "M9 2h6v6H9z M2 16h6v6H2z M16 16h6v6h-6z M12 8v4M5 16v-4h14v4",
    "user": "M16 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0 M4 21v-2a6 5 0 0 1 6-5h4a6 5 0 0 1 6 5v2z",
    "users": "M15 7a3 3 0 1 1-6 0 3 3 0 1 1 6 0 M5 20v-1a7 5 0 0 1 14 0v1z M5 6q-4 3 0 6M19 6q4 3 0 6M4 15q-3 1-3 4M20 15q3 1 3 4",
    "lock": "M7 10V7a5 5 0 1 1 10 0v3 M6 10h12q2 0 2 2v8q0 2-2 2H6q-2 0-2-2v-8q0-2 2-2z M12 15v2",
    "eye": "M2 12Q12 -3 22 12Q12 27 2 12Z M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
    "hidden": "M2 2L22 22 M9 5Q17 3 22 12L19 16 M5 8L2 12Q7 21 15 18M10 10Q8 15 14 14",
    "check": "M5 12L10 17L20 6",
    "arrow": "M3 12H21M14 5L21 12L14 19",
    "back": "M21 12H3M10 5L3 12L10 19",
    "down": "M5 9L12 16L19 9",
    "close": "M6 6L18 18M6 18L18 6",
    "home": "M2 10L12 2L22 10V21H15V14H9V21H2Z",
    "pc": "M2 3h20v14H2zM12 17v4M7 21h10",
    "folder": "M2 20V4h8l3 3h9v13z",
    "file": "M5 2h10l4 4v16H5zM14 2v6h5M9 12h6M9 16h6",
    "globe": "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0 M2 12h20M4 7h16M4 17h16M12 2q-9 10 0 20q9-10 0-20",
    "sync": "M3 11a9 9 0 0 1 17-3l1 2M21 4v6h-6M21 13A9 9 0 0 1 4 16l-1-2M3 20v-6h6",
    "shield": "M12 2Q17 5 21 5V12Q21 18 12 22Q3 18 3 12V5Q7 5 12 2Z",
    "db": "M3 6C3 1 21 1 21 6C21 11 3 11 3 6V18C3 23 21 23 21 18V6M3 12C3 17 21 17 21 12",
    "pulse": "M1 12H7L10 3L14 21L17 12H23",
    "chart": "M2 13h4v8H2zM10 8h4v13h-4zM18 3h4v18h-4z",
    "bolt": "M10 2L3 14h8l-1 8L21 9h-8l3-7Z",
    "gear": "M9 5l1-3h4l1 3 3 1 3 0 2 4-3 2 1 3 1 2-3 3-3-1-2 3h-4l-2-3-3 1-3-3 2-3-1-3-2-2 2-4 3 1z M15.5 12a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0",
    "roles": "M5 3h14v13H5zM9 8h6M12 16v5M7 21h10",
    "exit": "M10 3H3v18h7M9 12h13M17 7l5 5-5 5",
    "clock": "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0 M12 6v6l4 2",
    "info": "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0 M12 11v6M12 7v.5",
}


@lru_cache(maxsize=256)
def pix(name, size, color=WHITE):
    if name == "logo":
        renderer = QSvgRenderer(str(ASSETS / "logo.svg"))
    else:
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
               f'<path d="{PATHS[name]}" stroke="{color}" stroke-width="1.75" '
               'stroke-linecap="round" stroke-linejoin="round" fill="none"/></svg>')
        renderer = QSvgRenderer(QByteArray(svg.encode()))
    result = QPixmap(size * 2, size * 2)
    result.fill(Qt.transparent)
    painter = QPainter(result)
    renderer.render(painter, QRectF(0, 0, size * 2, size * 2))
    painter.end()
    result.setDevicePixelRatio(2)
    return result


def icon(name, size=20, color=WHITE):
    widget = QLabel()
    widget.setPixmap(pix(name, size, color))
    widget.setFixedSize(size, size)
    return widget


def label(text, size=14, color=WHITE, weight=400):
    w = QLabel(text)
    w.setTextFormat(Qt.PlainText)
    w.setStyleSheet(f"font-size:{size}px; color:{color}; font-weight:{weight};")
    return w


def box(vertical=False, spacing=0, margins=(0, 0, 0, 0), name=""):
    w = QFrame() if name else QWidget()
    w.setObjectName(name)
    layout = QVBoxLayout(w) if vertical else QHBoxLayout(w)
    layout.setSpacing(spacing)
    layout.setContentsMargins(*margins)
    return w, layout


def button(text, name="flat", symbol=None, color=WHITE, size=18):
    w = QPushButton(text)
    w.setObjectName(name)
    w.setCursor(Qt.PointingHandCursor)
    if symbol:
        w.setIcon(QIcon(pix(symbol, size, color)))
        w.setIconSize(QSize(size, size))
    return w


STYLE = """
QWidget { background:transparent; color:#f4f4f7; font-size:14px; }
QMainWindow, QDialog, QMessageBox, QWidget#window { background:#0d0e13; }
QToolTip { color:white; background:#282931; border:1px solid #474852; padding:6px; }
QLineEdit { padding:0; border:none; font-size:18px; selection-background-color:#a71c2a; }
QFrame#field { border:1px solid #41424a; border-radius:12px; background:#17181e; }
QFrame#field[activeField="true"] { border:2px solid #f12d3d; background:#19191f; }
QFrame#badge, QFrame#card, QFrame#status, QFrame#metric, QPushButton#user, QPushButton#action {
    border:1px solid #303139; border-radius:11px;
    background:qlineargradient(x1:0,y1:0,x2:0.6,y2:1,stop:0 #1b1c21, stop:1 #111217);
}
QFrame#metric, QPushButton#action, QPushButton#user, QFrame#badge {
    border-radius:9px; background:qlineargradient(x1:0,y1:0,x2:0.3,y2:1,stop:0 #24252b,stop:1 #17181d);
}
QFrame#status { border-color:#4c3038; background:qlineargradient(x1:0,y1:1,x2:0.98,y2:0,stop:0 #361820,stop:0.45 #22161d,stop:1 #16161b); }
QPushButton { border:none; padding:5px 8px; border-radius:6px; color:#edecf1; }
QPushButton:hover, QPushButton:focus, QPushButton#user:hover, QPushButton#action:hover {background:#32323b;}
QPushButton:pressed, QPushButton#action:pressed {background:#401c25;}
QPushButton:disabled {color:#797b84;}
QPushButton#primary, QPushButton#back {
    border:1px solid #fd3541; border-radius:11px; font-size:19px; font-weight:600;
    background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #f82232, stop:1 #b00b1c); color:#fff;
}
QPushButton#primary:hover, QPushButton#primary:focus {background:#ee2639; border:1px solid #ff6476;}
QPushButton#primary:pressed {background:#9e1120;}
QPushButton#primary:disabled {background:#58151f; border-color:#821424; color:#dabac0;}
QPushButton#back {background:#222329; border-color:#37373d; font-size:17px;}
QPushButton#back:hover, QPushButton#back:focus {background:#34353d;}
QPushButton#user {padding:8px 12px; font-weight:500; text-align:left;}
QPushButton#user::menu-indicator {image:none;}
QPushButton#nav {font-size:14px; padding:6px 12px; text-align:left; border:1px solid transparent; border-radius:8px;}
QPushButton#nav:checked {border-color:#b92936; background:qlineargradient(x1:0,y1:1,x2:1,y2:0,stop:0 #bf1425,stop:1 #35161d);}
QPushButton#action {padding:0px;}
QPushButton#link {color:#ff5261; font-weight:500;}
QFrame#rule {background:#32323c;}
QFrame#rail {background:qlineargradient(x1:0.4,y1:0,x2:0.6,y2:1,stop:0 #111217,stop:0.86 #101116,stop:1 #30141e); border-right:1px solid #34353d;}
QMenuBar, QFrame#bottom {background:#14151b; border-top:1px solid #31323a;}
QMenuBar {padding:4px 8px; border-bottom:1px solid #31323a; border-top:0;}
QMenuBar::item {padding:5px 15px;}
QMenu { background:#1b1c22; border:1px solid #393a42; padding:4px;}
QMenu::item { padding:7px 22px; border-radius:4px; }
QMenu::item:selected, QMenuBar::item:selected { background:#882032; }
QScrollArea {border:0;}
QScrollBar:vertical {width:8px; background:#14151a;}
QScrollBar:horizontal {height:8px; background:#14151a;}
QScrollBar::handle {background:#454650; border-radius:4px; min-height:20px; min-width:20px;}
QScrollBar::add-line, QScrollBar::sub-line {width:0; height:0;}
"""


def rule(vertical=False):
    w = QFrame()
    w.setObjectName("rule")
    (w.setFixedWidth if vertical else w.setFixedHeight)(1)
    return w

PATHS.update({
    "add": "M12 4v16M4 12h16",
    "edit": "M4 16L17 3l4 4L8 20l-5 1zM14 6l4 4",
    "delete": "M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7M14 10v7",
    "key": "M13 11a5 5 0 1 1 2 2L8 20H3v-4h3v-3h3z",
    "search": "M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0M15 15l6 6",
    "filter": "M3 4h18l-7 9v6l-4 2v-8z",
    "off": "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M5 5l14 14",
    "more": "M4 12h1m6 0h1m6 0h1",
    "mail": "M2 5h20v14H2zM2 6l10 8L22 6",
    "tag": "M3 3h10l9 9-10 10-9-9zM8 8h.1",
})
STYLE += """
QFrame#sheet {background:#121319; border:1px solid #34353e; border-radius:11px;}
QFrame#section {background:#1b1c22; border:1px solid #32333c; border-radius:8px;}
QLineEdit#search, QComboBox, QDialog QLineEdit, QDateEdit, QSpinBox {
    padding:6px 9px; font-size:14px; background:#1b1c23; border:1px solid #3c3e48; border-radius:7px; min-height:19px;
}
QLineEdit#search:focus, QDialog QLineEdit:focus, QComboBox:focus, QDateEdit:focus {border:1px solid #da3546;}
QComboBox QAbstractItemView, QAbstractItemView {background:#14151b; color:#f0f0f3; outline:0; border:0; selection-background-color:#691927; selection-color:white;}
QComboBox QAbstractItemView {padding:4px; border:1px solid #41424c;}
QTableWidget {background:transparent; font-size:13px;}
QTableWidget::item {padding:3px 5px; border-bottom:1px solid #2b2c33;}
QTableWidget::item:hover, QTreeWidget::item:hover, QListWidget::item:hover {background:#252630;}
QTableWidget::item:selected, QTreeWidget::item:selected, QListWidget::item:selected {
    background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #561421, stop:1 #37141d); color:white;
    border-bottom:1px solid #922135; border-top:1px solid #922135;}
QTreeWidget::item, QListWidget::item {min-height:32px; border-radius:4px; padding:2px;}
QHeaderView {background:#1e1f26; border:0;}
QHeaderView::section {background:#202129; padding:9px 5px; font-size:12px; font-weight:600; border:0; border-bottom:1px solid #3f3f49;}
QPushButton#tool, QPushButton#create, QPushButton#danger {border:1px solid #41424c; border-radius:7px; background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #28292f,stop:1 #18191f); padding:7px 10px; font-size:13px;}
QPushButton#tool:hover {background:#34353d; border-color:#61616d;}
QPushButton#create, QPushButton#danger {font-weight:600; border-color:#fe3a45; color:white; background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #f92839,stop:1 #bb0c1a);}
QPushButton#create:hover,QPushButton#danger:hover{background:#ff3445;}
QPushButton#tool:disabled, QPushButton#create:disabled {background:#19191d; color:#777983; border-color:#32323c;}
QTabWidget::pane {border:0; border-top:1px solid #34353e;}
QTabBar::tab {background:#1b1c22; padding:10px 8px; border:1px solid #303138; font-size:12px; border-top-left-radius:5px; border-top-right-radius:5px;}
QTabBar::tab:selected {font-weight:600; background:#bd1527; border-color:#ff3445;}
QCheckBox {spacing:8px; font-size:13px;}
QCheckBox::indicator {width:16px; height:16px; border:1px solid #666974; border-radius:4px; background:#222329;}
QCheckBox::indicator:checked {background:#df1a2e; border-color:#ff4656;}
QCheckBox::indicator:disabled {border-color:#35363c;}
QLabel:disabled, QCheckBox:disabled {color:#82848f;}
QSplitter::handle {background:transparent;}
"""
