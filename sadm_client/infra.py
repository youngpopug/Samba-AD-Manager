"""Authenticated infrastructure workspace. Keep samples only for this sign-in."""
from .i18n import tr, catalog
from collections import defaultdict, deque
from datetime import datetime
from urllib.parse import urlencode

from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtGui import QIcon, QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHeaderView, QLineEdit,
                               QScrollArea, QSizePolicy, QSplitter, QTabBar, QTableWidget,
                               QTableWidgetItem, QTabWidget, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from .preferences import formatted, current
from .theme import styled,ink
from .forms import ask
from .directory import compact, pretty, clear_layout
from .infra_actions import Actions, FLAGS, SETTINGS, OPTIONS, SWITCH
from .network import ClientError
from .theme import WHITE, GREEN, MUTED, RED, button, icon, label, pix, box, rule

SECTIONS = catalog({
    5: ("policies", "Создание и управление объектами групповой политики домена", "file", []),
    6: ("dns", "Управление зонами и ресурсными записями домена", "globe",
        ["Зоны DNS", "Переадресация", "Условные пересылки", "Корневые подсказки", "Журнал"]),
    7: ("controllers", "Контроллеры, роли и службы Samba AD", "server", []),
    8: ("replication", "Входящая репликация Active Directory", "sync",
        ["Обзор", "Связи репликации", "Топология", "Журнал", "Настройки"]),
    9: ("fsmo", "Просмотр и управление операционными ролями домена", "flag", []),
    10: ("security", "Права доступа, разрешения и политики домена", "shield",
         ["Разрешения", "Привилегированные группы", "Политики безопасности", "Аудит доступа", "Рекомендации"]),
    11: ("backups", "Полные и инкрементальные копии Samba AD", "db",
         ["Резервные копии", "Расписание", "Политика хранения", "Восстановление", "Проверка целостности"]),
    12: ("diagnostics", "Проверка служб и компонентов Samba AD", "pulse",
         ["Результаты", "Тесты", "Службы", "Сеть", "Журнал", "Отчёт"]),
})
GOLD = "#ffbf57"
COLORS = dict(ok=GREEN, warn=GOLD, error=RED, neutral=MUTED)
STATUS = catalog(dict(ok="Успешно", warn="Внимание", error="Ошибка", neutral="Нет партнёров"))


