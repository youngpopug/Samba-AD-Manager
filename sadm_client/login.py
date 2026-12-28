from .i18n import tr
from pathlib import Path

from PySide6.QtCore import QEvent, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QRadialGradient
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QFileDialog, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QSizePolicy, QStackedWidget,
                               QVBoxLayout, QWidget)

from . import theme
from .theme import styled, ASSETS, MUTED, RED, WHITE, box, button, icon, label, pix, rule


class Rack(QWidget):
    def __init__(self):
        super().__init__()
        self.rack = QSvgRenderer(str(ASSETS / "rack.svg"))
        self.badge = QSvgRenderer(str(ASSETS / "badge.svg"))
        self.auth = False

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        scale = min(self.width() / 400, self.height() / 620)
        p.translate((self.width() - 400 * scale) / 2, (self.height() - 620 * scale) / 2 + 20)
        p.scale(scale, scale)
        self.rack.render(p, QRectF(0, 0, 400, 620))
        self.badge.render(p, QRectF(207, 265, 155, 177))
        if self.auth:
            p.drawPixmap(225, 294, pix("user", 90, "#f7e3e3"))
            p.setBrush(QColor("#35131b"))
            p.setPen(Qt.NoPen)
            p.drawEllipse(281, 346, 63, 66)
            p.drawPixmap(281, 346, pix("shield", 64, RED))
            p.setBrush(QColor(RED))
            p.drawEllipse(308, 369, 10, 10)
            p.drawRoundedRect(311, 375, 4, 12, 2, 2)
        else:
            p.drawPixmap(237, 310, pix("domain", 94, "#ffe6e6"))
        p.end()


class Field(QFrame):
    def __init__(self, symbol, title, hint="", password=False, readonly=False):
        super().__init__()
        self.setObjectName("field")
        self.setFixedHeight(62)
        row = QHBoxLayout(self)
        row.setContentsMargins(18, 8, 12, 8)
        row.setSpacing(15)
        row.addWidget(icon(symbol, 25))
        row.addWidget(rule(True))
        col = QVBoxLayout()
        col.setSpacing(0)
        if title:
            col.addWidget(label(title, 12, MUTED))
        self.edit = QLineEdit()
        self.edit.setAccessibleName(title or hint)
        self.edit.setPlaceholderText(hint)
        self.edit.setReadOnly(readonly)
        self.edit.setMaxLength(512 if password else 256)
        if readonly:
            self.edit.setFocusPolicy(Qt.NoFocus)
        self.edit.installEventFilter(self)
        col.addWidget(self.edit)
        row.addLayout(col, 1)
        if password:
            self.eye = button("", symbol="hidden", size=22)
            self.eye.setCheckable(True)
            self.eye.setToolTip(tr("Показать или скрыть пароль"))
            self.eye.toggled.connect(self.visibility)
            row.addWidget(self.eye)
            self.visibility(False)
        elif readonly:
            row.addWidget(icon("lock", 18, MUTED))

    def visibility(self, shown):
        self.edit.setEchoMode(QLineEdit.Normal if shown else QLineEdit.Password)
        self.eye.sadm_icon = ("eye" if shown else "hidden",22,WHITE)
        self.eye.setIcon(QIcon(pix(*self.eye.sadm_icon)))

    def mousePressEvent(self, event):
        if not self.edit.isReadOnly():
            self.edit.setFocus()
        super().mousePressEvent(event)

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.FocusIn, QEvent.FocusOut):
            self.setProperty("activeField", event.type() == QEvent.FocusIn)
            self.style().unpolish(self)
            self.style().polish(self)
        return super().eventFilter(obj, event)


