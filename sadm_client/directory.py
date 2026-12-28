"""One shared, memory-only view of the four directory sections."""
from .i18n import tr, catalog
from datetime import datetime
from math import ceil
from collections import Counter
import time
import json
from .preferences import formatted, current
from .theme import styled,ink

from PySide6.QtCore import Qt, Signal, QSize, QTimer
from PySide6.QtGui import QIcon, QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHeaderView,
                               QLineEdit, QListWidget, QListWidgetItem, QMenu, QScrollArea,
                               QSizePolicy, QSplitter, QTableWidget, QTableWidgetItem,
                               QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from .forms import Form, Properties, Picker, ask, TYPES, ICONS, SCOPES
from .theme import WHITE, GREEN, MUTED, RED, button, icon, label, pix, box, rule
from .network import ClientError

KINDS = ("user", "group", "computer", "ou")
HINTS = catalog(("Управление учётными записями и членством в группах",
         "Группы безопасности и распространения домена",
         "Управление учётными записями компьютеров в домене",
         "Управление организационной структурой домена"))
HEADERS = catalog({
    "user": [("name", "Логин"), ("display", "Полное имя"), ("parent", "Подразделение"), ("status", "Статус")],
    "group": [("name", "Имя группы"), ("category", "Тип"), ("area", "Область"), ("description", "Описание")],
    "computer": [("name", "Компьютер"), ("dns", "DNS-имя"), ("os", "ОС"), ("status", "Статус"), ("login", "Вход")],
    "ou": [("name", "Имя"), ("type", "Тип"), ("description", "Описание")],
})
ACTIONS = catalog({
    "create": ("Создать", "add"), "edit": ("Изменить", "edit"), "delete": ("Удалить", "delete"),
    "move": ("Переместить", "folder"), "rename": ("Переименовать", "tag"),
    "password": ("Сбросить пароль", "key"), "unlock": ("Разблокировать", "lock"),
    "disable": ("Отключить", "off"), "enable": ("Включить", "check"),
    "members": ("Участники", "users"), "delegate": ("Делегировать", "shield"),
    "protect": ("Защитить от удаления", "lock"), "unprotect": ("Снять защиту от удаления", "lock"),
    "refresh": ("Обновить", "sync"), "groups": ("Членство в группах", "users"),
    "link": ("Привязать GPO", "file"),
})


def pretty(obj, key):
    if key == "status":
        return tr("Отключён") if not obj["enabled"] else tr("Заблокирован") if obj["locked"] else tr("Активен")
    if key == "area":
        return SCOPES.get(obj["scope"], "—")
    if key == "category":
        return tr("Безопасность") if obj["security"] else tr("Распространение")
    if key == "type":
        return TYPES[obj["kind"]]
    if key == "description" and not obj[key]:
        return obj["display"] or "—"
    if key in ("created", "changed", "login"):
        stamp = obj[key]
        if stamp:
            try:
                dt = (datetime.fromisoformat(stamp) if key == "login" else
                      datetime.strptime(stamp[:14] + "+0000", "%Y%m%d%H%M%S%z"))
                return formatted(dt)
            except ValueError:
                pass
    return str(obj.get(key) or "—")


def compact(text, width, size=13, color=WHITE, weight=400):
    w = label(text, size, color, weight)
    w.setText(w.fontMetrics().elidedText(text, Qt.ElideRight, width))
    w.setToolTip(text)
    w.setMinimumWidth(0)
    w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    return w


def clear_layout(layout):
    while layout.count():
        w = layout.takeAt(0).widget()
        if w is not None:
            w.hide()
            w.deleteLater()


