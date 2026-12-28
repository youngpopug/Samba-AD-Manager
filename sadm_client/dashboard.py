from .i18n import tr, catalog
from datetime import datetime, timedelta
from PySide6.QtCore import QPointF, Qt, Signal, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QBoxLayout, QButtonGroup, QGridLayout, QHBoxLayout, QLabel,
                               QMenu, QMenuBar, QMessageBox, QScrollArea,
                               QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from .monitor import Monitor
from .settings import SettingsPage
from .preferences import current, number, local
from .theme import styled, ink
from .directory import DirectoryPage, KINDS, HINTS, clear_layout
from .infra import SECTIONS, COLORS, uptime_text
from .admin import AdminPage
from .theme import GREEN, MUTED, RED, WHITE, box, button, icon, label, pix, rule

PAGES = catalog([
    ("home", "Обзор"), ("user", "Пользователи"), ("users", "Группы"),
    ("pc", "Компьютеры"), ("folder", "Подразделения (OU)"), ("file", "Групповые политики (GPO)"),
    ("globe", "DNS"), ("domain", "Контроллеры домена"), ("sync", "Репликация"),
    ("flag", "Роли FSMO"), ("shield", "Безопасность"), ("db", "Резервное копирование"),
    ("pulse", "Диагностика"), ("file", "Журнал событий"), ("gear", "Настройки"),
])
METRICS = catalog([("user", "Пользователей"), ("users", "Групп"), ("pc", "Компьютеров"), ("folder", "Подразделений")])
SERVICES = [("db", "LDAP"), ("shield", "Kerberos"), ("globe", "DNS"),
            ("domain", "SMB"), ("folder", "SYSVOL"), ("sync", "Репликация")]
ACTIONS = catalog([("user", "Создать\nпользователя", 1), ("users", "Создать\nгруппу", 2),
           ("folder", "Создать\nOU", 4), ("file", "Создать\nGPO", 5),
           ("sync", "Проверить\nрепликацию", 8), ("db", "Резервная\nкопия", 11)])


def brief(text, width, size=14, color=WHITE, weight=400):
    w = label(text, size, color, weight)
    w.setText(w.fontMetrics().elidedText(text, Qt.ElideMiddle, width))
    w.setToolTip(text)
    return w


def scroller(w):
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setWidget(w)
    return scroll