class LoginView(QWidget):
    connect_requested = Signal()
    login_requested = Signal()
    back_requested = Signal()

    def __init__(self, host, ca):
        super().__init__()
        self.ca = ca
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.rack = Rack()
        outer.addWidget(self.rack, 33)
        line = rule(True)
        line.setMaximumHeight(540)
        outer.addWidget(line)
        right, col = box(True, 0, (42, 16, 42, 16))
        outer.addWidget(right, 67)
        col.addStretch(3)
        brand, brand_row = box(False, 16)
        brand_row.addWidget(icon("logo", 72))
        headings, captions = box(True, 1)
        title = label('Samba <span style="color:#ff2537">AD</span> Manager', 42, WHITE, 700)
        title.setTextFormat(Qt.RichText)
        captions.addWidget(title)
        captions.addWidget(label(tr("Центр управления Samba Active Directory"), 19, MUTED))
        brand_row.addWidget(headings)
        brand_row.addStretch()
        col.addWidget(brand)
        col.addSpacing(22)
        col.addStretch(1)
        track, row = box(False, 11)
        self.steps = []
        for i, caption in enumerate((tr("Подключение"), tr("Авторизация"), tr("Вход"))):
            if i:
                row.addWidget(rule(), 1)
            dot = QLabel()
            dot.setFixedSize(38, 38)
            dot.setAlignment(Qt.AlignCenter)
            row.addWidget(dot)
            text = QLabel(caption)
            row.addWidget(text)
            self.steps.append((dot, text))
        col.addWidget(track)
        col.addSpacing(20)
        col.addStretch(1)
        self.title = label("", 27, WHITE, 650)
        self.hint = label("", 16, MUTED)
        col.addWidget(self.title)
        col.addSpacing(6)
        col.addWidget(self.hint)
        col.addSpacing(20)

        self.forms = QStackedWidget()
        self.forms.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        connect, fields = box(True, 10)
        self.address = Field("server", "", tr("Введите адрес контроллера"))
        self.address.edit.setText(host)
        self.address.edit.returnPressed.connect(self.connect_requested)
        fields.addWidget(self.address)
        fields.addWidget(label(tr("Например, dc01.corp.local или IP-адрес из сертификата"), 14, MUTED))
        fields.addSpacing(4)
        cert, cert_row = box(False, 6)
        self.pick = button("", symbol="shield", color=MUTED)
        self.pick.clicked.connect(self.choose_ca)
        cert_row.addWidget(self.pick)
        self.clear = button("", symbol="close", color=MUTED)
        self.clear.setToolTip(tr("Вернуться к системным сертификатам"))
        self.clear.clicked.connect(lambda: self.set_ca(""))
        cert_row.addWidget(self.clear)
        self.set_ca(ca)
        cert_row.addStretch()
        fields.addWidget(cert)
        fields.addStretch()
        self.forms.addWidget(connect)

        auth, inputs = box(True, 13)
        self.domain = Field("domain", tr("Домен"), readonly=True)
        self.user = Field("user", tr("Имя пользователя"), "sAMAccountName")
        self.password = Field("lock", tr("Пароль"), password=True)
        self.user.edit.returnPressed.connect(self.password.edit.setFocus)
        self.password.edit.returnPressed.connect(self.login_requested)
        for field in (self.domain, self.user, self.password):
            inputs.addWidget(field)
        inputs.addStretch()
        self.forms.addWidget(auth)
        col.addWidget(self.forms)
        self.message = label("", 14, "#ff7882")
        self.message.setWordWrap(True)
        self.message.setFixedHeight(44)
        col.addWidget(self.message)
        bottom, actions = box(False, 12)
        self.back = button(tr("  Назад"), "back", "back", size=22)
        self.back.setFixedSize(140, 52)
        self.back.clicked.connect(self.back_requested)
        actions.addWidget(self.back)
        actions.addStretch()
        self.submit = button("", "primary", "arrow", size=22)
        self.submit.setLayoutDirection(Qt.RightToLeft)
        self.submit.setFixedSize(212, 54)
        self.submit.clicked.connect(self.submit_page)
        actions.addWidget(self.submit)
        col.addWidget(bottom)
        col.addStretch(3)
        self.page(0)

    def paintEvent(self, event):
        p = QPainter(self)
        for x, y, radius, color in [(0, 0, 500, "#211c24"), (self.width(), self.height(), 330, "#251117")]:
            if theme.light:
                color = "#fce9ee"
            gradient = QRadialGradient(x, y, radius)
            gradient.setColorAt(0, QColor(color))
            gradient.setColorAt(1, QColor(13, 14, 19, 0))
            p.fillRect(self.rect(), gradient)
        p.end()

    def choose_ca(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("Выберите доверенный сертификат"), "",
                                              tr("Сертификаты (*.pem *.crt *.cer);;Все файлы (*)"))
        if path:
            self.set_ca(path)

    def set_ca(self, path):
        self.ca = path
        name = Path(path).name
        if len(name) > 36:
            name = name[:24] + "…" + name[-10:]
        self.pick.setText(tr("  Сертификат  ·  ") + name if path else tr("  Выбрать сертификат сервера или CA…"))
        self.pick.setToolTip(path or tr("По умолчанию используются системные корневые сертификаты"))
        self.clear.setVisible(bool(path))

    def submit_page(self):
        if self.forms.currentIndex() == 0:
            self.connect_requested.emit()
        else:
            self.login_requested.emit()

    def busy(self, active):
        self.forms.setEnabled(not active)
        self.submit.setEnabled(not active)
        self.back.setEnabled(not active)
        auth = self.forms.currentIndex() == 1
        self.submit.setText((tr("Проверка…  ") if active else (tr("Войти    ") if auth else tr("Далее    "))))
        self.message.clear()

    def clear_password(self):
        self.password.eye.setChecked(False)
        self.password.edit.setText("")

    def page(self, index, domain=""):
        self.forms.setCurrentIndex(index)
        self.forms.setFixedHeight(220 if index else 153)
        self.rack.auth = bool(index)
        self.rack.update()
        self.clear_password()
        self.user.edit.clear()
        self.back.setVisible(bool(index))
        self.busy(False)
        self.domain.edit.setText(domain)
        self.title.setText(tr("Авторизация в домене") if index else tr("Введите адрес контроллера"))
        self.hint.setText(tr("Введите учётные данные доменного пользователя") if index
                          else tr("Адрес сервера с установленной службой Samba AD Manager"))
        for i, (dot, title) in enumerate(self.steps):
            active = i <= index
            styled(dot,"border-radius:19px; font-size:17px; font-weight:600;"
                              + ("background:#481820; border:3px solid #ff3445;" if active else
                                 "background:#1b1c21; border:3px solid #505159; color:#afb0b8;"))
            if i < index:
                dot.setPixmap(pix("check", 23, RED))
            else:
                dot.setText(str(i + 1))
            styled(title,"font-size:16px;" + ("font-weight:600;" if i == index else "color:#a7a7b0;"))
        (self.user if index else self.address).edit.setFocus()