def uptime_text(seconds):
    if seconds is None:
        return "—"
    return tr('{0} д {1} ч {2} мин').format(seconds // 86400, seconds // 3600 % 24, seconds // 60 % 60)


def moment(value,seconds=True):
    return formatted(datetime.fromisoformat(value),seconds) if value else "—"


def flow(widget, horizontal=False):
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setWidget(widget)
    if horizontal:
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFixedHeight(max(45, widget.sizeHint().height() + 10))
    return scroll


def paragraph(col, text, color=WHITE, size=13):
    w = label(str(text), size, color)
    w.setTextInteractionFlags(Qt.TextSelectableByMouse)
    w.setWordWrap(True)
    w.setMinimumWidth(0)
    w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    col.addWidget(w)
    return w


def field(col, title, value, color=WHITE):
    col.addWidget(label(title, 12, MUTED))
    paragraph(col, value if value not in ("", None) else "—", color, 14)


def add_button(row, text, symbol, slot, primary=False):
    b = button(" " + text, "create" if primary else "tool", symbol, WHITE if primary else RED, 16)
    b.clicked.connect(lambda: slot())
    row.addWidget(b)
    return b


class InfraPage(QWidget, Actions):
    request = Signal(str, str, object, object)
    recorded = Signal(str)
    navigate = Signal(int)
    checks_ready = Signal(object)
    store = None

    def __init__(self, identity, directory):
        super().__init__()
        self.identity, self.directory = identity, directory
        self.serial = self.detail_serial = 0
        self.section = ""
        self.selected = None
        self.busy = False
        self.history = defaultdict(lambda: deque(maxlen=150))
        self.schedule = QTimer(self)
        self.schedule.timeout.connect(self.scheduled_check)
        self.diagnosing = False
        self.outer = QVBoxLayout(self)
        self.outer.setContentsMargins(0, 0, 0, 0)
        self.outer.setSpacing(6)
        self.notice = compact("", 1100, 13)
        self.outer.addWidget(self.notice)
        self.content, self.body = box(True, 9)
        self.outer.addWidget(self.content, 1)
        self.notice.hide()

    def message(self, text="", color=MUTED):
        self.notice.setText(text)
        self.notice.setToolTip(text)
        styled(self.notice,f"font-size:13px;color:{color}")
        self.notice.setVisible(bool(text))

    def deactivate(self):
        self.serial += 1
        self.detail_serial += 1
        self.section = ""

    def activate(self, index, quick=False):
        self.index = index
        self.section, _, self.symbol, self.subs = SECTIONS[index]
        self.zone = self.object_id = ""
        self.sub = 0
        if current["restore_tabs"] and self.store and self.subs and not quick:
            self.sub = min(len(self.subs)-1,int(self.store.read("tab."+self.section,"0")))
        self.focus = self.query = self.filter_text = ""
        self.page = 0
        self.sort_column, self.desc = -1, False
        self.selected = None
        self.data = {}
        clear_layout(self.body)
        self.refresh(quick=quick)

    def refresh(self, quick=False, message=""):
        if not self.section:
            return
        self.serial += 1
        self.detail_serial += 1
        serial, section = self.serial, self.section
        self.message(tr("Получение данных с ") + self.identity["controller"] + "…")
        self.content.setEnabled(False)
        params = {}
        if section == "security" and self.object_id:
            params["object_id"] = self.object_id
        if section == "dns":
            params["zone"] = "rootdnsservers" if self.sub == 3 else self.zone
        path = "infra/" + section + ("?" + urlencode(params) if params else "")

        def received(reply):
            if serial != self.serial:
                return
            self.content.setEnabled(True)
            if isinstance(reply, ClientError):
                clear_layout(self.body)
                self.message(str(reply) + tr("   ·   Повторить — F5"), RED)
                add_button(self.body, tr("Повторить запрос"), "sync", self.refresh)
                self.body.addStretch()
                if section == "security":
                    self.object_id = ""
                if section == "dns":
                    self.zone, self.sub = "", 0
                return
            self.data = reply
            self.message(message, GREEN)
            if section == "dns" and self.sub != 3:
                self.zone = reply["zone"]
            if section == "diagnostics":
                self.log_checks(reply)
            elif section == "replication":
                r = reply["replication"]
                self.log(section, tr(r["note"]), r["status"])
            self.render()
            if quick and section == "backups" and not self.data.get("job"):
                QTimer.singleShot(0, self, lambda: self.new_backup() if serial == self.serial else None)
            if quick and section == "policies":
                QTimer.singleShot(0, self, lambda: self.policy_form() if serial == self.serial else None)
        self.request.emit("GET", path, None, received)

    def log(self, section, text, status="ok"):
        self.history[section].appendleft(dict(when=datetime.now().astimezone().isoformat(),
                                              name=text, status=status))

    def log_checks(self, result):
        self.checks_ready.emit(result)
        self.recorded.emit("diagnostics")
        for r in result["items"]:
            self.log("diagnostics", tr(r["name"]) + " · " + tr(r["note"]), r["status"])

    def scheduled_check(self):
        if self.diagnosing:
            return
        if self.section == "diagnostics":
            self.refresh()
            return
        self.diagnosing = True

        def done(reply):
            self.diagnosing = False
            if isinstance(reply, ClientError):
                self.log("diagnostics", str(reply), "error")
            else:
                self.log_checks(reply)
        self.request.emit("GET", "infra/diagnostics", None, done)

    def post(self, payload, message=None):
        if message is None:
            message = tr("Изменения сохранены")
        if self.busy:
            return
        if current["extra_confirm"] and not ask(self,tr("Подтверждение"),
                tr("Передать изменения контроллеру ") + self.identity["controller"] + "?", tr("Применить"), True):
            return
        section, serial = self.section, self.serial
        self.busy = True
        self.content.setEnabled(False)
        self.message(tr("Выполнение операции…"))

        def received(reply):
            self.busy = False
            ok = not isinstance(reply, ClientError)
            self.log(section, message if ok else str(reply), "ok" if ok else "error")
            if ok:
                self.recorded.emit(section)
            if serial != self.serial:
                if ok and self.section == section:
                    self.refresh(message=message)
                return
            self.content.setEnabled(True)
            if not ok:
                self.message(str(reply), RED)
                return
            self.focus = reply.get("id", "")
            if section == "backups" and reply.get("queued"):
                self.pending_job = dict(id=self.focus, action=payload["action"])
            if section == "dns":
                self.zone = "" if payload["action"] == "zone_delete" else payload["zone"]
                self.focus = payload.get("name", "")
            self.query = self.filter_text = ""
            self.refresh(message=message)
        self.request.emit("POST", "infra/" + section, payload, received)

    def switch(self, index):
        if index == self.sub or index < 0:
            return
        old, self.sub = self.sub, index
        if current["restore_tabs"] and self.store:
            self.store.write("tab."+self.section,str(index))
        self.query = self.filter_text = self.focus = ""
        self.page, self.sort_column, self.desc = 0, -1, False
        self.message()
        if self.section == "dns" and 3 in (old, index):
            self.refresh()
        else:
            self.render()

    def render(self):
        self.detail_serial += 1
        clear_layout(self.body)
        self.selected = None
        self.detail = {}
        self.actions = {}
        self.layout_mode = self.section
        if self.section in ("controllers", "replication", "diagnostics", "fsmo", "security", "backups"):
            self.metrics()
        if self.subs:
            tabs = QTabBar()
            tabs.setUsesScrollButtons(True)
            for s in self.subs:
                tabs.addTab(s)
            tabs.setCurrentIndex(self.sub)
            tabs.currentChanged.connect(self.switch)
            self.body.addWidget(tabs)
        tools, self.toolbar = box(False, 6)
        self.build_toolbar()
        self.toolbar.addStretch()
        self.body.addWidget(flow(tools, True))
        if self.section == "dns" and self.sub in (1, 2):
            self.forwarding()
            return
        if self.section == "replication" and self.sub in (0, 2):
            self.topology()
        splitter = QSplitter()
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(10)
        if self.section == "security" and self.sub == 0:
            splitter.addWidget(self.security_tree())
        if self.section == "dns" and self.sub == 0:
            splitter.addWidget(self.zones())
        center, col = box(True, 8, (11, 11, 11, 10), "sheet")
        center.setMinimumWidth(275)
        self.rows, self.columns = self.dataset()
        self.build_table(col)
        splitter.addWidget(center)
        self.relations = None
        if self.section == "policies":
            self.links_box, self.relations = box(True, 8, (9, 12, 9, 12), "sheet")
            self.links_box.setMinimumWidth(222)
            splitter.addWidget(self.links_box)
        right, self.props = box(True, 11, (13, 14, 13, 12), "sheet")
        right.setMinimumWidth(240)
        splitter.addWidget(right)
        if self.section == "policies":
            splitter.setSizes([620, 320, 400])
        else:
            splitter.setSizes(([205] if splitter.count() == 3 else []) + [650, 355])
        self.body.addWidget(splitter, 1)
        if self.section == "fsmo":
            self.distribution()
        if self.section == "controllers":
            self.owners()
        self.fill()

    def metrics(self):
        data = self.data
        checks = data.get("items", [])
        if self.section == "diagnostics":
            errors = sum(x["status"] == "error" for x in checks)
            warnings = sum(x["status"] == "warn" for x in checks)
            tiles = [("pulse", tr("Проверок"), len(checks), WHITE),
                     ("check", tr("Успешно"), sum(x["status"] == "ok" for x in checks), GREEN),
                     ("info", tr("Предупреждения"), warnings, GOLD), ("off", tr("Ошибок"), errors, RED),
                     ("clock", tr("Последняя проверка"), moment(data["checked"]).split(" ",1)[1], WHITE)]
        else:
            rep = data["replication"]
            state = rep["status"]
            nodes = data["count"]
            tiles = [("server", tr("Контроллеры"), nodes, WHITE),
                     ("sync", tr("Репликация"), STATUS[state], COLORS[state])]
            if self.section == "controllers":
                tiles.extend([("roles", tr("Роли FSMO"), sum(len(x["roles"]) for x in checks), WHITE),
                              ("pulse", tr("Версия Samba"), self.identity["samba_version"], WHITE)])
            else:
                tiles.extend([("domain", tr("Входящие связи"), len(rep["links"]), WHITE),
                              ("clock", tr("Проверено"), moment(data["checked"]).split(" ",1)[1], WHITE)])
        self.draw_tiles(tiles)

    def draw_tiles(self, tiles):
        strip, row = box(False, 10)
        for symbol, title, value, color in tiles:
            tile, line = box(False, 11, (14, 10, 10, 10), "card")
            line.addWidget(icon(symbol, 25, RED if color == WHITE else color))
            t, v = box(True, 3)
            v.addWidget(compact(str(value), 240, 17, color, 600))
            v.addWidget(compact(title, 240, 12, MUTED))
            line.addWidget(t, 1)
            row.addWidget(tile, 1)
        self.body.addWidget(strip)

    def zones(self):
        w, col = box(True, 9, (8, 12, 8, 10), "sheet")
        w.setMinimumWidth(128)
        col.addWidget(label(tr(" Структура DNS"), 15, WHITE, 600))
        tree = QTreeWidget()
        tree.setHeaderHidden(True)
        tree.setIndentation(14)
        tree.setMinimumWidth(100)
        for reverse in (False, True):
            root = QTreeWidgetItem(tree, [tr("Обратные зоны") if reverse else tr("Прямые зоны")])
            root.setFlags(Qt.ItemIsEnabled)
            root.setIcon(0, QIcon(pix("globe", 16)))
            for z in self.data["zones"]:
                zone = z["name"]
                if zone == "rootdnsservers" or zone.endswith((".in-addr.arpa", ".ip6.arpa")) != reverse:
                    continue
                node = QTreeWidgetItem(root, [zone])
                node.setIcon(0, QIcon(pix("folder", 16, RED)))
                node.setToolTip(0, zone)
                if zone == self.zone:
                    tree.setCurrentItem(node)
            root.setExpanded(True)
        def change(node):
            if node and node.parent() and node.text(0) != self.zone:
                self.zone = node.text(0)
                self.query = self.filter_text = self.focus = ""
                self.page = 0
                self.refresh()
        tree.currentItemChanged.connect(change)
        col.addWidget(tree, 1)
        add_button(col, tr("Новая зона"), "add", self.new_zone)
        current = next((z for z in self.data["zones"] if z["name"] == self.zone), None)
        remove = add_button(col, tr("Удалить зону"), "delete", lambda: self.delete_zone(current))
        remove.setEnabled(bool(current and not current["protected"]))
        return w

    def forwarding(self):
        w, col = box(True, 15, (22, 22, 22, 22), "sheet")
        col.addWidget(label(self.subs[self.sub], 18, WHITE, 600))
        field(col, tr("Контроллер"), self.identity["controller"])
        if self.sub == 1:
            field(col, "dns forwarder · smb.conf", self.data["forwarders"] or tr("Параметр не задан"))
            paragraph(col, tr("Этот параметр относится к встроенному DNS Samba. Для BIND DLZ проверьте настройки BIND."), MUTED)
        else:
            info = self.data.get("conditional")
            if info is None:
                paragraph(col, tr("Сервер не предоставил данные о зонах пересылки по DNS RPC."), GOLD)
            elif not info:
                paragraph(col, tr("Контроллер не сообщил о зонах условной пересылки в AD."))
            for zone in info or []:
                field(col, zone["zone"], ", ".join(zone["servers"]))
            paragraph(col, tr("Правила внешних резолверов, включая BIND, здесь не отображаются."), MUTED)
        col.addStretch()
        self.body.addWidget(flow(w), 1)

    def owners(self):
        strip, row = box(False, 11)
        roles, col = box(True, 6, (16, 12, 16, 12), "card")
        col.addWidget(label(tr("Распределение ролей FSMO"), 16, WHITE, 600))
        for role, dn in self.data["roles"].items():
            host = next((n["host"] for n in self.rows if n["ntds"].lower() == dn.lower()), dn)
            line, group = box(False, 5)
            group.addWidget(compact(role, 170, 13, MUTED), 1)
            group.addWidget(compact(host or tr("Не назначено"), 350), 2)
            col.addWidget(line)
        row.addWidget(roles, 1)
        status, col = box(True, 9, (16, 12, 16, 12), "card")
        col.addWidget(label(tr("Состояние репликации"), 16, WHITE, 600))
        rep = self.data["replication"]
        paragraph(col, tr(rep["note"]), COLORS[rep["status"]])
        paragraph(col, tr("Проверено   ") + moment(self.data["checked"]), MUTED)
        col.addStretch()
        add_button(col, tr("Открыть репликацию"), "sync", lambda: self.navigate.emit(8))
        row.addWidget(status, 1)
        self.body.addWidget(strip)

    def topology(self):
        rep = self.data["replication"]
        strip, row = box(False, 9)
        card, col = box(True, 10, (15, 12, 15, 12), "card")
        col.addWidget(label(tr("Топология репликации"), 16, WHITE, 600))
        links = {x["name"] for x in rep["links"]}
        graph, line = box(False, 9)
        if links:
            line.addWidget(icon("server", 22, RED))
            line.addWidget(label(", ".join(sorted(links)), 13))
            line.addWidget(icon("arrow", 18, COLORS[rep["status"]]))
        line.addWidget(icon("server", 24, RED))
        line.addWidget(label(self.identity["controller"], 14, WHITE, 600))
        line.addStretch()
        col.addWidget(flow(graph, True))
        row.addWidget(card, 6)
        card, col = box(True, 8, (15, 12, 15, 12), "card")
        col.addWidget(label(tr("Разделы каталога"), 16, WHITE, 600))
        paragraph(col, tr(rep["note"]), COLORS[rep["status"]])
        row.addWidget(card, 4)
        self.body.addWidget(strip)

    def dataset(self):
        data = self.data
        s, tab = self.section, self.sub
        if (s, tab) in (("replication", 3), ("diagnostics", 4), ("dns", 4)):
            self.layout_mode = "log"
            return list(self.history[s]), {"when":tr("Время"), "name":tr("Событие сеанса"), "status":tr("Результат")}
        if s == "dns":
            return data["items"], {"name":tr("Имя"), "record":tr("Тип"), "value":tr("Значение"), "ttl":tr("TTL, с")}
        if s == "policies":
            return data["items"], {"name":tr("Имя GPO"), "flags":tr("Состояние"), "changed":tr("Изменено"), "description":tr("Описание")}
        if s == "controllers":
            return data["items"], {"host":tr("Контроллер"), "ip":tr("IP-адрес"), "site":tr("Сайт"), "roles":"FSMO",
                                   "software":tr("Версия"), "ms":"LDAP"}
        if s == "diagnostics":
            rows = data["items"]
            if tab == 1:
                rows = [r for r in rows if r["group"] not in ("Сеть", "Службы")]
            if tab == 2:
                rows = data["services"]
            if tab == 3:
                rows = [r for r in rows if r["group"] == "Сеть" or r["name"] in ("DNS", "Kerberos", "SMB", "LDAP")]
            cols = {"name":tr("Проверка"), "group":tr("Категория"), "status":tr("Результат"), "ms":tr("Отклик")}
            if tab == 5:
                cols = {"name":tr("Проверка"), "status":tr("Результат"), "note":tr("Подробности")}
            return rows, cols
        if tab == 4:
            self.layout_mode = "sites"
            return data["sites"], {"name":tr("Межсайтовая связь"), "minutes":tr("Интервал, мин"), "sites":tr("Сайты")}
        if tab == 2:
            self.layout_mode = "nodes"
            return data["nodes"], {"name":tr("Контроллер"), "host":tr("Имя DNS"), "site":tr("Сайт")}
        links = [dict(x, status=("error" if x["code"] or x["failures"] or not x["sync"]
                                 else "ok" if x["success"] else "warn")) for x in data["replication"]["links"]]
        return links, {"name":tr("Источник"), "nc":tr("Раздел (NC)"), "success":tr("Последний успех"), "status":tr("Результат")}

    def build_toolbar(self):
        t = self.toolbar
        def put(key, text, symbol, slot, primary=False):
            self.actions[key] = add_button(t, text, symbol, slot, primary)
        if self.section == "policies":
            put("new", tr("Создать GPO"), "add", self.policy_form, True)
            put("edit", tr("Изменить"), "edit", lambda: self.policy_form("edit"))
            put("delete", tr("Удалить"), "delete", self.delete_policy)
            put("copy", tr("Копировать"), "file", lambda: self.policy_form("copy"))
            put("import", tr("Импорт"), "folder", self.import_policy)
            put("export", tr("Экспорт"), "arrow", self.export_policy)
        elif self.section == "dns" and not self.sub:
            put("new", tr("Создать запись"), "add", self.record_form, True)
            self.actions["new"].setEnabled(bool(self.zone))
            put("edit", tr("Изменить"), "edit", lambda: self.record_form("edit"))
            put("delete", tr("Удалить"), "delete", self.delete_record)
            put("copy", tr("Копировать"), "file", lambda: self.record_form("copy"))
        elif self.section == "controllers":
            put("join", tr("Добавить DC"), "add", self.join, True)
            put("edit", tr("Изменить"), "edit", self.edit_controller)
            put("diagnose", tr("Диагностика"), "pulse", lambda: self.navigate.emit(12))
        elif self.section == "replication":
            if self.sub in (0, 1):
                put("sync", tr("Запустить сейчас"), "sync", self.sync, True)
            if self.sub == 4:
                put("interval", tr("Интервал"), "clock", self.interval, True)
            put("kcc", tr("Пересчитать топологию"), "domain", self.kcc)
            put("diagnose", tr("Диагностика"), "pulse", lambda: self.navigate.emit(12))
        elif self.section == "diagnostics":
            put("run", tr("Запустить проверку"), "pulse", self.refresh, True)
            put("schedule", self.schedule_title(), "clock", self.set_schedule)
            put("report", tr("Сохранить отчёт"), "file", self.save_report)
            t.addWidget(label(tr('  Выполнено за {0} с').format(self.data['duration']), 13, MUTED))
            return
        put("refresh", tr("Обновить"), "sync", self.refresh)

    def build_table(self, col):
        line, row = box(False, 8)
        self.search = QLineEdit()
        self.search.setObjectName("search")
        self.search.setPlaceholderText(tr("Поиск по ") + self.data["zone"] if self.section == "dns" and not self.sub
                                       else tr("Поиск по таблице…"))
        self.search.setClearButtonEnabled(True)
        self.search.setText(self.query)
        self.search.textChanged.connect(self.filter)
        row.addWidget(self.search, 1)
        self.category = next((x for x in ("record", "flags", "status", "effect", "area", "site") if x in self.columns), "")
        filters = QComboBox()
        filters.addItem(tr("Все"), "")
        for text in sorted({self.value(r, self.category) for r in self.rows if self.category}):
            filters.addItem(text, text)
        filters.setCurrentIndex(max(0, filters.findData(self.filter_text)))
        self.filter_text = filters.currentData()
        filters.currentIndexChanged.connect(lambda: self.filter(self.query, filters.currentData()))
        filters.setMaximumWidth(185)
        if self.category:
            row.addWidget(filters)
        col.addWidget(line)
        self.table = table = QTableWidget(0, len(self.columns))
        table.setHorizontalHeaderLabels(list(self.columns.values()))
        table.setShowGrid(False)
        table.setWordWrap(False)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(32 if current["density"]=="compact" else 40)
        h = table.horizontalHeader()
        h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        h.setMinimumSectionSize(80)
        h.setSectionResizeMode(QHeaderView.Interactive)
        for i, key in enumerate(self.columns):
            if key == ("value" if self.layout_mode == "dns" else "name" if "name" in self.columns else "host"):
                h.setSectionResizeMode(i, QHeaderView.Stretch)
            else:
                h.resizeSection(i, dict(ttl=82, record=85, changed=147, ms=94, flags=142, ip=133,
                                        mode=162, effect=116,rights=160,scope=138,count=110,size=100,policy_value=120,
                                        roles=112, software=117, site=122, success=166, when=161,
                                        status=128, note=230, nc=176).get(key, 142))
        h.sectionClicked.connect(self.sort)
        table.itemSelectionChanged.connect(self.selection_change)
        col.addWidget(table, 1)
        self.empty = label(tr("Нет записей"), 15, MUTED)
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setWordWrap(True)
        col.addWidget(self.empty, 1)
        footer, row = box(False, 7)
        self.counter = label("", 13, MUTED)
        row.addWidget(self.counter)
        row.addStretch()
        self.prev = add_button(row, "", "back", lambda: self.turn(-1))
        self.page_no = label("", 13)
        row.addWidget(self.page_no)
        self.next = add_button(row, "", "arrow", lambda: self.turn(1))
        col.addWidget(footer)

    def value(self, r, k):
        v = r.get(k)
        if self.section == "diagnostics" and k in ("name","note","group") and v:
            return tr(v)
        if k == "flags":
            return FLAGS.get(v, "—")
        if k == "status":
            return STATUS[v]
        if k == "changed":
            return pretty(r, k)
        if k in ("success", "attempt", "when"):
            return moment(v)
        if k == "ms":
            return tr('{0} мс').format(v) if v is not None else tr("Нет ответа") if self.section == "controllers" else "—"
        if k == "group":
            return v or tr("Службы")
        if isinstance(v, list):
            return ", ".join(v) or "—"
        return str(v) if v not in (None, "") else "—"

    def sort(self, column):
        self.desc = not self.desc if self.sort_column == column else False
        self.sort_column = column
        self.turn(-self.page)

    def filter(self, text, category=None):
        self.query = text
        if category is not None:
            self.filter_text = category
        self.turn(-self.page)

    def turn(self, offset):
        self.page += offset
        self.focus = ""
        self.fill()

    def fill(self):
        query = self.query.strip().casefold()
        rows = [r for r in self.rows if (not self.filter_text or self.value(r, self.category) == self.filter_text)
                and (not query or any(query in self.value(r, k).casefold() for k in self.columns))]
        if self.sort_column in range(len(self.columns)):
            key = list(self.columns)[self.sort_column]
            def order(r):
                return r.get(key) or 0 if key in ("ttl", "minutes", "ms", "size") else self.value(r, key).casefold()
            rows.sort(key=order, reverse=self.desc)
            self.table.horizontalHeader().setSortIndicator(self.sort_column,
                                        Qt.DescendingOrder if self.desc else Qt.AscendingOrder)
            self.table.horizontalHeader().setSortIndicatorShown(True)
        idx = next((i for i, r in enumerate(rows) if self.focus and self.focus in (r.get("id"), r.get("name"))), None)
        limit = current["page_size"]
        pages = max(1, (len(rows)+limit-1)//limit)
        self.page = idx//limit if idx is not None else min(pages-1, max(0, self.page))
        offset = self.page*limit
        self.visible = rows[offset:offset+limit]
        self.prev.setEnabled(self.page > 0)
        self.next.setEnabled(self.page < pages-1)
        self.page_no.setText(f"{self.page+1} / {pages}")
        self.counter.setText(tr('{0}–{1} из {2}').format(offset + 1, offset + len(self.visible), len(rows)) if rows else tr("0 записей"))
        self.table.blockSignals(True)
        self.table.clearSelection()
        self.table.setRowCount(len(self.visible))
        for i, r in enumerate(self.visible):
            for j, k in enumerate(self.columns):
                text = self.value(r, k)
                cell = QTableWidgetItem(text)
                cell.setToolTip(text)
                if j == 0:
                    cell.setIcon(QIcon(pix(self.symbol, 16, MUTED)))
                if k in ("flags", "status", "ms"):
                    color = COLORS.get(r.get("status"), GREEN)
                    if k == "flags" and r["flags"]:
                        color = RED if r["flags"] == 3 else GOLD
                    if k == "ms" and self.section == "controllers" and r["ms"] is None:
                        color = RED
                    cell.setForeground(QColor(ink(color)))
                self.table.setItem(i, j, cell)
        self.table.setVisible(bool(rows))
        self.empty.setVisible(not rows)
        if not rows and self.layout_mode == "replication":
            self.empty.setText(tr(self.data["replication"]["note"]))
        if rows:
            self.table.selectRow(idx % limit if idx is not None else 0)
        self.table.blockSignals(False)
        self.selection_change()

    def selection_change(self):
        self.detail_serial += 1
        serial = self.detail_serial
        i = self.table.currentRow()
        self.selected = r = self.visible[i] if 0 <= i < len(self.visible) else None
        self.focus = (r or {}).get("id", "")
        self.detail = {}
        self.properties()
        if r and self.layout_mode == "policies":
            def received(reply):
                if serial != self.detail_serial:
                    return
                if isinstance(reply, ClientError):
                    self.message(str(reply), RED)
                    return
                if reply["item"]["version"] != r["version"]:
                    self.message(tr("Политика уже изменена. Нажмите F5."), GOLD)
                    return
                self.detail = reply
                self.properties()
            self.request.emit("GET", "infra/policies?policy=" + r["id"], None, received)

    def tab(self, title):
        page, col = box(True, 7, (4, 9, 8, 8))
        self.tab_group.addTab(flow(page), title)
        return col

    def properties(self):
        clear_layout(self.props)
        r, mode = self.selected, self.layout_mode
        mutable = bool(r and not r.get("protected") and r.get("editable", True))
        for key in ("edit", "delete", "copy", "export", "sync", "interval"):
            if key in self.actions:
                enabled = mutable
                if key == "sync":
                    enabled = bool(r and r["sync"])
                if mode == "policies":
                    if key in ("copy", "export"):
                        enabled = bool(r and self.detail and self.detail["gpt"] == r["number"])
                    elif key == "edit":
                        enabled = mutable and bool(self.detail)
                self.actions[key].setEnabled(enabled)
        title, header = box(False, 10)
        header.addWidget(icon(self.symbol, 26, RED))
        name = (r or {}).get("name") or self.identity["controller"]
        header.addWidget(compact(name, 340, 17, WHITE, 600), 1)
        self.props.addWidget(title)
        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        self.tab_group = self.tabs
        if self.relations is not None:
            clear_layout(self.relations)
        self.props.addWidget(self.tabs, 1)
        info = self.tab(tr("Свойства"))
        if not r:
            paragraph(info, tr(self.data["replication"]["note"]) if mode == "replication" else tr("Выберите запись в таблице."), MUTED)
        elif mode == "policies":
            self.policy_details(r, info)
        elif mode == "dns":
            for k, caption in self.columns.items():
                field(info, caption, self.value(r, k))
            field(info, tr("Зона"), self.data["zone"])
            field(info, tr("Создано"), pretty(r, "created"))
            field(info, tr("Изменено"), pretty(r, "changed"))
            rep = self.tab(tr("Репликация"))
            current = next(z for z in self.data["zones"] if z["name"] == self.data["zone"])
            field(rep, tr("Раздел AD"), current["partition"])
            field(rep, tr("Версия узла · uSNChanged"), r["version"])
            add_button(rep, tr("Связи репликации"), "sync", lambda: self.navigate.emit(8))
            rep.addStretch()
        elif mode == "controllers":
            for k in ("host", "ip", "site", "software"):
                field(info, self.columns[k], self.value(r, k))
            field(info, tr("Глобальный каталог"), tr("Да") if r["gc"] else tr("Нет"))
            field(info, tr("Режим"), tr("Только чтение") if r["readonly"] else tr("Чтение и запись"))
            field(info, tr("Описание"), r["description"])
            if r["local"]:
                field(info, tr("Время работы сервера"), uptime_text(self.data["uptime"]))
            for caption, text in [(tr("Роли FSMO"), self.value(r, "roles")),
                                  (tr("Репликация"), tr(self.data["replication"]["note"]) if r["local"] else
                                   tr("Входящих разделов на текущем DC от этого партнёра — ") +
                                   str(sum(x["name"] == r["host"] for x in self.data["replication"]["links"])))]:
                col = self.tab(caption)
                paragraph(col, text)
                col.addStretch()
            col = self.tab(tr("Службы"))
            if r["local"]:
                for s in self.data["services"]:
                    field(col, s["name"], STATUS[s["status"]], COLORS[s["status"]])
            else:
                field(col, "TCP 389", self.value(r, "ms"))
                paragraph(col, tr("Для всех проверок подключитесь к SADM на выбранном DC."), MUTED)
            col.addStretch()
        elif mode == "sites":
            field(info, tr("Интервал в минутах"), r["minutes"])
            for site in r["sites"]:
                field(info, tr("Сайт"), site)
        elif mode == "nodes":
            field(info, tr("Имя DNS"), r["host"])
            field(info, tr("Сайт"), r["site"])
            field(info, tr("Объект NTDS"), r["ntds"])
        elif mode == "replication":
            field(info, tr("Источник"), r["name"])
            field(info, tr("Назначение"), self.data["controller"])
            field(info, tr("Раздел"), r["nc"])
            field(info, tr("Состояние"), STATUS[r["status"]], COLORS[r["status"]])
            stats = self.tab(tr("Статистика"))
            for dest in (info, stats):
                field(dest, tr("Последняя попытка"), moment(r["attempt"]))
                field(dest, tr("Успешная синхронизация"), moment(r["success"]))
            field(stats, tr("Ошибок подряд"), r["failures"])
            field(stats, tr("Код DRS"), f'{r["code"]} · {r["result"]}')
            if r["code"]:
                field(info, tr("Ошибка DRS"), f'{r["code"]} · {r["result"]}', RED)
            stats.addStretch()
        elif mode == "log":
            field(info, tr("Время"), moment(r["when"]))
            field(info, tr("Событие"), r["name"])
            field(info, tr("Результат"), STATUS[r["status"]], COLORS[r["status"]])
        elif mode == "diagnostics":
            field(info, tr("Проверка"), r["name"])
            field(info, tr("Результат"), STATUS[r["status"]], COLORS[r["status"]])
            field(info, tr("Подробности"), tr(r["note"]))
            field(info, tr("Контроллер"), self.data["controller"])
            if r["status"] != "ok":
                field(info, tr("Рекомендации"), self.advice(r))
            add_button(info, tr("Повторить проверку"), "pulse", self.refresh)
            add_button(info, tr("Репликация"), "sync", lambda: self.navigate.emit(8))
        info.addStretch()
        for key in ("edit", "copy", "sync", "diagnose", "export"):
            action = self.actions.get(key)
            if action and action.isEnabled():
                add_button(self.props, action.text().strip(),
                           {"edit":"edit", "copy":"file", "sync":"sync", "diagnose":"pulse", "export":"arrow"}[key],
                           action.click)

    def policy_details(self, r, info):
        targets = self.data["targets"]
        key = r["dn"].lower()
        bound = [x for x in targets if key in x["links"]]
        field(info, tr("Состояние"), FLAGS.get(r["flags"]))
        field(info, tr("Описание"), r["description"])
        field(info, tr("Создано"), pretty(r, "created"))
        field(info, tr("Изменено"), pretty(r, "changed"))
        field(info, tr("GUID политики"), r["guid"])
        field(info, tr("Путь SYSVOL"), r["path"])
        if r["protected"]:
            paragraph(info, tr("Защищённая политика"), GOLD)
        params = self.tab(tr("Параметры"))
        if self.detail:
            for k, title in SETTINGS.items():
                field(params, title, SWITCH.get(self.detail["settings"].get(k)))
        params.addStretch()
        impact = self.tab(tr("Влияние"))
        paragraph(impact, tr("Прямые связи. Фильтры и результирующая политика не вычисляются."), MUTED)
        for obj in bound:
            field(impact, OPTIONS[obj["links"][key]], obj["dn"])
        impact.addStretch()
        versions = self.tab(tr("Версии"))
        field(versions, tr("Версия в AD"), r["number"])
        field(versions, tr("Версия в SYSVOL"), self.detail.get("gpt"))
        field(versions, tr("Пользователь"), r["number"] >> 16)
        field(versions, tr("Компьютер"), r["number"] & 65535)
        field(versions, tr("Объект AD"), r["id"])
        versions.addStretch()
        self.tab_group = QTabWidget()
        self.tab_group.setUsesScrollButtons(True)
        self.relations.addWidget(self.tab_group, 1)
        links = self.tab(tr('Связи ({0})').format(len(bound)))
        paragraph(links, tr("Объекты, к которым привязана политика"), MUTED)
        if not r["protected"]:
            add_button(links, tr("Добавить или изменить"), "add", lambda: self.binding(targets))
        for obj in bound:
            links.addWidget(rule())
            field(links, OPTIONS[obj["links"][key]], obj["dn"])
            if not r["protected"]:
                add_button(links, tr("Снять связь"), "delete", lambda obj=obj: self.unbind(obj))
        if not bound:
            paragraph(links, tr("Связей нет"))
        links.addStretch()
        inh = self.tab(tr("Наследование"))
        paragraph(inh, tr("Блокировка влияет на все наследуемые политики выбранного объекта, кроме принудительных."), MUTED)
        add_button(inh, tr("Изменить наследование"), "edit", lambda: self.binding(targets, True))
        for obj in targets:
            if obj["blocked"]:
                field(inh, tr("Заблокировано"), obj["dn"])
        inh.addStretch()
        acl = self.tab(tr("Делегирование"))
        paragraph(acl, tr("Явное право применения политики. Права чтения и доступ других групп сохраняются."), MUTED)
        if not r["protected"]:
            add_button(acl, tr("Делегировать"), "users", self.delegate)
        for sid in self.detail.get("delegates", []):
            entry = next((o for o in self.directory.items.values() if o.get("sid") == sid), None)
            field(acl, tr("Применение GPO"), entry["name"] if entry else sid)
            if entry and not r["protected"]:
                add_button(acl, tr("Отозвать"), "delete", lambda obj=entry: self.revoke(obj))
        acl.addStretch()
        self.tab_group = self.tabs
        if not self.detail:
            paragraph(info, tr("Чтение SYSVOL…"), MUTED)
        elif self.detail["gpt"] != r["number"]:
            paragraph(info, tr("Версии не совпадают или нет доступа к SYSVOL"), GOLD)
        else:
            info.addWidget(rule())
            count = len(self.detail["settings"])
            field(info, tr("Параметры профиля SADM"), tr('Задано {0} из {1}').format(count, len(SETTINGS)))

    @staticmethod
    def advice(r):
        if r["status"] == "neutral":
            return tr("Для проверки синхронизации нужен второй контроллер.")
        return {"SYSVOL":tr("Проверьте доступ к ресурсу SYSVOL по имени DC и права на каталог Policies."),
                "DNS":tr("Проверьте ответ SOA домена, сетевой порт и настройки DNS Samba."),
                "Kerberos":tr("Проверьте доступность KDC и соответствие realm в krb5.conf."),
                "SMB":tr("Проверьте службу Samba и TCP 445."),
                tr("Репликация"):tr("Откройте входящие связи и проверьте время и код последней попытки."),
                tr("Владельцы FSMO"):tr("Сопоставьте владельцев ролей со списком доступных DC."),
                }.get(r["name"], tr("Проверьте указанный компонент на сервере и повторите тест."))
