"""Settings workspace; client preferences are separate from privileged server changes."""
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import sqlite3

from PySide6.QtCore import Qt, QTimer, QSize, QVariantAnimation, Signal
from PySide6.QtGui import QIcon, QPainter, QColor, QPen
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox,
    QFileDialog, QGridLayout, QHeaderView, QLineEdit, QPushButton,
    QScrollArea, QSizePolicy, QSpinBox, QStackedWidget, QTabBar, QTableWidget,
    QVBoxLayout, QWidget)

from . import theme
from .theme import WHITE, GREEN, MUTED, RED, box, button, label, icon, pix, rule, styled
from .preferences import (DEFAULTS, OPTIONS, BOUNDS, THEMES, CHANNELS, CHECKS,
                          current, read_profile, export_profile)
from .forms import ask
from .infra_actions import save
from .admin_actions import WEEK
from .settings_operations import Operations

SECTIONS = [("gear","Общие"), ("link","Подключение"), ("bell","Уведомления"),
            ("db","Резервное копирование"), ("pulse","Диагностика"), ("tune","Интерфейс")]
theme.PATHS["link"] = "M10 15l4-6m-5 1-3 1a5 5 0 0 0 5 10l4-4M15 14l3-1a5 5 0 0 0-5-10L9 7"


class Switch(QCheckBox):
    def __init__(self):
        super().__init__()
        self.setFixedSize(43,24)
        self.setCursor(Qt.PointingHandCursor)
        self.animation = QVariantAnimation(self)
        self.animation.valueChanged.connect(self.update_position)
        self.position = 0.
        self.toggled.connect(self.slide)

    def update_position(self, value):
        self.position = value
        self.update()

    def slide(self, checked):
        self.animation.stop()
        if not current["effects"] or not self.isVisible():
            self.update_position(float(checked))
        else:
            self.animation.setDuration(125)
            self.animation.setStartValue(self.position)
            self.animation.setEndValue(float(checked))
            self.animation.start()

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(.62)
        p.setPen(QPen(QColor(theme.ink(RED)),1) if self.hasFocus() else Qt.NoPen)
        p.setBrush(QColor(theme.ink("#f92839") if self.isChecked() else
                          ("#adb1bd" if theme.light else "#484851")))
        p.drawRoundedRect(1,1,41,22,11,11)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("white"))
        p.drawEllipse(4+round(self.position*19),4,16,16)
        p.end()


class Preview(QPushButton):
    def __init__(self, mode):
        super().__init__()
        self.mode = mode
        self.setAccessibleName(THEMES[mode])
        self.setCheckable(True)
        self.setObjectName("preview")
        self.setFixedSize(104,76)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        for dark in (True,False):
            if self.mode != "system" and dark != (self.mode=="dark"):
                continue
            p.save()
            if self.mode == "system" and not dark:
                from PySide6.QtGui import QPainterPath
                clip = QPainterPath()
                clip.moveTo(5,4)
                clip.lineTo(99,4)
                clip.lineTo(35,51)
                clip.lineTo(5,51)
                clip.closeSubpath()
                p.setClipPath(clip)
            p.setPen(QColor("#54565c" if dark else "#bec3cd"))
            p.setBrush(QColor("#1a1b22" if dark else "#ffffff"))
            p.drawRoundedRect(8,7,88,41,4,4)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#32333c" if dark else "#e4e6ed"))
            p.drawRoundedRect(12,16,16,28,2,2)
            for y in (16,26,36):
                p.drawRoundedRect(32,y,60,7,2,2)
            p.setBrush(QColor(theme.ink(RED)))
            p.drawEllipse(12,10,3,3)
            p.drawRoundedRect(13,20,14,4,1,1)
            p.restore()
        p.setPen(QColor(theme.ink(WHITE)))
        p.drawText(0,49,self.width(),24,Qt.AlignCenter,("● " if self.isChecked() else "○ ")+THEMES[self.mode])
        p.end()