class DirectoryPage(QWidget):
    request = Signal(str, str, object, object)
    totals = Signal(object)
    recorded = Signal(str)

    def __init__(self, identity):
        super().__init__()
        self.realm = identity["realm"]
        self.cached_at = 0
        self.store = None
        self.restoring = False
        self.items, self.by_dn, self.defaults = {}, {}, {}
        self.kind = None
        self.selection = None
        self.loading = False
        self.generation = 0
        self.page = 0
        self.branch = None
        self.focus_id = None
        self.sort = 0
        self.desc = False
        self.tab = 0
        self.quick = False
        main = QVBoxLayout(self)
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(7)
        self.notice = label("", 13, MUTED)
        self.notice.setWordWrap(True)
        self.notice.hide()
        main.addWidget(self.notice)
        self.split = QSplitter()
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(14)
        main.addWidget(self.split)
        left, col = box(True, 12)
        left.setMinimumWidth(380)
        self.split.addWidget(left)
        self.tools, self.toolbar = box(False, 6)
        self.split.splitterMoved.connect(self.resize_panels)
        col.addWidget(self.tools)
        self.middle = QSplitter()
        self.middle.setHandleWidth(10)
        self.middle.splitterMoved.connect(self.widths)
        col.addWidget(self.middle, 1)
        self.structure, tree_col = box(True, 9, (8, 12, 8, 9), "sheet")
        tree_col.addWidget(label(tr(" Структура домена"), 14, WHITE, 600))
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(15)
        self.tree.setIconSize(QSize(18, 18))
        self.tree.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.tree.header().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.tree.header().setStretchLastSection(False)
        self.tree.currentItemChanged.connect(self.tree_selected)
        tree_col.addWidget(self.tree, 1)
        self.tree_count = label("", 12, MUTED)
        tree_col.addWidget(self.tree_count)
        self.middle.addWidget(self.structure)
        listing, stack = box(True, 12)
        self.middle.addWidget(listing)
        self.middle.setStretchFactor(1, 1)
        self.path = compact("", 440, 15, WHITE, 600)
        stack.addWidget(self.path)
        top, line = box(False, 8)
        self.search = QLineEdit()
        self.search.setObjectName("search")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(QIcon(pix("search", 18)), QLineEdit.LeadingPosition)
        self.search.setMaxLength(150)
        self.search.textChanged.connect(self.filter)
        line.addWidget(self.search, 1)
        self.filters = QComboBox()
        self.filters.setFixedWidth(150)
        self.filters.currentIndexChanged.connect(self.filter)
        line.addWidget(self.filters)
        stack.addWidget(top)
        content, body = box(True, 0, (1, 4, 1, 4), "sheet")
        stack.addWidget(content, 1)
        self.table = QTableWidget()
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(42)
        self.table.horizontalHeader().setMinimumSectionSize(80)
        self.table.horizontalHeader().sectionClicked.connect(self.sorting)
        self.table.horizontalHeader().setSectionsMovable(True)
        self.table.horizontalHeader().sectionMoved.connect(self.save_view)
        self.table.horizontalHeader().setSortIndicatorShown(True)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setIconSize(QSize(18,18))
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.currentCellChanged.connect(self.row_selected)
        self.table.cellDoubleClicked.connect(self.open_row)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.context_menu)
        body.addWidget(self.table, 1)
        self.empty = label(tr("Объектов не найдено"), 13, MUTED)
        self.empty.setAlignment(Qt.AlignCenter)
        body.addWidget(self.empty, 1)
        body.addWidget(rule())
        footer, line = box(False, 3, (8, 7, 8, 3))
        self.count = label("", 12, MUTED)
        self.prev, self.next = button("‹"), button("›")
        self.prev.clicked.connect(lambda: self.turn(-1))
        self.next.clicked.connect(lambda: self.turn(1))
        self.number = button("", "create")
        self.number.setToolTip(tr("К первой странице"))
        self.number.clicked.connect(lambda: self.turn(-self.page))
        self.limit = QComboBox()
        self.limit.addItems(["10", "25", "50", "100"])
        self.limit.setToolTip(tr("Записей на странице"))
        self.limit.currentIndexChanged.connect(self.filter)
        line.addWidget(self.count)
        line.addStretch()
        for w in (self.prev, self.number, self.next):
            line.addWidget(w)
        line.addStretch()
        line.addWidget(self.limit)
        body.addWidget(footer)
        self.right, self.panel = box(True, 12)
        self.right.setMinimumWidth(323)
        self.right.setMinimumHeight(235)
        self.split.addWidget(self.right)
        self.split.setSizes([720, 398])
        self.split.setStretchFactor(0, 1)
        self.split.setStretchFactor(1, 0)
        self.structure.hide()
        self.table.hide()
        self.empty.hide()

    def apply_options(self):
        self.right.setVisible(current["panels"])
        self.limit.blockSignals(True)
        self.limit.setCurrentText(str(current["page_size"]))
        self.limit.blockSignals(False)
        self.table.verticalHeader().setDefaultSectionSize(32 if current["density"]=="compact" else 42)

    def save_view(self, *args):
        if not self.kind or self.restoring or not self.store:
            return
        header = self.table.horizontalHeader()
        if current["filters"]:
            self.store.write("filter."+self.kind,json.dumps([self.sort,self.desc,self.filters.currentIndex()]))
        if current["columns"]:
            self.store.write("order."+self.kind,json.dumps([header.logicalIndex(i) for i in range(header.count())]))

    def restore_view(self,focus):
        header = self.table.horizontalHeader()
        default = list(range(header.count()))
        order = default
        if current["columns"] and self.store:
            order = json.loads(self.store.read("order."+self.kind,"[]"))
        for pos, index in enumerate(order if sorted(order)==default else default):
            header.moveSection(header.visualIndex(index),pos)
        for i in default:
            optional = HEADERS[self.kind][i][0] in ("parent","description","login")
            self.table.setColumnHidden(i,optional and not current["extended"])
        if self.store and current["filters"] and not focus:
            self.sort,self.desc,idx = json.loads(self.store.read("filter."+self.kind,"[0,false,0]"))
            self.filters.blockSignals(True)
            self.filters.setCurrentIndex(idx)
            self.filters.blockSignals(False)
        header.setSortIndicator(self.sort,Qt.DescendingOrder if self.desc else Qt.AscendingOrder)

    def info(self, text, color=MUTED):
        styled(self.notice,f"font-size:13px;color:{color}")
        self.notice.setText(text)
        self.notice.setVisible(bool(text))

    def refresh(self, focus=None, message=""):
        if self.loading:
            return
        self.loading = True
        self.generation += 1
        self.focus_id = focus or (self.selection or {}).get("id")
        self.info(tr("Чтение каталога…"))
        self.split.setEnabled(False)

        def loaded(reply):
            self.loading = False
            self.split.setEnabled(True)
            if isinstance(reply, ClientError):
                self.quick = False
                self.info(str(reply) + tr("  ·  F5 — повторить."), RED)
                return
            self.cached_at = time.monotonic()
            self.items = {o["id"]: o for o in reply["items"]}
            self.by_dn = {o["dn"].casefold(): o for o in self.items.values()}
            self.defaults = reply["defaults"]
            self.root = self.by_dn[reply["base"].casefold()]
            self.totals.emit([sum(o["kind"] == k for o in self.items.values()) for k in KINDS])
            self.info(message, GREEN)
            if self.kind:
                self.render()
                if self.quick:
                    self.quick = False
                    QTimer.singleShot(0, self, lambda: self.act("create"))

        self.request.emit("GET", "directory", None, loaded)

    def activate(self, kind, quick=False, focus=None):
        self.restoring = True
        self.kind, self.quick = kind, quick
        self.page, self.sort, self.desc, self.tab = 0, 0, False, 0
        self.selection = None
        self.focus_id = focus
        clear_layout(self.panel)
        self.table.setRowCount(0)
        self.tree.clear()
        self.generation += 1
        self.search.blockSignals(True)
        self.search.clear()
        text = dict(user=tr("пользователей"), group=tr("групп"), computer=tr("компьютеров"), ou=tr("объектов"))[kind]
        self.search.setPlaceholderText(tr('Поиск {0}…').format(text))
        self.search.blockSignals(False)
        self.filters.blockSignals(True)
        self.filters.clear()
        self.filters.addItem(QIcon(pix("filter", 15)), tr("Все"), "")
        options = {"group": [tr("Безопасность"), tr("Распространение"), *SCOPES.values()],
                   "ou": [TYPES[k] for k in KINDS]}.get(kind, [tr("Активен"), tr("Отключён"), tr("Заблокирован")])
        for f in options:
            self.filters.addItem(f, f)
        self.filters.blockSignals(False)
        self.structure.setVisible(kind == "ou")
        self.path.setVisible(kind == "ou")
        self.table.blockSignals(True)
        self.table.setColumnCount(len(HEADERS[kind]))
        self.table.blockSignals(False)
        self.table.setHorizontalHeaderLabels([caption for _, caption in HEADERS[kind]])
        self.restore_view(focus)
        self.restoring = False
        self.build_tools()
        if not self.loading:
            if current["cache"] and not quick and not focus and self.items and time.monotonic()-self.cached_at < 30:
                self.render()
            else:
                self.refresh(focus)

    def render(self):
        self.build_tools()
        if self.kind == "ou":
            self.tree.blockSignals(True)
            self.tree.clear()
            nodes = {}
            counts = Counter(o["parent"].casefold() for o in self.items.values()) if current["counts"] else {}
            rows = sorted((o for o in self.items.values() if o["kind"] in ("root", "container", "ou")),
                          key=lambda o: (o["dn"].count(","), o["name"].casefold()))
            for o in rows:
                parent = nodes.get(o["parent"].casefold(), self.tree)
                node = QTreeWidgetItem(parent, [self.realm.lower() if o["kind"] == "root" else o["name"]])
                node.setIcon(0, QIcon(pix(ICONS[o["kind"]], 18, WHITE if o["kind"] == "root" else RED)))
                node.setToolTip(0, o["dn"])
                node.setData(0, Qt.UserRole, o["id"])
                nodes[o["dn"].casefold()] = node
                node.setExpanded(current["expand"] or o["kind"]=="root")
                count = counts.get(o["dn"].casefold())
                if count:
                    node.setText(0,node.text(0)+"  ·  "+str(count))
            target = self.items.get(self.focus_id) or self.items.get(self.branch) or self.root
            if target["kind"] not in ("root", "container", "ou"):
                target = self.by_dn.get(target["parent"].casefold(), self.root)
            self.tree.setCurrentItem(nodes[target["dn"].casefold()])
            self.tree.scrollToItem(self.tree.currentItem())
            self.tree.blockSignals(False)
            self.middle.setSizes([208, max(325, self.middle.width() - 218)])
            self.tree_count.setText(" OU   " + str(sum(o["kind"] == "ou" for o in rows)))
            self.tree_selected(self.tree.currentItem())
        else:
            self.populate()

    def tree_selected(self, node):
        if node and self.kind == "ou":
            self.branch = node.data(0, Qt.UserRole)
            item = self.items[self.branch]
            self.path.setText(tr("Объекты  /  ") + (item["name"] if item["kind"] != "root" else self.realm))
            self.path.setToolTip(item["dn"])
            self.page = 0
            self.populate()
            self.choose(item)

    def sorting(self, section):
        self.desc = section == self.sort and not self.desc
        self.sort = section
        self.table.horizontalHeader().setSortIndicator(section, Qt.DescendingOrder if self.desc else Qt.AscendingOrder)
        self.filter()

    def filter(self):
        self.save_view()
        self.page = 0
        if self.kind and self.items and not self.loading:
            self.populate()

    def turn(self, offset):
        self.page += offset
        self.populate()

    def matches(self, obj, needle, option):
        if self.kind == "ou":
            if obj["kind"] not in (*KINDS, "container") or obj["parent"].casefold() != self.items[self.branch]["dn"].casefold():
                return False
            if option and TYPES[obj["kind"]] != option:
                return False
        elif obj["kind"] != self.kind:
            return False
        elif option and option not in (pretty(obj, "category"), pretty(obj, "area"), pretty(obj, "status")):
            return False
        return not needle or any(needle in obj[k].casefold() for k in
                                 ("name", "display", "description", "mail", "os", "dns", "dn", "phone"))

    def populate(self):
        size = int(self.limit.currentText())
        needle = self.search.text().strip().casefold()
        option = self.filters.currentData()
        key = HEADERS[self.kind][self.sort][0]
        rows = [o for o in self.items.values() if self.matches(o, needle, option)]
        rows.sort(key=lambda o: (o["login"] if key == "login" else pretty(o, key).casefold()), reverse=self.desc)
        pages = max(1, ceil(len(rows)/size))
        chosen = next((i for i, o in enumerate(rows) if o["id"] == self.focus_id), None)
        self.focus_id = None
        self.page = chosen//size if chosen is not None else max(0, min(pages-1, self.page))
        start = self.page*size
        self.visible = rows[start:start+size]
        self.count.setText(tr('{0}–{1} из {2}').format(start + 1, start + len(self.visible), len(rows)) if rows else tr("0 записей"))
        self.prev.setEnabled(self.page > 0)
        self.next.setEnabled(self.page < pages-1)
        self.number.setText(f"{self.page+1} / {pages}")
        self.table.blockSignals(True)
        self.table.setCurrentCell(-1, -1)
        self.table.clearContents()
        self.table.setRowCount(len(self.visible))
        self.table.setVisible(bool(rows))
        self.empty.setVisible(not rows)
        for i, obj in enumerate(self.visible):
            for j, (field, _) in enumerate(HEADERS[self.kind]):
                value = pretty(obj, field)
                cell = QTableWidgetItem(value)
                if j == 0:
                    cell.setIcon(QIcon(pix(ICONS[obj["kind"]], 17, RED if obj["kind"] in ("ou","group") else WHITE)))
                if field == "status":
                    cell.setText("●  " + value)
                    cell.setForeground(QColor(ink(GREEN if value == tr("Активен") else RED)))
                cell.setToolTip(value)
                self.table.setItem(i, j, cell)
        self.table.blockSignals(False)
        self.widths()
        if self.kind != "ou":
            if rows:
                self.table.setCurrentCell(chosen % size if chosen is not None else 0, 0)
            else:
                self.choose(None)

    def widths(self, *args):
        if not self.kind:
            return
        w = self.table.viewport().width()
        ratios = {"user": [.21,.27,.29,.23], "group": [.27,.25,.23,.25],
                  "computer": [.21,.24,.16,.19,.20], "ou": [.34,.32,.34]}[self.kind]
        for j, fraction in enumerate(ratios):
            key = HEADERS[self.kind][j][0]
            self.table.setColumnWidth(j, max({"status":117,"name":118,"login":125}.get(key, 94), int(w*fraction)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        vertical = self.width() < 795
        self.split.setOrientation(Qt.Vertical if vertical else Qt.Horizontal)
        self.split.setSizes([max(300,self.height()-290), 276] if vertical else
                            [max(390,self.width()-420), max(350,min(495,int(self.width()*.37)))])
        self.resize_panels()

    def resize_panels(self, *args):
        if self.kind:
            self.build_tools()
            self.widths()

    def row_selected(self, i, *unused):
        if self.kind != "ou" and 0 <= i < len(self.visible):
            self.choose(self.visible[i])

    def open_row(self, i, *unused):
        if self.kind == "ou":
            item = self.visible[i]
            if item["kind"] in ("container", "ou"):
                self.focus_id = item["id"]
                self.render()
            else:
                self.open_related.emit(item["kind"], item["id"])
        elif self.selection and not self.selection["readonly"]:
            self.act("edit")

    open_related = Signal(str, str)

    def context_menu(self, point):
        i = self.table.rowAt(point.y())
        if i >= 0:
            self.table.setCurrentCell(i, 0)
            if self.kind == "ou":
                menu = QMenu(self)
                menu.addAction(tr("Открыть"), lambda: self.open_row(i))
                menu.exec(self.table.viewport().mapToGlobal(point))
            elif self.selection and self.selection["id"] == self.visible[i]["id"]:
                menu = self.menu(self.actions())
                menu.exec(self.table.viewport().mapToGlobal(point))
                menu.deleteLater()

    def actions(self):
        ops = ["create", "edit", "delete"]
        obj = self.selection or {}
        if self.kind in ("user", "computer"):
            ops += ["password"]
            if self.kind == "user":
                ops += ["unlock"]
            ops += ["disable" if obj.get("enabled") else "enable", "groups"]
        if self.kind == "group":
            ops.append("members")
        ops += ["move", "rename"]
        if self.kind == "ou":
            ops += ["delegate", "link"]
        if self.kind in ("ou", "group"):
            ops += ["unprotect" if obj.get("protected") else "protect"]
        return ops + ["refresh"]

    def allowed(self, op):
        if op == "refresh":
            return True
        if op == "create":
            return bool(self.items)
        o = self.selection
        return bool(o and o["kind"] in KINDS and (not o["readonly"] or op in ("members","groups"))
                    and (op != "delete" or not o.get("protected")))

    def menu(self, ops, parent=None):
        m = QMenu(parent or self)
        for op in ops:
            title, symbol = ACTIONS[op]
            a = m.addAction(QIcon(pix(symbol, 16)), title)
            a.setEnabled(self.allowed(op))
            a.triggered.connect(lambda checked=False, name=op: self.act(name))
        return m

    def tool(self, op, small=False):
        title, symbol = ACTIONS[op]
        if op == "create" and self.kind == "ou":
            title = tr("Создать OU")
        b = button("" if small else " " + title, "create" if op == "create" else "tool",
                   symbol, RED if op == "delete" else WHITE, 17)
        b.setToolTip(title)
        b.setAccessibleName(title)
        b.clicked.connect(lambda: self.act(op))
        b.setEnabled(self.allowed(op))
        return b

    def build_tools(self):
        clear_layout(self.toolbar)
        ops = self.actions()
        width = self.tools.width()
        count = 3 if width < 565 else 4 if width < 735 else 5
        for op in ops[:count]:
            self.toolbar.addWidget(self.tool(op, width < 485 and op != "create"))
        self.toolbar.addStretch()
        more = button(tr("Ещё  "), "tool")
        m = self.menu(ops[count:], more)
        more.setMenu(m)
        self.toolbar.addWidget(more)

    def choose(self, item):
        self.generation += 1
        generation = self.generation
        self.selection = None
        clear_layout(self.panel)
        self.build_tools()
        if not item or item["kind"] not in KINDS:
            if item:
                self.show_card(item)
            else:
                self.panel.addWidget(label(tr("Выберите объект в списке"), 14, MUTED), 1, Qt.AlignCenter)
            return
        self.panel.addWidget(label(tr("Чтение свойств…"), 14, MUTED), 1, Qt.AlignCenter)
        def done(reply):
            if generation != self.generation:
                return
            clear_layout(self.panel)
            if isinstance(reply, ClientError):
                w = label(str(reply), 13, RED)
                w.setWordWrap(True)
                self.panel.addWidget(w)
                return
            self.selection = reply
            self.build_tools()
            self.show_card(reply)
        self.request.emit("GET", f"directory/{item['kind']}/{item['id']}", None, done)

    def show_card(self, obj):
        kind = obj["kind"]
        head, col = box(True, 12, (13, 14, 13, 12), "sheet")
        top, row = box(False, 10)
        badge, b = box(False, 0, (10, 10, 10, 10), "status")
        b.addWidget(icon(ICONS[kind], 30, RED))
        row.addWidget(badge)
        text, lines = box(True, 4)
        lines.addWidget(compact(obj["name"], 244, 19, WHITE, 600))
        subtitle = {"group": tr("Группа · ") + pretty(obj, "category"),
                    "user": obj["display"], "computer": obj["dns"]}.get(kind)
        lines.addWidget(compact(subtitle or TYPES[kind], 245, 13, MUTED))
        row.addWidget(text, 1)
        if kind in ("user", "computer"):
            status = pretty(obj, "status")
            row.addWidget(label("● " + status, 12, GREEN if status == tr("Активен") else RED))
        col.addWidget(top)
        if kind in KINDS:
            bar, controls = box(False, 4)
            extras = {"user": ["password", "disable" if obj["enabled"] else "enable"],
                      "group": ["members", "rename"], "ou": ["rename", "delegate"],
                      "computer": ["password", "disable" if obj["enabled"] else "enable"]}
            for op in ["edit", *extras[kind], "move", "delete"]:
                w = self.tool(op, small=True)
                w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                controls.addWidget(w)
            col.addWidget(bar)
        self.panel.addWidget(head)
        body, panes = box(True, 0, (1, 2, 1, 1), "sheet")
        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        self.tabs.tabBar().setExpanding(True)
        self.tabs.setElideMode(Qt.ElideNone)
        panes.addWidget(self.tabs)
        self.panel.addWidget(body, 1)
        self.property_tab(obj)
        if kind in ("user", "group", "computer"):
            if kind == "group":
                self.relations(obj, "members", tr("Участники"))
                self.relations(obj, "nested", tr("Вложенные группы"))
            self.relations(obj, "groups", tr("Членство"))
        if kind == "user":
            self.settings(obj)
        if kind == "ou":
            self.relations(obj, "links", tr("Политики (GPO)"))
            self.relations(obj, "delegates", tr("Делегирование"))
        if kind == "computer":
            self.computer_info(obj)
        if kind in KINDS:
            _, attrs = self.tab_page(tr("Атрибуты"))
            for key, title in (("dn", "distinguishedName"), ("id", "objectGUID"), ("sid", "objectSid"),
                               ("sam", "sAMAccountName"), ("upn", "userPrincipalName"),
                               ("version", "uSNChanged"), ("primary", "primaryGroupID"),
                               ("created", "whenCreated"), ("changed", "whenChanged")):
                if obj[key]:
                    self.line(attrs, title, str(obj[key]))
            attrs.addStretch()
        self.tabs.setCurrentIndex(min(self.tab, self.tabs.count()-1))
        self.tabs.currentChanged.connect(self.remember_tab)

    def remember_tab(self, index):
        if self.sender() == self.tabs and index >= 0:
            self.tab = index

    def tab_page(self, title):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        page, col = box(True, 8, (13, 13, 13, 14))
        scroll.setWidget(page)
        self.tabs.addTab(scroll, title)
        return page, col

    def line(self, col, title, value, symbol="tag", color=WHITE):
        col.addWidget(rule())
        field, row = box(False, 7)
        row.addWidget(icon(symbol, 15, MUTED))
        row.addWidget(label(title, 12, MUTED))
        v = label(value or "—", 13, color)
        v.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.setWordWrap(True)
        v.setToolTip(value)
        v.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        v.setMinimumWidth(55)
        v.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        row.addWidget(v, 1)
        col.addWidget(field)

    def property_tab(self, obj):
        kind = obj["kind"]
        _, col = self.tab_page(tr("Свойства"))
        col.addWidget(label(tr("Основная информация"), 15, WHITE, 600))
        fields = {
            "user": [("name", tr("Имя входа")), ("display", tr("Полное имя")), ("mail", tr("Почта")),
                     ("phone", tr("Телефон")), ("department", tr("Отдел")), ("title", tr("Должность"))],
            "group": [("name", tr("Имя группы")), ("display", tr("Полное имя")), ("category", tr("Тип")),
                      ("area", tr("Область действия")), ("mail", tr("Почта"))],
            "computer": [("name", tr("Имя компьютера")), ("dns", tr("DNS-имя")), ("os", tr("ОС")),
                         ("os_version", tr("Версия ОС")), ("login", tr("Последний вход"))],
        }.get(kind, [("name",tr("Имя")), ("dn",tr("Полный путь")), ("type", tr("Тип"))])
        if kind in ("user", "group", "computer"):
            fields += [("parent", tr("Размещение"))]
        fields += [("description", tr("Описание"))]
        if kind in ("ou", "computer"):
            fields += [("created", tr("Создан")), ("changed", tr("Изменён"))]
        for key, title in fields:
            self.line(col, title, pretty(obj, key), {"name": ICONS[kind], "mail":"mail",
                              "parent":"folder", "login":"clock", "dns":"globe", "display":"user",
                              "created":"clock","changed":"clock"}.get(key, "file"))
        if kind in ("root", "container", "ou"):
            kids = [o["kind"] for o in self.items.values() if o["parent"].casefold() == obj["dn"].casefold()]
            col.addSpacing(6)
            col.addWidget(label(tr("Прямые потомки"), 15, WHITE, 600))
            for k, title in zip(KINDS, [tr("Пользователи"), tr("Группы"), tr("Компьютеры"), tr("Подразделения")]):
                self.line(col, title, str(kids.count(k)), ICONS[k])
            w = self.tool("create")
            w.setText(tr(" Создать вложенное OU"))
            col.addWidget(w)
        if kind == "group":
            self.line(col, tr("Управление через SADM"), "Domain Admins", "shield")
            self.line(col, tr("Прямые участники"), str(len(obj["members"])), "users")
            self.line(col, tr("Вложенные группы"), str(sum(
                self.by_dn.get(d.casefold(), {}).get("kind") == "group" for d in obj["members"])), "domain")
        if kind in ("ou", "group"):
            col.addWidget(self.tool("unprotect" if obj["protected"] else "protect"))
        if kind in ("user", "computer"):
            col.addSpacing(7)
            col.addWidget(label(tr("Состояние учётной записи"), 15, WHITE, 600))
            self.line(col, tr("Статус"), pretty(obj, "status"), "shield",
                      GREEN if obj["enabled"] and not obj["locked"] else RED)
            if kind == "user":
                self.line(col, tr("Смена пароля при входе"), tr("Да") if obj["must"] else tr("Нет"), "key")
                self.line(col, tr("Бессрочный пароль"), tr("Да") if obj["never"] else tr("Нет"), "lock")
                self.line(col, tr("Срок учётной записи"), obj["expires"] or tr("Не задан"), "clock")
            col.addWidget(self.tool("disable" if obj["enabled"] else "enable"))
        if obj["readonly"] and kind in KINDS:
            note = label(tr("Системный объект или текущая учётная запись. Изменение свойств ограничено."), 12, MUTED)
            note.setWordWrap(True)
            col.addWidget(note)
        col.addStretch()

    def settings(self, obj):
        _, col = self.tab_page(tr("Параметры"))
        self.line(col, "UPN", obj["upn"], "user")
        self.line(col, tr("Последний вход"), pretty(obj, "login"), "clock")
        for op in ("edit", "password", "unlock", "rename", "move"):
            col.addWidget(self.tool(op))
        col.addStretch()

    def computer_info(self, obj):
        _, col = self.tab_page(tr("Политики"))
        note = label(tr("Привязки к домену и вышестоящим OU. Применение зависит от наследования и фильтрации."), 13, MUTED)
        note.setWordWrap(True)
        col.addWidget(note)
        parent = self.by_dn.get(obj["parent"].casefold())
        while parent:
            for dn in parent["links"]:
                self.line(col, parent["name"], self.by_dn.get(dn.casefold(), {}).get("name", dn), "file")
            if parent["kind"] == "root":
                break
            parent = self.by_dn.get(parent["parent"].casefold())
        col.addStretch()
        _, col = self.tab_page(tr("События"))
        col.addWidget(label(tr("Даты из каталога"), 15, WHITE, 600))
        for key, title in (("created", tr("Создан")), ("changed", tr("Изменён")), ("login", tr("Последний вход"))):
            self.line(col, title, pretty(obj, key), "clock")
        col.addStretch()

    def relations(self, obj, key, title):
        _, col = self.tab_page(title)
        values = obj["members" if key == "nested" else key]
        if key == "delegates":
            rows = [o for o in self.items.values() if o["sid"] in values]
        else:
            rows = [self.by_dn.get(d.casefold(), {"name":d,"dn":d,"kind":"container"}) for d in values]
        if key == "nested":
            rows = [o for o in rows if o["kind"] == "group"]
        primary = None
        if key == "members":
            parent_sid, _, rid = obj["sid"].rpartition("-")
            primary_rows = [o for o in self.items.values() if o["kind"] in ("user", "computer")
                            and o["primary"] == rid and o["sid"].rpartition("-")[0] == parent_sid]
            if primary_rows:
                self.line(col, tr("По основной группе"), str(len(primary_rows)), "users")
                rows = rows + [dict(o, primary_only=True) for o in primary_rows if o not in rows]
        if key == "groups" and obj["primary"] and obj["sid"]:
            sid = obj["sid"].rsplit("-", 1)[0] + "-" + obj["primary"]
            primary = next((o for o in self.items.values() if o["sid"] == sid), None)
            if primary:
                self.line(col, tr("Основная группа"), primary["name"], "users")
        elif key == "delegates":
            note = label(tr("Право сброса паролей пользователей в дочерних объектах OU. Показаны явные назначения этого типа."), 13, MUTED)
            note.setWordWrap(True)
            col.addWidget(note)
        col.addWidget(label(f"{title}  ·  {len(rows)}", 14, WHITE, 600))
        listing = QListWidget()
        listing.setMinimumHeight(124)
        for o in sorted(rows, key=lambda x:x["name"].casefold()):
            entry = QListWidgetItem(QIcon(pix(ICONS[o["kind"]], 16, RED)), o["name"])
            if o.get("primary_only"):
                entry.setText(o["name"] + tr(" · основная группа"))
            entry.setToolTip(o["dn"])
            entry.setData(Qt.UserRole, o)
            listing.addItem(entry)
        col.addWidget(listing, 1)
        controls, bar = box(False, 8)
        add = button(tr(" Назначить") if key == "delegates" else tr(" Добавить"), "tool", "add")
        remove = button(tr(" Отозвать") if key == "delegates" else tr(" Убрать"), "tool", "delete", RED)
        remove.setEnabled(False)
        editable = not obj["readonly"] or key in ("members","nested","groups")
        add.setEnabled(editable)
        listing.currentItemChanged.connect(lambda item: remove.setEnabled(
            bool(editable and item and item.data(Qt.UserRole).get("id") and not item.data(Qt.UserRole).get("primary_only"))))
        add.clicked.connect(lambda: self.pick_relation(key, obj, rows + ([primary] if primary else [])))
        remove.clicked.connect(lambda: self.relate(key, obj, listing.currentItem().data(Qt.UserRole), False))
        bar.addWidget(add)
        bar.addWidget(remove)
        col.addWidget(controls)

    def pick_relation(self, key, obj, rows):
        kinds = {"groups":["group"], "members":["user","computer","group"], "nested":["group"],
                 "links":["gpo"], "delegates":["user","group"]}[key]
        existing = {o.get("id") for o in rows} | {obj["id"]}
        choices = [o for o in self.items.values() if o["kind"] in kinds and o["id"] not in existing
                   and not (key == "delegates" and o["kind"] == "group" and not o["security"])]
        picker = Picker(self, tr("Выбор объекта"), choices, tr("Далее"))
        if picker.exec():
            self.relate(key, obj, picker.picked, True)
        picker.deleteLater()

    def relate(self, key, obj, related, adding):
        if key == "groups":
            obj, related = related, obj
        op, message = {
            "delegates": (("delegate", tr("Разрешить сброс паролей пользователей во вложенных объектах OU")),
                          ("revoke", tr("Отозвать делегирование сброса паролей"))),
            "links": (("link", tr("Привязать политику к OU с наивысшим порядком приоритета")),
                      ("unlink", tr("Удалить связь с политикой"))),
        }.get(key, (("add_member", tr("Добавить участника в группу")),
                    ("remove_member", tr("Исключить участника из группы"))))[0 if adding else 1]
        if ask(self, message, obj["dn"] + "\n\n" + related["dn"], tr("Подтвердить"), True):
            self.write(obj, op, {"target": related["id"]}, self.selection["id"])

    def act(self, op):
        if op == "refresh":
            return self.refresh()
        if self.loading or not self.allowed(op) or not self.items:
            return
        obj = self.selection
        kind = self.kind
        containers = {o["id"]: o["dn"] for o in self.items.values()
                      if o["kind"] in ("root","ou") or o["dn"] in self.defaults.values()}
        if op in ("groups","members"):
            self.tabs.setCurrentIndex(1 if kind != "group" or op == "members" else 3)
            return
        if op in ("delegate", "link"):
            self.tabs.setCurrentIndex(2 if op == "delegate" else 1)
            key = "delegates" if op == "delegate" else "links"
            rows = [o for o in self.items.values() if o["sid" if key == "delegates" else "dn"] in obj[key]]
            return self.pick_relation(key, obj, rows)
        if op in ("create", "edit"):
            location = self.branch if kind == "ou" and self.branch in containers else next(
                (k for k, dn in containers.items() if dn == self.defaults.get(kind)), None)
            form = Properties(self, kind, containers, obj if op == "edit" else None, location)
        elif op == "move":
            choices = [self.items[k] for k, path in containers.items() if path != obj["parent"]
                       and k != obj["id"] and not path.casefold().endswith("," + obj["dn"].casefold())]
            form = Picker(self, tr("Переместить в…"), choices, tr("Переместить"), obj["dn"])
        elif op in ("password", "rename"):
            title = ACTIONS[op][0]
            form = Form(self, title, title, True)
            form.note(obj["dn"])
            if kind == "computer":
                form.note(tr("Операция может нарушить доверие машины к домену. Потребуется повторное присоединение. Имя в ОС автоматически не изменяется."), RED)
            if op == "password":
                form.passwords()
                if kind == "user" and not obj["never"]:
                    form.flag("must", tr("Сменить пароль при следующем входе"), True)
            else:
                form.field("name", tr("Новое имя"), obj["name"])
                if kind == "user":
                    form.note(tr("Изменятся CN, логин и UPN учётной записи."))
        else:
            title = ACTIONS[op][0]
            text = obj["dn"]
            if op == "delete":
                text += tr("\n\nБудет удалён один объект из домена. Отменить удаление в SADM нельзя.")
            if not ask(self, title + " · " + obj["name"], text, title, op in ("delete","disable","unprotect")):
                return
            return self.write(obj, op, {})
        if form.exec():
            values = {"target":form.picked["id"]} if op == "move" else form.values
            if op == "edit":
                values = {k:v for k,v in values.items() if v != obj.get(k) and not (v is None and not obj.get(k))}
            if op == "edit" and not values:
                self.info(tr("Свойства не изменились."))
            else:
                self.write(obj, op, values)
        form.deleteLater()

    def write(self, obj, op, values, focus=None):
        if current["extra_confirm"] and not ask(self,tr("Подтверждение"),
                tr("Применить изменения в каталоге домена ") + self.realm + "?", tr("Применить"), True):
            return
        path = "directory/" + (self.kind if op == "create" else obj["kind"])
        verb = "POST"
        if op != "create":
            path += "/" + obj["id"]
            if op == "delete":
                verb, path, values = "DELETE", path + "?version=" + str(obj["version"]), None
            else:
                values.update(version=obj["version"])
                if op == "edit":
                    verb = "PATCH"
                else:
                    path += "/actions"
                    values["action"] = op
        self.loading = True
        self.split.setEnabled(False)
        self.info(tr("Сохранение изменений…"))

        def done(reply):
            self.loading = False
            self.split.setEnabled(True)
            if isinstance(reply, ClientError):
                self.info(str(reply) + tr("  ·  Обновите список перед повтором."), RED)
                return
            self.recorded.emit(op)
            if op in ("create", "rename"):
                self.tab = 0
                self.search.blockSignals(True)
                self.search.clear()
                self.search.blockSignals(False)
                self.filters.blockSignals(True)
                self.filters.setCurrentIndex(0)
                self.filters.blockSignals(False)
            self.refresh(focus or reply.get("id"), tr("Изменения сохранены в Samba AD."))

        self.request.emit(verb, path, values, done)