class ActivityGraph(QWidget):

    def __init__(self):
        super().__init__()
        self.setMinimumSize(320, 130)
        self.setAccessibleName(tr("Объекты по часу последнего изменения за 24 часа"))
        self.values = []
        self.end = None

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.values:
            p.setPen(QColor(ink(MUTED)))
            p.drawText(self.rect(), Qt.AlignCenter, tr("Нет данных"))
            p.end()
            return
        values = self.values
        maximum = max(4, ((max(values)+3)//4)*4)
        width = 15 + len(str(maximum))*8
        w, h = self.width() - width - 24, self.height() - 37
        p.translate(width, 10)
        f = p.font()
        f.setPixelSize(11)
        p.setFont(f)
        for i in range(5):
            y = int(h * i / 4)
            p.setPen(QColor(ink("#302d34")))
            p.drawLine(0, y, w, y)
            p.setPen(QColor(ink(MUTED)))
            p.drawText(-width, y + 4, str(maximum - i * maximum//4))
        for i in range(7):
            x = int(w * i / 6)
            p.setPen(QColor(ink("#27272f")))
            p.drawLine(x, 0, x, h)
            p.setPen(QColor(ink(MUTED)))
            tick = local(self.end - timedelta(hours=24-i*4))
            p.drawText(x - 14, h + 18, tick.strftime("%H:%M"))
        points = [QPointF((i+0.5)*w/24, h*(1-v/maximum)) for i, v in enumerate(values)]
        path = QPainterPath(points[0])
        for point in points[1:]:
            path.lineTo(point)
        p.setPen(QPen(QColor(ink(RED)), 2))
        p.drawPath(path)
        path.lineTo(w, h)
        path.lineTo(0, h)
        fill = QLinearGradient(0, 0, 0, h)
        fill.setColorAt(0, QColor(230, 36, 54, 199))
        fill.setColorAt(1, QColor(237, 30, 45, 9))
        p.fillPath(path, fill)
        p.setBrush(QColor(ink(RED)))
        for point in points:
            p.drawEllipse(point, 1.5, 1.5)
        p.end()


def card(symbol, heading, note=""):
    w, col = box(True, 12, (14, 13, 14, 14), "card")
    header, row = box(False, 10)
    row.addWidget(icon(symbol, 22, RED))
    row.addWidget(label(heading, 17, WHITE, 600))
    row.addStretch()
    if note:
        row.addWidget(label(note, 12, MUTED))
    col.addWidget(header)
    return w, col, row


class Dashboard(QWidget):
    signout = Signal()
    refresh = Signal()

    def __init__(self, identity, store, monitor=None):
        super().__init__()
        self.store = store
        self.identity = identity
        self.recent_sections = []
        self.count_values = []
        self.realm = identity["realm"]
        self.dc = identity["controller"]
        self.monitor = monitor or Monitor(self)
        if monitor:
            monitor.setParent(self)
            monitor.dashboard = self
        base = QVBoxLayout(self)
        base.setContentsMargins(0, 0, 0, 0)
        base.setSpacing(0)
        self.build_menu(base)
        center, split = box()
        split.addWidget(self.sidebar())
        content, body = box(True, 15, (20, 17, 20, 18))
        top, head = box(False, 12)
        title, header = box(True, 4)
        self.heading = label(tr("Обзор домена"), 28, WHITE, 650)
        self.hint = label(tr("Сводная информация о домене Samba Active Directory"), 14, MUTED)
        header.addWidget(self.heading)
        self.hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        header.addWidget(self.hint)
        self.symbol = QLabel()
        self.symbol.hide()
        head.addWidget(self.symbol)
        head.addWidget(title,1)
        self.status = brief(tr("Подключено к ") + self.dc, 250, 13, GREEN)
        self.connected = icon("check", 20, GREEN)
        head.addWidget(self.connected)
        head.addWidget(self.status)
        account = identity["netbios"] + "\\" + identity["username"]
        user = button("", "user")
        account_row = QHBoxLayout(user)
        account_row.setContentsMargins(12, 9, 12, 9)
        account_row.setSpacing(10)
        account_row.addWidget(icon("user", 19))
        account_row.addWidget(brief(account, 188, 14, WHITE, 500))
        account_row.addWidget(icon("down", 16))
        user.setFixedSize(account_row.sizeHint())
        user.setAccessibleName(account)
        user.setToolTip(account)
        menu = QMenu(user)
        menu.addAction(tr("Выйти из сеанса"), self.signout.emit)
        user.setMenu(menu)
        head.addSpacing(8)
        head.addWidget(user)
        body.addWidget(top)
        self.pages = QStackedWidget()
        self.pages.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Ignored)
        self.pages.addWidget(scroller(self.overview()))
        self.settings = SettingsPage(self)
        self.pages.addWidget(self.settings)
        self.pages.addWidget(self.history())
        self.directory = DirectoryPage(identity)
        self.pages.addWidget(self.directory)
        self.infra = AdminPage(identity, self.directory)
        self.infra.open_object.connect(lambda index, uid: self.select(index, False, uid))
        self.infra.recorded.connect(self.record)
        self.infra.checks_ready.connect(self.monitor.report)
        self.infra.store = self.store
        self.directory.store = self.store
        self.infra.navigate.connect(self.select)
        self.pages.addWidget(self.infra)
        self.overview_timer = QTimer(self)
        self.overview_timer.timeout.connect(self.periodic)
        self.loading = False
        self.directory.totals.connect(self.update_totals)
        self.directory.recorded.connect(self.record)
        self.directory.open_related.connect(lambda kind, uid: self.select(KINDS.index(kind)+1, False, uid))
        body.addWidget(self.pages, 1)
        split.addWidget(content, 1)
        base.addWidget(center, 1)
        bottom, info = box(False, 14, (18, 8, 18, 8), "bottom")
        info.addWidget(icon("shield", 17, GREEN))
        info.addWidget(brief(tr("Домен  ") + self.realm, 192, 13))
        self.host_divider = rule(True)
        info.addWidget(self.host_divider)
        self.footer_host = brief(tr("Контроллер  ") + self.dc, 285, 13)
        self.footer_host.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        info.addWidget(self.footer_host)
        self.version_divider = rule(True)
        info.addWidget(self.version_divider)
        self.footer_version = label("Samba  " + identity["samba_version"], 13)
        info.addWidget(self.footer_version)
        info.addStretch()
        leave = button(tr("  Выйти"), "flat", "exit")
        leave.clicked.connect(self.signout)
        self.bell = button(tr("  Уведомления"),"flat","bell")
        self.bell.clicked.connect(self.settings.alert_history)
        info.addWidget(self.bell)
        info.addWidget(leave)
        base.addWidget(bottom)
        self.settings.applied.connect(self.apply_options)
        self.monitor.changed.connect(self.bell_count)
        self.monitor.feedback.connect(self.notify)
        self.settings.tabs.currentChanged.connect(self.remember_settings)
        self.apply_options()

    def remember_settings(self,index):
        if current["restore_tabs"]:
            self.store.write("settings_tab",str(index))

    def notify(self,text,ok):
        self.bell.setToolTip(text)
        if not self.settings.isVisible():
            self.status.setText(self.status.fontMetrics().elidedText(text,Qt.ElideRight,245))
            self.status.setToolTip(text)
            QTimer.singleShot(5000, self.status, lambda:self.status.setText(tr("Подключено к ")+self.dc))

    def bell_count(self):
        n = self.monitor.unread
        self.bell.setText(tr("  Уведомления") + (f"  ·  {n}" if n else ""))

    def record(self,operation):
        if current["log"]:
            self.store.record(operation)
        self.monitor.record(operation)
        self.directory.cached_at = 0

    def restyle(self):
        index = self.nav.checkedId()
        if index>=0:
            self.symbol.setPixmap(pix(PAGES[index][0],36,RED))
        self.settings.refresh_icons()
        self.graph.update()
        if self.count_values:
            self.update_totals(self.count_values)

    def apply_options(self):
        self.overview_timer.stop()
        if current["auto_refresh"]:
            self.overview_timer.start(current["refresh_interval"]*1000)
        self.directory.apply_options()
        self.hint.setVisible(current["hints"] and self.width()>=1280)
        self.nav.button(14).setToolTip(tr("Настройки клиента и подключения"))
        for b in self.nav.buttons():
            b.setFixedHeight(29 if current["density"]=="compact" else 34)
        self.restyle()

    def periodic(self):
        if self.loading or self.directory.loading or self.infra.busy:
            return
        if self.pages.currentIndex()==0:
            self.load_overview()
        if current["notifications"]:
            keys = {r["event"] for r in current["rules"] if r["enabled"]}
            for section, events in (("controllers", {"dc","dns","delay","replica"}),("backups",{"backup","storage"})):
                if events & keys:
                    self.infra.request.emit("GET","infra/"+section,None,lambda _:None)


    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "tile_row"):
            return
        width = self.width()
        narrow = width < 1280
        self.footer_version.setVisible(width>=1090)
        self.footer_host.setVisible(width>=1010)
        self.host_divider.setVisible(width>=1010)
        self.version_divider.setVisible(width>=1090)
        for w in self.summary_extra:
            w.setVisible(not narrow)
        self.hint.setVisible(not narrow and current["hints"])
        self.connected.setVisible(not narrow)
        self.status.setVisible(not narrow)
        direction = QBoxLayout.TopToBottom if narrow else QBoxLayout.LeftToRight
        self.tile_row.setDirection(direction)
        self.lower_row.setDirection(QBoxLayout.TopToBottom if width < 1160 else QBoxLayout.LeftToRight)
        for w in self.summary_detail:
            w.setVisible(width >= 1040)

    def build_menu(self, base):
        bar = QMenuBar()
        bar.setNativeMenuBar(False)
        domain = bar.addMenu(tr("Домен"))
        domain.addAction(tr("Обзор"), lambda: self.select(0))
        domain.addAction(tr("Сменить сервер…"), self.signout.emit)
        domain.addAction(tr("Выйти из сеанса"), self.signout.emit)
        view = bar.addMenu(tr("Вид"))
        view.addAction(tr("Обновить"), self.refresh.emit, "F5")
        view.addAction(tr("Локальная история"), self.show_history)
        self.favorites = view.addMenu(tr("Избранное"))
        self.recent = view.addMenu(tr("Недавние разделы"))
        view.aboutToShow.connect(self.navigation_menus)
        tools = bar.addMenu(tr("Инструменты"))
        tools.addAction(tr("Диагностика"), lambda: self.select(12))
        tools.addAction(tr("Настройки"), lambda: self.select(14))
        help_menu = bar.addMenu(tr("Справка"))
        help_menu.addAction(tr("О программе"), lambda: QMessageBox.information(
            self, "Samba AD Manager", tr("Samba AD Manager 0.5.1\n\n"
            "Объекты каталога, GPO, DNS, контроллеры, репликация\n"
            "FSMO, безопасность и резервные копии Samba AD.")))
        base.addWidget(bar)

    def navigation_menus(self):
        for menu,indices in ((self.favorites,current["favorites"]),
                             (self.recent,self.recent_sections if current["recent"] else [])):
            menu.clear()
            menu.menuAction().setVisible(bool(indices))
            for idx in indices:
                menu.addAction(PAGES[idx][1],lambda checked=False,n=idx:self.select(n))

    def sidebar(self):
        side, col = box(True, 2, (10, 14, 10, 14), "rail")
        brand, row = box(False, 10, (7, 0, 0, 0))
        row.addWidget(icon("logo", 38))
        text, lines = box(True, 3)
        title = label('Samba <span style="color:#ff3344">AD</span> Manager', 17, WHITE, 650)
        title.setTextFormat(Qt.RichText)
        lines.addWidget(title)
        lines.addWidget(label(tr("Центр управления Samba AD"), 11, MUTED))
        row.addWidget(text)
        row.addStretch()
        col.addWidget(brand)
        col.addSpacing(14)
        status, host = box(False, 12, (12, 8, 10, 8), "badge")
        host.addWidget(icon("server", 27, RED))
        server, fields = box(True, 3)
        fields.addWidget(brief(self.dc, 172, 14, WHITE, 600))
        fields.addWidget(brief("●  " + self.realm, 172, 12, GREEN))
        host.addWidget(server, 1)
        col.addWidget(status)
        col.addSpacing(10)
        self.nav = QButtonGroup(self)
        for i, (symbol, caption) in enumerate(PAGES):
            if i == len(PAGES) - 1:
                col.addSpacing(7)
                col.addWidget(rule())
                col.addSpacing(7)
            item = button("    " + caption, "nav", symbol, size=18)
            item.setFixedHeight(34)
            item.setCheckable(True)
            self.nav.addButton(item, i)
            col.addWidget(item)
        self.nav.button(0).setChecked(True)
        self.nav.idClicked.connect(self.select)
        col.addStretch()
        scroll = scroller(side)
        scroll.setFixedWidth(max(258, side.minimumSizeHint().width() + 10))
        return scroll

    def summary(self):
        w, row = box(False, 18, (20, 17, 20, 17), "status")
        self.summary_extra = []
        self.summary_detail = []
        self.host_info = []
        row.addWidget(icon("server", 43, RED))
        brand, lines = box(True, 5)
        lines.addWidget(brief(self.realm, 220, 21, WHITE, 650))
        lines.addWidget(label("Samba Active Directory", 13))
        row.addWidget(brand, 2)
        for name, value in [(tr("Контроллер домена"), self.dc), (tr("Версия Samba"), self.identity["samba_version"]),
                            (tr("Уровень домена"), "—"), (tr("Время работы"), "—")]:
            line = rule(True)
            row.addWidget(line)
            text, labels = box(True, 6)
            labels.addWidget(label(name, 13, MUTED))
            widget = brief(value, 193, 16, WHITE, 600)
            labels.addWidget(widget)
            row.addWidget(text, 1)
            if value == "—":
                self.host_info.append(widget)
                self.summary_extra.extend([line, text])
            else:
                self.summary_detail.extend([line, text])
        return w

    def overview(self):
        w, column = box(True, 14)
        column.addWidget(self.summary())
        tiles, group = box(False, 14)
        self.tile_row = group
        stats, col, _ = card("chart", tr("Статистика домена"))
        grid = QGridLayout()
        grid.setSpacing(8)
        self.counts = []
        for i, (symbol, caption) in enumerate(METRICS):
            tile, row = box(False, 9, (11, 6, 8, 6), "metric")
            row.addWidget(icon(symbol, 26, RED))
            text, stack = box(True, 3)
            stack.addStretch()
            self.counts.append(label("—", 22, WHITE, 600))
            stack.addWidget(self.counts[-1])
            stack.addWidget(label(caption, 12))
            stack.addStretch()
            row.addWidget(text)
            row.addStretch()
            grid.addWidget(tile, i//2, i%2)
        col.addLayout(grid, 1)
        group.addWidget(stats, 11)
        services, col, _ = card("pulse", tr("Состояние служб"))
        rows, listing = box(True, 4)
        self.service_labels = {}
        for symbol, text in SERVICES:
            listing.addWidget(rule())
            item, line = box(False, 12, (6, 0, 6, 0))
            line.addWidget(icon(symbol, 17))
            line.addWidget(label(tr(text), 13))
            line.addStretch()
            self.service_labels[text] = label(tr("Нет данных"), 12, MUTED)
            line.addWidget(self.service_labels[text])
            listing.addWidget(item, 1)
        col.addWidget(rows, 1)
        group.addWidget(services, 10)
        quick, col, _ = card("bolt", tr("Быстрые действия"))
        actions = QGridLayout()
        actions.setSpacing(8)
        for i, (symbol, text, page) in enumerate(ACTIONS):
            action = button("", "action")
            action.setAccessibleName(text.replace("\n", " "))
            action.setMinimumSize(86, 80)
            action.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            action.clicked.connect(lambda checked=False, idx=page: self.select(idx, True))
            parts = QVBoxLayout(action)
            parts.setContentsMargins(3, 5, 3, 5)
            parts.setSpacing(4)
            caption = label(text, 12)
            caption.setAlignment(Qt.AlignCenter)
            parts.addStretch()
            parts.addWidget(icon(symbol, 25, RED), 0, Qt.AlignCenter)
            parts.addWidget(caption)
            parts.addStretch()
            actions.addWidget(action, i//3, i%3)
        col.addLayout(actions, 1)
        group.addWidget(quick, 10)
        column.addWidget(tiles, 11)
        lower, row = box(False, 14)
        self.lower_row = row
        chart, col, header = card("chart", tr("Активность домена"))
        self.activity_total = label(tr("24 ч"), 12, MUTED)
        header.addWidget(self.activity_total)
        self.graph = ActivityGraph()
        col.addWidget(self.graph, 1)
        col.addWidget(label(tr("Объекты по часу последнего изменения · часовой пояс клиента"), 12, MUTED))
        row.addWidget(chart, 11)
        events, col, header = card("file", tr("История клиента"))
        all_events = button(tr("Все события  →"), "link")
        all_events.clicked.connect(self.show_history)
        header.addWidget(all_events)
        recent, self.recent_rows = box(True, 9)
        self.populate_recent(self.recent_rows, 5)
        col.addWidget(recent, 1)
        row.addWidget(events, 10)
        column.addWidget(lower, 10)
        return w

    def load_overview(self):
        if self.pages.currentIndex() or self.loading:
            return
        self.loading = True
        self.infra.request.emit("GET", "infra/overview", None, self.update_overview)

    def update_overview(self, result):
        self.loading = False
        data = result if isinstance(result, dict) else {}
        checks = {s["name"]: s for s in data.get("services", [])}
        for name, widget in self.service_labels.items():
            service = checks.get(name, {})
            state = service.get("status", "")
            text = {"ok":tr("Доступно"), "error":tr("Ошибка"), "warn":tr("Внимание"),
                    "neutral":tr("Нет партнёров")}.get(state, tr("Нет данных"))
            if state == "ok" and service.get("ms") is not None:
                text += tr(' · {0} мс').format(service['ms'])
            widget.setText("●  " + text)
            styled(widget,"color:" + COLORS.get(state, MUTED))
            widget.setToolTip(tr(service.get("note", str(result) if not data else "")))
        self.host_info[0].setText(data.get("level") or "—")
        self.host_info[1].setText(uptime_text(data.get("uptime")))
        self.graph.values = data.get("activity", [])
        if self.graph.values:
            self.graph.end = datetime.fromisoformat(data["checked"])
            self.graph.setToolTip("\n".join(
                f"{local(self.graph.end-timedelta(hours=24-i)):%H:%M}   ·   {v}"
                for i, v in enumerate(self.graph.values)))
            self.activity_total.setText(tr('{0} за 24 ч').format(sum(self.graph.values)))
        else:
            self.graph.setToolTip(str(result))
            self.activity_total.setText(tr("Нет данных"))
        self.graph.update()

    def populate_recent(self, col, count):
        events = self.store.recent(count)
        for caption, timestamp in events:
            col.addWidget(rule())
            entry, row = box(False, 10)
            is_error = caption in (tr("Вход не выполнен"), tr("Связь с сервером потеряна"))
            row.addWidget(icon("info" if is_error else "check", 17, RED if is_error else GREEN))
            row.addWidget(label(caption, 13))
            row.addStretch()
            row.addWidget(label(timestamp, 12, MUTED))
            col.addWidget(entry)
        col.addStretch()

    def history(self):
        page, col = box(True, 10, (15, 15, 15, 15), "card")
        rows, listing = box(True, 10, (5, 5, 15, 5))
        self.populate_recent(listing, 100)
        col.addWidget(scroller(rows))
        return page

    def update_totals(self, totals):
        self.count_values = totals
        for w, count in zip(self.counts, totals):
            w.setText(number(count))

    def show_history(self):
        self.infra.deactivate()
        old = self.pages.widget(2)
        self.pages.removeWidget(old)
        old.deleteLater()
        self.pages.insertWidget(2, self.history())
        self.symbol.hide()
        self.nav.button(13).setChecked(True)
        self.heading.setText(tr("История клиента"))
        self.hint.setText(tr("Последние 100 локальных событий SADM"))
        self.pages.setCurrentIndex(2)

    def select(self, index, quick=False, focus=None):
        if current["remember"]:
            self.store.write("last_page",str(index))
        if index!=14:
            self.recent_sections = [index] + [i for i in self.recent_sections if i!=index][:4]
        if index == 13:
            return self.show_history()
        self.infra.deactivate()
        self.nav.button(index).setChecked(True)
        symbol, caption = PAGES[index]
        self.heading.setText(caption if index else tr("Обзор домена"))
        self.hint.setText("Samba Active Directory" if index else
                          tr("Сводная информация о домене Samba Active Directory"))
        self.symbol.setVisible(index in range(1,5) or index in SECTIONS)
        if index == 14:
            self.symbol.setPixmap(pix("gear",40,RED))
            self.symbol.show()
            self.hint.setText(tr("Настройки подключения, интерфейса и управления доменом"))
            self.pages.setCurrentIndex(1)
            self.settings.reload()
            return
        if index in range(1,5):
            self.symbol.setPixmap(pix(symbol, 32, RED))
            self.hint.setText(HINTS[index-1])
            self.pages.setCurrentIndex(3)
            self.directory.activate(KINDS[index-1], quick, focus)
            return
        self.directory.quick = False
        if index in SECTIONS:
            self.symbol.setPixmap(pix(symbol, 32, RED))
            self.hint.setText(SECTIONS[index][1])
            self.pages.setCurrentIndex(4)
            self.infra.activate(index, quick)
            return
        self.pages.setCurrentIndex(1 if index else 0)
        if not index:
            clear_layout(self.recent_rows)
            self.populate_recent(self.recent_rows, 5)
            self.load_overview()