class Grid(QWidget):
    """Two card columns on desktops, single column on compact screens."""
    def __init__(self):
        super().__init__()
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0,2,5,4)
        self.grid.setSpacing(11)
        self.cards = []
        self.columns = 0

    def add(self, widget):
        self.cards.append(widget)
        self.grid.addWidget(widget,len(self.cards)-1,0)

    def reflow(self, width):
        cols = 2 if width >= max(980, int(1010*theme.scale)) else 1
        if cols != self.columns:
            self.columns = cols
            self.grid.setColumnStretch(0,1)
            self.grid.setColumnStretch(1, int(cols==2))
            for i, card in enumerate(self.cards):
                self.grid.removeWidget(card)
                if len(self.cards)==5 and cols==2 and i==2:
                    self.grid.addWidget(card,1,0,2,1)
                elif len(self.cards)==5 and cols==2 and i==4:
                    self.grid.addWidget(card,2,1)
                else:
                    self.grid.addWidget(card, i//cols, i%cols)


def action(layout, title, slot, symbol=None, primary=False):
    w = button((" " if symbol else "")+title,"create" if primary else "tool",symbol,size=16)
    w.setAccessibleName(title)
    w.clicked.connect(lambda:slot())
    layout.addWidget(w)
    return w


def table(col, headers, height=126):
    w = QTableWidget(0,len(headers))
    w.setHorizontalHeaderLabels(headers)
    w.setSelectionBehavior(QAbstractItemView.SelectRows)
    w.setSelectionMode(QAbstractItemView.SingleSelection)
    w.setEditTriggers(QAbstractItemView.NoEditTriggers)
    w.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
    w.setShowGrid(False)
    w.setWordWrap(False)
    w.setMinimumHeight(height)
    w.verticalHeader().hide()
    w.verticalHeader().setDefaultSectionSize(32)
    w.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    w.horizontalHeader().setMinimumSectionSize(52)
    w.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    w.horizontalHeader().setStretchLastSection(True)
    col.addWidget(w,1)
    return w


def line(col, title, control, symbol="tune", tip=""):
    w, row = box(False,8)
    row.addWidget(icon(symbol,16))
    name = label(title,13)
    name.setWordWrap(True)
    name.setMinimumWidth(96)
    row.addWidget(name,1)
    control.setAccessibleName(title)
    if tip:
        name.setToolTip(tip)
        control.setToolTip(tip)
    row.addWidget(control)
    col.addWidget(w)
    return control


def buttons(col):
    w, row = box(False,7)
    col.addWidget(w)
    return row


class SettingsPage(QWidget, Operations):
    applied = Signal()
    change_server = Signal(str,str)
    verify = Signal(str,str,object)
    def __init__(self, dashboard):
        super().__init__()
        self.dash, self.monitor, self.store = dashboard, dashboard.monitor, dashboard.store
        self.draft = deepcopy(current)
        self.scope = self.monitor.scope
        self.controls = {}
        self.loading = False
        self.started = datetime.now().astimezone()
        self.ca = self.store.preferences()[1]
        self.controllers, self.archives = [], []
        self.vault = None
        self.grids = []
        self.busy_vault = self.loading_hosts = False
        self.vault_poll = QTimer(self)
        self.vault_poll.setInterval(4000)
        self.vault_poll.timeout.connect(self.poll_vault)
        base = QVBoxLayout(self)
        base.setContentsMargins(0,0,0,0)
        base.setSpacing(10)
        self.tabs = QTabBar()
        self.tabs.setObjectName("preferences")
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.tabs.setElideMode(Qt.ElideNone)
        self.tabs.setIconSize(QSize(17,17))
        base.addWidget(self.tabs)
        self.stack = QStackedWidget()
        base.addWidget(self.stack,1)
        for (symbol,title),build in zip(SECTIONS,(self.general,self.connection,self.notifications,
                                                 self.backups,self.diagnostics,self.interface)):
            self.tabs.addTab(title)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            grid = Grid()
            self.grids.append(grid)
            scroll.setWidget(grid)
            self.stack.addWidget(scroll)
            build(grid)
            grid.reflow(1300)
        foot, row = box(False,7)
        self.notice = label("",13,MUTED)
        self.notice.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        row.addWidget(self.notice,1)
        self.cancel = action(row,"Отменить",self.cancel_changes,"back")
        self.save_btn = action(row,"Сохранить настройки",self.commit,"save",True)
        base.addWidget(foot)
        self.tabs.currentChanged.connect(self.activate)
        self.monitor.feedback.connect(self.feedback)
        self.monitor.changed.connect(self.results)
        self.load(self.draft)
        self.activate(0)
        self.results()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        for g in self.grids:
            g.reflow(self.width())

    def activate(self, index):
        self.stack.setCurrentIndex(index)
        self.message("Изменения не сохранены" if self.draft != current else "")
        self.state()
        self.refresh_icons()
        if self.isVisible():
            self.reload()

    def reload(self):
        tab = self.tabs.currentIndex()
        if tab == 1:
            self.load_hosts()
        if tab == 3:
            self.load_vault()
        if tab == 4:
            self.results()

    def refresh_icons(self):
        for i,(name,_) in enumerate(SECTIONS):
            self.tabs.setTabIcon(i,QIcon(pix(name,17,"#ffffff" if self.tabs.currentIndex()==i else WHITE)))

    def feedback(self, text, ok):
        self.message(text,GREEN if ok else RED)

    def message(self, text, color=MUTED):
        styled(self.notice, f"font-size:13px;color:{color}")
        self.notice.setText(text)
        self.notice.setToolTip(text)

    def card(self, grid, title, symbol):
        w, col = box(True,6,(14,10,14,10),"setting")
        top, head = box(False,9)
        head.addWidget(icon(symbol,21,RED))
        head.addWidget(label(title,16,WHITE,650))
        head.addStretch()
        col.addWidget(top)
        col.addWidget(rule())
        grid.add(w)
        return col, head

    def option(self,col,key,title,symbol="tune",suffix="",tip=""):
        val = DEFAULTS[key]
        if isinstance(val,bool):
            control = Switch()
            control.toggled.connect(lambda v:self.edit(key,v,control))
        elif key in OPTIONS or key=="diag_weekday":
            control = QComboBox()
            options = OPTIONS.get(key,{i:WEEK[i] for i in range(7)})
            for k in options:
                caption = options[k] if isinstance(options,dict) else str(k)+suffix
                control.addItem(caption,k)
            control.setMaximumWidth(205)
            control.currentIndexChanged.connect(lambda _:self.edit(key,control.currentData(),control))
        elif key in BOUNDS:
            control = QSpinBox()
            control.setRange(*BOUNDS[key])
            control.setSuffix(suffix)
            control.setKeyboardTracking(False)
            control.valueChanged.connect(lambda v:self.edit(key,v,control))
        else:
            control = QLineEdit()
            control.setMaximumWidth(195)
            control.setMaxLength(96)
            control.textEdited.connect(lambda v:self.edit(key,v,control))
        control.setObjectName(key)
        self.controls.setdefault(key,[]).append(control)
        return line(col,title,control,symbol,tip)

    def value(self,widget,value):
        if isinstance(widget,QComboBox):
            widget.setCurrentIndex(widget.findData(value))
        elif isinstance(widget,QSpinBox):
            widget.setValue(value)
        elif isinstance(widget,QCheckBox):
            widget.setChecked(value)
        else:
            widget.setText(value)

    def load(self, data):
        self.draft = deepcopy(data)
        self.loading = True
        for key, group in self.controls.items():
            for control in group:
                self.value(control, data[key])
        self.previews[data["theme"]].setChecked(True)
        for key, check in self.tests.items():
            check.setChecked(key in data["checks"])
        self.show_rules()
        self.loading = False
        self.state()

    def state(self):
        dirty = self.draft != current
        self.cancel.setVisible(dirty)
        self.save_btn.setVisible(dirty)
        self.save_btn.setEnabled(dirty)
        for key, visible in (("diag_weekday","weekly"),("diag_day","monthly"),("diag_cron","cron")):
            self.controls[key][0].parentWidget().setVisible(self.draft["diag_plan"] == visible)
        for key in ("diag_hour","diag_minute"):
            self.controls[key][0].parentWidget().setVisible(self.draft["diag_plan"] not in ("cron","off"))
        self.controls["summary_hour"][0].setEnabled(self.draft["summary"])
        self.controls["refresh_interval"][0].setEnabled(self.draft["auto_refresh"])

    def edit(self, key, value, source=None):
        if self.loading:
            return
        self.draft[key] = value
        self.loading = True
        for other in self.controls.get(key,[]):
            if other is not source:
                self.value(other,value)
        self.loading = False
        if key in ("theme","accent","scale","density"):
            self.preview()
        self.message("Изменения не сохранены" if self.draft != current else "")
        self.state()

    def preview(self):
        theme.apply_theme(self.draft)
        self.refresh_icons()
        for grid in self.grids:
            grid.reflow(self.width())
        self.dash.restyle()

    def cancel_changes(self):
        self.load(current)
        self.preview()
        self.message("Изменения отменены")

    def commit(self):
        try:
            self.store.save_settings(self.draft)
        except (ValueError,TypeError):
            return self.message("Проверьте cron и выберите хотя бы одну проверку диагностики.", RED)
        except sqlite3.Error:
            return self.message("Не удалось сохранить параметры в SQLite.",RED)
        current.update(deepcopy(self.draft))
        self.preview()
        self.monitor.apply()
        self.applied.emit()
        self.state()
        self.message("Настройки клиента сохранены",GREEN)

    def reset_defaults(self):
        if ask(self,"Сброс настроек","Заменить параметры клиента значениями по умолчанию? "
               "Настройки сервера и история сохранятся. Для применения нажмите «Сохранить».","Сбросить"):
            self.load(DEFAULTS)
            self.preview()
            self.message("Загружены стандартные параметры. Сохраните изменения.")

    def import_options(self):
        name,_ = QFileDialog.getOpenFileName(self,"Импорт настроек","","JSON (*.json)")
        if not name:
            return
        try:
            with Path(name).open("rb") as source:
                profile = read_profile(source.read(65537))
        except (ValueError,OSError,RecursionError):
            return self.message("Недопустимый профиль SADM или ошибка чтения",RED)
        self.load(profile)
        self.preview()
        self.message("Профиль загружен для предпросмотра. Проверьте и сохраните.")

    def export_options(self):
        try:
            payload = json.loads(export_profile(self.draft))
        except ValueError:
            return self.message("Проверьте настройки диагностики.", RED)
        save(self,"sadm-settings.json",payload)

    def quick(self,grid):
        col,_ = self.card(grid,"Быстрые действия","bolt")
        row = buttons(col)
        for text, symbol, slot in (("Сохранить","save",self.commit),("Сбросить","sync",self.reset_defaults),
                                   ("Импорт","import",self.import_options),("Экспорт","export",self.export_options)):
            w = action(row,text,slot,symbol,symbol=="save")
            w.setMinimumHeight(51)
            w.setMaximumHeight(84)
            w.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Expanding)
        self.note(col,"Только настройки клиента. Параметры службы копирования применяются отдельно.")

    def note(self,col,text):
        w = label(text,12,MUTED)
        w.setWordWrap(True)
        col.addWidget(w)
        return w

    def details(self,col,items):
        for name,value in items:
            text = label(str(value),13,WHITE,600)
            text.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            text.setToolTip(str(value))
            text.setMaximumWidth(265)
            text.setTextInteractionFlags(Qt.TextSelectableByMouse)
            line(col,name,text,"info")

    def general(self,grid):
        col,_ = self.card(grid,"Общие настройки","gear")
        self.details(col,[("Язык интерфейса","Русский")])
        self.option(col,"zone","Часовой пояс","globe")
        self.option(col,"date","Формат даты","clock")
        self.option(col,"clock","Формат времени","clock"," ч")
        self.option(col,"updates","Проверять обновления при входе через GitHub","sync")
        self.option(col,"extra_confirm","Дополнительно подтверждать изменения в AD","shield")
        col,head = self.card(grid,"Подключение к домену","domain")
        action(head,"Изменить",lambda:self.tabs.setCurrentIndex(1),"edit")
        self.details(col,[("Контроллер",self.dash.dc),("Домен",self.dash.realm),
                          ("Учётная запись",self.user()),("Подключение","HTTPS · SASL/Kerberos")])
        row = buttons(col)
        action(row,"Проверить сеанс",self.check_session,"check")
        action(row,"Проверить обновления",self.monitor.check_update,"sync")
        col,_ = self.card(grid,"Параметры управления доменом","tune")
        self.option(col,"timeout","Таймаут операций","clock"," с")
        self.option(col,"workers","Параллельных фоновых задач","pulse")
        self.option(col,"page_size","Записей на странице","file")
        self.option(col,"cache","Кэшировать списки в памяти на 30 секунд","db")
        self.option(col,"auto_refresh","Обновлять данные автоматически","sync")
        self.option(col,"refresh_interval","Интервал обновления","clock"," с")
        col,_ = self.card(grid,"Безопасность и журнал","shield")
        self.option(col,"log","Вести локальную историю операций","file")
        self.option(col,"lock_idle","Завершать сеанс через 10 минут бездействия","lock")
        self.details(col,[("Проверка TLS","Обязательна"),("Вход в домен","Kerberos"),("Телеметрия","Не отправляется")])
        self.note(col,"Запросы к домену выполняются последовательно. Число фоновых задач ограничивает проверки серверов и отправку уведомлений.")
        self.quick(grid)

    def user(self):
        return self.dash.identity["netbios"] + "\\" + self.dash.identity["username"]

    def connection(self,grid):
        col,head = self.card(grid,"Параметры подключения","domain")
        action(head,"Найти DC",self.load_hosts,"search")
        self.address = QLineEdit(self.store.preferences()[0] or self.dash.dc)
        self.address.setObjectName("option")
        self.address.setMaxLength(255)
        line(col,"Контроллер",self.address,"server")
        self.details(col,[("Домен",self.dash.realm),("Текущая учётная запись", self.user())])
        self.pick = button("Сертификат","tool","lock")
        self.pick.clicked.connect(self.certificate)
        self.ca_title()
        line(col,"Сертификат или CA",self.pick,"shield")
        self.note(col,"Смена контроллера или пользователя завершит текущий сеанс. Пароль вводится на экране входа.")
        row = buttons(col)
        action(row,"Подключиться",self.reconnect,"link",True)
        action(row,"Проверить",self.probe,"check")
        action(row,"Отключиться",self.dash.signout.emit,"exit")
        col,head = self.card(grid,"Состояние сеанса","pulse")
        action(head,"Проверить",self.check_session,"sync")
        self.check_label = label("Вход подтверждён сервером",13,GREEN,600)
        col.addWidget(self.check_label)
        self.details(col,[("Контроллер",self.dash.dc),("Права","Domain Admins"),
                          ("Транспорт","HTTPS · TCP 8443"),("Каталог","LDAP · SASL / Kerberos")])
        self.since = label("",13)
        col.addWidget(self.since)
        self.connection_timer = QTimer(self)
        self.connection_timer.timeout.connect(self.session_time)
        self.connection_timer.start(1000)
        self.session_time()
        col,_ = self.card(grid,"Дополнительные параметры","tune")
        self.option(col,"connect_timeout","Таймаут подключения","clock"," с")
        self.option(col,"retry","Повторять проверку сеанса при обрыве связи","sync")
        self.option(col,"nearest","Предлагать DC с минимальной задержкой","server")
        self.note(col,"Задержка измеряется до службы SADM с этой рабочей станции. Автоматическая отправка пароля на другой сервер исключена.")
        col,head = self.card(grid,"Доступные контроллеры","server")
        action(head,"Обновить",self.load_hosts,"sync")
        self.hosts = table(col,["Контроллер","IP-адрес","Сайт","FSMO","LDAP"],142)
        self.hosts.cellClicked.connect(self.pick_host)
        self.note(col,"Выберите строку, чтобы подставить адрес. Для подключения на DC нужна служба SADM.")

    def interface(self,grid):
        col,_ = self.card(grid,"Внешний вид","pc")
        group, row = box(False,6)
        self.previews = {}
        for mode in THEMES:
            w = Preview(mode)
            w.setAutoExclusive(True)
            w.clicked.connect(lambda checked=False,k=mode:self.edit("theme",k))
            row.addWidget(w)
            self.previews[mode] = w
        line(col,"Тема",group,"pc")
        colors = self.option(col,"accent","Акцентный цвет","edit")
        for i,key in enumerate(theme.HUES):
            from PySide6.QtGui import QPixmap
            pic = QPixmap(16,16)
            pic.fill(QColor.fromHsv(theme.HUES[key],215,230))
            colors.setItemIcon(i,QIcon(pic))
        self.option(col,"density","Плотность интерфейса","tune")
        self.option(col,"scale","Размер шрифта","tag"," %")
        self.option(col,"effects","Анимация переключателей","pulse")
        col,_ = self.card(grid,"Компоновка и отображение","domain")
        for k,title in (("hints","Показывать подсказки разделов"),("remember","Запоминать последний раздел"),
                        ("restore_tabs","Восстанавливать подвкладки"),("panels","Показывать панель свойств в каталоге"),
                        ("recent","Показывать недавние разделы в меню «Вид»")):
            self.option(col,k,title,{"hints":"info","remember":"clock","restore_tabs":"file","panels":"pc","recent":"star"}[k])
        col,_ = self.card(grid,"Таблицы и списки","file")
        self.option(col,"page_size","Количество записей на странице","file")
        self.option(col,"extended","Дополнительные столбцы каталога","info")
        self.option(col,"filters","Запоминать сортировку и фильтр типа","filter")
        self.option(col,"columns","Запоминать порядок столбцов каталога","tune")
        col,_ = self.card(grid,"Навигация","folder")
        self.option(col,"expand","Разворачивать дерево OU при переходе","folder")
        self.option(col,"counts","Показывать количество объектов в узлах","db")
        fav = button("Настроить…","tool","star")
        fav.clicked.connect(self.favorites)
        line(col,"Избранные разделы в меню «Вид»",fav,"star")
        self.note(col,"Объекты каталога и поисковые запросы не сохраняются на диске.")
        col,_ = self.card(grid,"Локализация","globe")
        self.option(col,"date","Формат даты","clock")
        self.option(col,"clock","Формат времени","clock"," ч")
        self.option(col,"numbers","Формат чисел","chart")
        self.quick(grid)


    def notifications(self, grid):
        col,_ = self.card(grid,"Общие параметры уведомлений","bell")
        self.option(col,"notifications","Включить уведомления","bell")
        self.option(col,"repeat","Интервал между повторами","clock"," мин")
        self.option(col,"history_days","Хранить историю","file"," дн.")
        self.option(col,"summary","Ежедневная сводка в активном сеансе","mail")
        self.option(col,"summary_hour","Час сводки","clock",":00")
        col,_ = self.card(grid,"Каналы уведомлений","mail")
        self.channel_text = {}
        for key in ("mail","telegram","teams","hook"):
            row = buttons(col)
            row.addWidget(icon("mail" if key=="mail" else "link",16))
            row.addWidget(label(CHANNELS[key],13),1)
            self.channel_text[key] = label("Не настроено",12,MUTED)
            row.addWidget(self.channel_text[key])
            action(row,"Настроить",lambda k=key:self.configure(k),"edit")
        self.note(col,"Адреса и ключи каналов доступны только до выхода. Уведомления не содержат имён объектов и учётных записей.")
        col,_ = self.card(grid,"Правила уведомлений","bell")
        row = buttons(col)
        action(row,"Создать",lambda:self.edit_rule(True),"add",True)
        action(row,"Изменить",lambda:self.edit_rule(False),"edit")
        action(row,"Удалить",self.remove_rule,"delete")
        row.addStretch()
        self.rules = table(col,["Событие","Уровень","Каналы","Статус"],185)
        self.rules.horizontalHeader().setStretchLastSection(False)
        self.rules.cellDoubleClicked.connect(lambda *_:self.edit_rule(False))
        col,_ = self.card(grid,"Условия и пороги","tune")
        self.option(col,"storage","Заполнение хранилища","db"," %")
        self.option(col,"delay","Задержка репликации","sync"," мин")
        self.option(col,"errors","Ошибок операций за час","pulse")
        self.option(col,"failures","Неудачных копирований подряд","db")
        self.note(col,"Правила обрабатывают действия клиента и результаты запросов в активном сеансе. Для фоновых проверок включите автообновление.")
        col,_ = self.card(grid,"Тестирование","check")
        action(col,"Отправить тестовое уведомление",self.test_channels,"bell")
        action(col,"Просмотреть историю уведомлений",self.alert_history,"file")

    def backups(self, grid):
        col,_ = self.card(grid,"Параметры резервного копирования","gear")
        self.enabled = line(col,"Плановое копирование на сервере",Switch(),"clock")
        self.option(col,"manual_type","Тип ручной копии","db")
        self.keep = line(col,"Хранить плановых копий",QSpinBox(),"file")
        self.keep.setRange(1,365)
        self.details(col,[("Сжатие","Samba · bzip2"),("Контроль целостности","SHA-256 и состав")])
        self.note(col,"После удачной плановой копии удаляются старые плановые копии сверх лимита. Ручные сохраняются.")
        col,_ = self.card(grid,"Расписание · время сервера","clock")
        self.plan = line(col,"Повтор",QComboBox(),"sync")
        self.plan.addItems(["Ежедневно","Еженедельно","Ежемесячно","По расписанию cron"])
        self.week = line(col,"День недели",QComboBox(),"clock")
        self.week.addItems([WEEK[i] for i in range(7)])
        self.day = line(col,"Число месяца",QSpinBox(),"clock")
        self.day.setRange(1,31)
        from PySide6.QtWidgets import QTimeEdit
        self.time = line(col,"Время",QTimeEdit(),"clock")
        self.time.setDisplayFormat("HH:mm")
        self.cron = line(col,"Cron · 5 полей",QLineEdit(),"file")
        self.cron.setMaxLength(96)
        self.cron.setObjectName("option")
        self.cron.setPlaceholderText("0 2 * * *")
        self.plan.currentIndexChanged.connect(self.plan_view)
        self.plan_view(0)
        self.next_run = self.note(col,"Ожидание параметров сервера")
        self.apply_schedule = action(col,"Применить расписание и хранение на сервере",self.save_vault,"save",True)
        self.apply_schedule.setEnabled(False)
        col,_ = self.card(grid,"Состав копии Samba AD","db")
        self.details(col,[("База домена и встроенный DNS","sam.ldb"),("Конфигурация","smb.conf"),
                          ("Групповые политики и сценарии","SYSVOL")])
        self.note(col,"Состав задаёт samba-tool. Внешние каталоги, журналы и внешние зоны BIND не добавляются.")
        col,head = self.card(grid,"Хранилище резервных копий","folder")
        action(head,"Проверить",self.load_vault,"sync")
        self.details(col,[("Каталог контроллера","/var/lib/sadm-backup")])
        self.disk = label("—",13,GREEN)
        col.addWidget(self.disk)
        self.note(col,"Копии остаются на контроллере. Для защиты данных используйте зашифрованный том. Ключи домена не передаются клиенту.")
        col,_ = self.card(grid,"Последние резервные копии","clock")
        self.copies = table(col,["Дата","Тип","Размер","Проверка"],115)
        col,_ = self.card(grid,"Действия","bolt")
        for title,op,symbol in (("Создать копию сейчас","create","add"),
                                ("Проверочное восстановление","restore","sync"),("Проверить целостность","verify","shield")):
            action(col,title,lambda k=op:self.backup_action(k),symbol,op=="create")
        action(col,"Открыть все копии и историю заданий",lambda:self.dash.select(11),"folder")

    def diagnostics(self, grid):
        col,_ = self.card(grid,"Параметры диагностики","pulse")
        self.option(col,"diag_start","Автоматическая проверка после входа","play")
        self.option(col,"diag_extended","Расширенная диагностика","tune")
        self.option(col,"diag_store","Сохранять сводки проверок","save")
        self.option(col,"diag_days","Хранить результаты","clock"," дн.")
        self.option(col,"diag_notify","Уведомлять о проблемах","bell")
        col,_ = self.card(grid,"Набор проверок","check")
        layout = QGridLayout()
        self.tests = {}
        for i,(key,title) in enumerate(CHECKS.items()):
            w = QCheckBox(title)
            self.tests[key] = w
            layout.addWidget(w,i//2,i%2)
            w.toggled.connect(lambda _:self.edit("checks",[k for k,w in self.tests.items() if w.isChecked()]))
        col.addLayout(layout)
        self.note(col,"Базовый отчёт включает службы, DNS, доступ к DC и каталогу. Расширенный добавляет остальные выбранные категории.")
        col,_ = self.card(grid,"Расписание диагностики","clock")
        self.option(col,"diag_plan","Повтор","sync")
        self.option(col,"diag_weekday","День недели","clock")
        self.option(col,"diag_day","Число месяца","clock")
        self.option(col,"diag_hour","Часы","clock")
        self.option(col,"diag_minute","Минуты","clock")
        self.option(col,"diag_cron","Cron · 5 полей","file")
        self.note(col,"По часам клиента в активном сеансе. Cron задаётся пятью полями от минуты до дня недели.")
        col,_ = self.card(grid,"При обнаружении проблем","bell")
        self.option(col,"diag_log","Записывать подробности в журнал сеанса","file")
        self.option(col,"diag_retry","Повторить запрос через 10 с при сбое связи","sync")
        action(col,"Настроить правила и каналы",lambda:self.tabs.setCurrentIndex(2),"bell")
        self.note(col,"Проверки не вносят изменений в каталог. Для отправки в систему мониторинга выберите вебхук в правиле диагностики.")
        col,head = self.card(grid,"История диагностик","clock")
        action(head,"Журнал",self.show_diag_log,"file")
        self.reports = table(col,["Время","Тип","Проверок","Итог","Секунд"],120)
        self.reports.cellDoubleClicked.connect(lambda *_:self.show_report())
        col,_ = self.card(grid,"Быстрые действия","bolt")
        action(col,"Запустить диагностику сейчас",self.monitor.run,"play",True)
        action(col,"Запустить базовую проверку",lambda:self.monitor.run(True),"pulse")
        row = buttons(col)
        action(row,"Отчёт",self.show_report,"file")
        action(row,"Экспорт",lambda:self.show_report(True),"export")
        action(row,"Очистить",self.clear_reports,"delete")
        self.note(col,"Проверки используют сохранённые настройки. В SQLite остаются категории, статусы и длительность без данных каталога.")

