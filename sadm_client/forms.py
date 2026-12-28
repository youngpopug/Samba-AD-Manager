"""Portable Qt dialogs for the editable subset of AD attributes."""
from .i18n import tr, catalog
from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDateEdit, QDialog, QFormLayout,
                               QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem,
                               QScrollArea, QVBoxLayout, QWidget)

from .theme import WHITE, MUTED, RED, button, label, pix

TYPES = catalog(dict(user="Пользователь", group="Группа", computer="Компьютер", ou="Подразделение",
             gpo="Политика", container="Контейнер", root="Домен"))
ICONS = dict(user="user", group="users", computer="pc", ou="folder", gpo="file",
             container="folder", root="globe")
SCOPES = catalog({"global":"Глобальная", "local":"Локальная в домене", "universal":"Универсальная"})
FIELDS = catalog({
    "user": [("display", "Полное имя"), ("first", "Имя"), ("last", "Фамилия"),
             ("mail", "Почта"), ("phone", "Телефон"), ("title", "Должность"),
             ("department", "Отдел")],
    "group": [("display", "Полное имя"), ("mail", "Почта")],
    "computer": [("dns", "DNS-имя"), ("os", "ОС"), ("os_version", "Версия ОС")],
    "ou": [],
})


def ask(parent, title, text, action, danger=False):
    dialog = Form(parent, title, action, danger)
    dialog.note(text, WHITE)
    ok = dialog.exec() == QDialog.Accepted
    dialog.deleteLater()
    return ok


class Form(QDialog):
    def __init__(self, parent, title, action=None, danger=False):
        if action is None:
            action = tr("Сохранить")
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(495)
        self.setMaximumHeight(max(430, self.screen().availableGeometry().height() - 70))
        self.outer = QVBoxLayout(self)
        self.outer.setContentsMargins(21, 17, 21, 18)
        self.outer.setSpacing(14)
        self.outer.addWidget(label(title, 19, WHITE, 600))
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.content = QWidget()
        self.form = QFormLayout(self.content)
        self.form.setContentsMargins(0, 0, 10, 0)
        self.form.setSpacing(10)
        self.form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.area.setWidget(self.content)
        self.outer.addWidget(self.area, 1)
        self.error = label("", 13, RED)
        self.error.setWordWrap(True)
        self.error.hide()
        self.outer.addWidget(self.error)
        footer = QHBoxLayout()
        footer.addStretch()
        cancel = button(tr("Отмена"), "tool")
        cancel.clicked.connect(self.reject)
        self.submit = button(action, "danger" if danger else "create")
        self.submit.clicked.connect(self.accept)
        cancel.setDefault(danger)
        self.submit.setDefault(not danger)
        footer.addWidget(cancel)
        footer.addWidget(self.submit)
        self.outer.addLayout(footer)
        self.inputs = {}
        self.values = {}

    def showEvent(self, event):
        super().showEvent(event)
        self.resize(550, min(self.maximumHeight(), max(230, self.form.sizeHint().height() + 136)))

    def note(self, text, color=MUTED):
        w = label(text, 13, color)
        w.setWordWrap(True)
        w.setMinimumWidth(380)
        self.form.addRow(w)

    def field(self, key, title, value="", secret=False):
        w = QLineEdit()
        w.setMaxLength({"name":64, "phone":64, "first":64, "last":64, "title":64,
                         "description":1024, "department":64, "os":128, "os_version":128}.get(key, 256))
        w.setText(value)
        w.setObjectName(key)
        if secret:
            w.setEchoMode(QLineEdit.Password)
            w.setInputMethodHints(Qt.ImhSensitiveData | Qt.ImhNoPredictiveText)
        self.form.addRow(title, w)
        self.inputs[key] = w
        return w

    def choice(self, key, title, options, value):
        w = QComboBox()
        w.setMinimumContentsLength(18)
        w.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        for k, caption in options.items():
            w.addItem(caption, k)
        w.setCurrentIndex(max(0, w.findData(value)))
        self.form.addRow(title, w)
        self.inputs[key] = w
        return w

    def flag(self, key, text, active):
        w = QCheckBox(text)
        w.setChecked(active)
        self.form.addRow(w)
        self.inputs[key] = w
        return w

    def passwords(self):
        self.field("password", tr("Новый пароль"), secret=True)
        self.field("confirm", tr("Повторите пароль"), secret=True)

    def fail(self, text):
        self.error.setText(text)
        self.error.show()

    def accept(self):
        vals = {}
        for key, w in self.inputs.items():
            if isinstance(w, QComboBox):
                vals[key] = w.currentData()
            elif isinstance(w, QCheckBox):
                vals[key] = w.isChecked()
            elif isinstance(w, QDateEdit):
                vals[key] = w.date().toString(Qt.ISODate) if w.isEnabled() else None
            else:
                vals[key] = w.text() if key in ("password", "confirm") else w.text().strip()
        if "name" in vals and not vals["name"]:
            return self.fail(tr("Укажите имя объекта."))
        if "password" in vals and (not vals["password"] or vals.pop("confirm") != vals["password"]):
            return self.fail(tr("Введите пароль и повторите его без изменений."))
        if vals.get("must") and vals.get("never"):
            return self.fail(tr("Выберите либо смену пароля при входе, либо бессрочный пароль."))
        self.values = vals
        super().accept()

    def done(self, result):
        for key in ("password", "confirm"):
            if key in self.inputs:
                self.inputs[key].clear()
        super().done(result)


class Properties(Form):
    def __init__(self, parent, kind, containers, current=None, location=None):
        create = current is None
        super().__init__(parent, (tr("Создать") if create else tr("Изменить")) + " · " + TYPES[kind],
                         tr("Создать") if create else tr("Сохранить"))
        obj = current or {}
        if create:
            name = self.field("name", tr("Логин") if kind == "user" else tr("Имя"))
            if kind == "user":
                name.setMaxLength(20)
            elif kind == "computer":
                name.setMaxLength(15)
                name.setPlaceholderText(tr("До 15 знаков, без $"))
            self.choice("parent", tr("Размещение"), containers, location)
        else:
            self.note(obj["dn"])
        for key, caption in FIELDS[kind] + [("description", tr("Описание"))]:
            self.field(key, caption, obj.get(key, ""))
        if kind == "group":
            self.choice("scope", tr("Область"), SCOPES, obj.get("scope", "global"))
            self.choice("security", tr("Тип"), {True: tr("Безопасность"), False: tr("Распространение")},
                        obj.get("security", True))
        elif kind == "user":
            if create:
                self.passwords()
            self.flag("enabled", tr("Учётная запись активна"), obj.get("enabled", True))
            self.flag("must", tr("Сменить пароль при следующем входе"), obj.get("must", False))
            self.flag("never", tr("Срок действия пароля не ограничен"), obj.get("never", False))
            expire = QCheckBox(tr("Срок действия до (00:00 UTC)"))
            date = QDateEdit()
            date.setCalendarPopup(True)
            date.setMinimumDate(QDate(1601, 1, 2))
            date.setDate(QDate.fromString(obj["expires"], Qt.ISODate) if obj.get("expires")
                         else QDate.currentDate().addYears(1))
            expire.setChecked(bool(obj.get("expires")))
            date.setEnabled(expire.isChecked())
            expire.toggled.connect(date.setEnabled)
            self.form.addRow(expire, date)
            self.inputs["expires"] = date
        elif kind == "computer" and create:
            self.note(tr("Новая учётная запись компьютера будет отключена до присоединения машины к домену."))


class Picker(Form):
    def __init__(self, parent, title, choices, action, note=""):
        super().__init__(parent, title, action)
        if note:
            self.note(note)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Поиск по имени или пути…"))
        self.form.addRow(self.search)
        self.list = QListWidget()
        self.list.setMinimumHeight(270)
        for obj in sorted(choices, key=lambda e: e["name"].casefold()):
            entry = QListWidgetItem(QIcon(pix(ICONS[obj["kind"]], 16, RED)),
                                    obj["name"] + "   ·   " + obj["dn"])
            entry.setData(Qt.UserRole, obj)
            entry.setToolTip(obj["dn"])
            self.list.addItem(entry)
        self.form.addRow(self.list)
        self.search.textChanged.connect(self.filter)
        self.list.currentItemChanged.connect(lambda: self.submit.setEnabled(bool(self.list.currentItem())))
        self.submit.setEnabled(False)
        if not choices:
            self.fail(tr("Нет доступных объектов."))
        self.list.itemDoubleClicked.connect(self.accept)

    def filter(self, text):
        self.list.setCurrentRow(-1)
        for i in range(self.list.count()):
            self.list.item(i).setHidden(text.casefold() not in self.list.item(i).text().casefold())

    def accept(self, *args):
        item = self.list.currentItem()
        if item and not item.isHidden():
            self.picked = item.data(Qt.UserRole)
            super().accept()
