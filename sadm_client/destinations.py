"""Backup storage editor. Connection fields are never part of a client profile."""
from .i18n import tr, catalog
from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QIcon, QColor
from PySide6.QtWidgets import (QComboBox, QLineEdit, QListView, QSpinBox, QStyledItemDelegate,
                               QStyle, QStyleOptionViewItem)

from . import theme
from .theme import styled, RED, GREEN, MUTED, label, pix
from .network import ClientError
from .admin_actions import human_size
from .forms import ask

KINDS = catalog({
    "local": ("Локальный каталог", "drive"),
    "smb": ("Сетевая папка", "folder"),
    "nas": ("NAS", "server"),
    "external": ("Внешний диск", "usb"),
    "sftp": ("SFTP-сервер", "terminal"),
    "s3": ("Объектное хранилище S3", "cloud"),
})
theme.PATHS.update({
    "drive":"M2 14l4-10h12l4 10v5H2zm0 0h20M6 17h1m2 0h1",
    "usb":"M7 8h10v13H7zm2 0V3h6v5m-4 9h2",
    "terminal":"M2 4h20v16H2zm4 5l3 3-3 3m6 0h5",
    "cloud":"M5 18a4 4 0 0 1 0-8 7 7 0 0 1 13-1 5 5 0 0 1 0 10H5z",
})
FIELDS = {
    "local": ("path",), "external": ("path",),
    "nas": ("host","share","path","domain","user","secret"),
    "smb": ("host","share","path","domain","user","secret"),
    "sftp": ("host","port","path","fingerprint","user","secret"),
    "s3": ("host","port","bucket","region","path","user","secret"),
}
DEFAULT_PATH = "/var/lib/sadm-backup"


class LocationDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        view = QStyleOptionViewItem(option)
        self.initStyleOption(view, index)
        current = index.row() == self.parent().currentIndex()
        hover = view.state & QStyle.State_Selected
        rect = view.rect.adjusted(2, 1, -2, -1)
        painter.save()
        painter.setRenderHint(painter.RenderHint.Antialiasing)
        if current or hover:
            painter.setBrush(QColor(theme.ink("#361820" if current else "#32323b")))
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(rect, 5, 5)
        view.icon.paint(painter, rect.left()+9, rect.center().y()-9, 18,18)
        painter.setPen(QColor(theme.ink(theme.WHITE)))
        painter.drawText(rect.adjusted(37,0,-31,0),Qt.AlignVCenter|Qt.AlignLeft,view.text)
        if current:
            painter.drawPixmap(rect.right()-26,rect.center().y()-9,pix("check",18,RED))
        painter.restore()

    def sizeHint(self, option, index):
        return QSize(240, max(32,option.fontMetrics.height()+12))


def describe(cfg):
    name = KINDS[cfg["kind"]][0]
    parts = [cfg.get(k,"").strip("/") for k in ("host","share","bucket","path")]
    address = "/".join(filter(None,parts)) if cfg.get("host") else cfg["path"]
    return name + " · " + address


class DestinationEditor:
    def storage_card(self, grid):
        from .settings import action, line, buttons
        col,head = self.card(grid,tr("Хранилище резервных копий"),"folder")
        self.test_storage = action(head,tr("Проверить"),lambda:self.submit_storage(False),"sync")
        self.location = QComboBox()
        self.location.setObjectName("location")
        self.location.setView(QListView())
        self.location.setItemDelegate(LocationDelegate(self.location))
        self.location.setIconSize(QSize(19,19))
        for kind, (title,symbol) in KINDS.items():
            self.location.addItem(QIcon(pix(symbol,19)), title, kind)
        title = label(tr("Место хранения"),13)
        title.setBuddy(self.location)
        self.location.setAccessibleName(title.text())
        col.addWidget(title)
        col.addWidget(self.location)
        self.saved_target = dict(kind="local",path=DEFAULT_PATH)
        self.storage_inputs = {}
        self.storage_labels = {}
        for key in ("host","port","share","bucket","region","path","domain","fingerprint","user","secret"):
            if key=="port":
                w = QSpinBox()
                w.setRange(1,65535)
                w.valueChanged.connect(self.storage_changed)
            else:
                w = QLineEdit()
                w.setObjectName("option")
                w.setMinimumWidth(213)
                w.setMaxLength({"path":512, "secret":1024, "share":128, "bucket":63, "fingerprint":64,
                                "user":192, "domain":128, "region":64}.get(key,253))
                w.textEdited.connect(self.storage_changed)
                if key=="secret":
                    w.setEchoMode(QLineEdit.Password)
                    w.setInputMethodHints(Qt.ImhSensitiveData|Qt.ImhNoPredictiveText)
            line(col,"",w,"lock" if key in ("secret","fingerprint") else "folder" if key=="path" else "info")
            self.storage_inputs[key] = w
            self.storage_labels[key] = w.parentWidget().layout().itemAt(1).widget()
        self.storage_hint = self.note(col,"")
        self.disk = self.note(col,"")
        row = buttons(col)
        self.reset_storage = action(row,tr("Вернуть сохранённое"),self.restore_storage,"back")
        self.save_storage = action(row,tr("Применить хранилище"),lambda:self.submit_storage(True),"save",True)
        self.location.currentIndexChanged.connect(self.storage_form)
        self.restore_storage()

    def restored_icons(self):
        for i,(_,symbol) in enumerate(KINDS.values()):
            self.location.setItemIcon(i,QIcon(pix(symbol,19)))

    def restore_storage(self):
        self.location.blockSignals(True)
        self.location.setCurrentIndex(self.location.findData(self.saved_target["kind"]))
        self.location.blockSignals(False)
        self.storage_form()

    def storage_form(self):
        kind = self.location.currentData()
        smb = kind in ("nas","smb")
        s3 = kind=="s3"
        cfg = self.saved_target if kind==self.saved_target["kind"] else {}
        hints = {
            "local":tr("Укажите существующий закрытый каталог контроллера с владельцем root и правами 0700."),
            "external":tr("Диск должен быть смонтирован на контроллере. Используйте закрытый каталог на этом диске."),
            "smb":tr("SMB 3 с шифрованием. Укажите имя общей папки и существующую подпапку."),
            "nas":tr("Подключение к NAS по SMB 3 с шифрованием. Используйте отдельную учётную запись."),
            "sftp":tr("Сверьте отпечаток ключа SSH на сервере. Укажите существующий абсолютный путь."),
            "s3":tr("HTTPS, адресация по пути. Укажите имя узла без схемы и существующий бакет."),
        }
        titles = dict(host=tr("Узел S3 (HTTPS)") if s3 else tr("Сервер NAS") if kind=="nas" else tr("Сервер"),
                      share=tr("Общая папка"),port=tr("Порт"),path=tr("Префикс") if s3 else tr("Подпапка") if smb else
                      tr("Каталог на диске") if kind=="external" else tr("Каталог на сервере") if kind=="sftp" else tr("Каталог контроллера"),
                      user=tr("Ключ доступа") if s3 else tr("Пользователь"),domain=tr("Домен SMB"),secret=tr("Секретный ключ") if s3 else tr("Пароль"),
                      fingerprint=tr("Отпечаток SSH"),bucket=tr("Бакет"),region=tr("Регион"))
        defaults = dict(port=443 if s3 else 22,region="us-east-1",path=DEFAULT_PATH if kind=="local" else "")
        examples = dict(host="s3.example.org" if s3 else "nas.example.org" if smb else "sftp.example.org",
                        path="sadm" if smb or s3 else "/mnt/disk/sadm" if kind=="external" else "/backups",
                        share="Backups",fingerprint="SHA256:…",bucket="domain-backups",domain="WORKGROUP",
                        secret=tr("Сохранён на сервере") if cfg else "")
        for key,w in self.storage_inputs.items():
            w.parentWidget().setVisible(key in FIELDS[kind])
            self.storage_labels[key].setText(titles[key])
            w.setAccessibleName(titles[key])
            if key=="port":
                w.setValue(cfg.get(key,defaults[key]))
            else:
                w.setText(cfg.get(key,defaults.get(key,"")))
                w.setPlaceholderText(examples.get(key,""))
        self.storage_hint.setText(hints[kind])
        self.storage_changed()

    def storage_changed(self,*args):
        self.disk.setText(tr("Используется · ") + describe(self.saved_target))
        styled(self.disk,"font-size:12px;color:"+MUTED)
        self.storage_buttons()

    def storage_buttons(self):
        ready = self.vault is not None and not self.busy_vault and not self.vault.get("job")
        for w in (self.test_storage,self.save_storage):
            w.setEnabled(ready)

    def submit_storage(self,saving):
        if self.busy_vault or not self.vault or self.vault.get("job"):
            return
        kind = self.location.currentData()
        target = dict(kind=kind)
        for key in FIELDS[kind]:
            w = self.storage_inputs[key]
            if key=="port":
                target[key] = w.value()
            elif key=="secret":
                if w.text():
                    target[key] = w.text()
            else:
                target[key] = w.text().strip()
        if saving and not ask(self,tr("Место хранения"),describe(target)+"\n"+
                tr("Новые ручные и плановые копии будут записываться сюда. Старые копии останутся на месте. "
                "Данные доступа сохранятся на контроллере. Используйте только доверенное хранилище."),
                tr("Применить"),True):
            return
        self.busy_vault = True
        self.storage_buttons()
        self.location.setEnabled(False)
        self.reset_storage.setEnabled(False)
        for w in self.storage_inputs.values():
            w.setEnabled(False)
        self.disk.setText(tr("Проверка записи, чтения и удаления…"))
        def done(reply):
            self.busy_vault = False
            self.location.setEnabled(True)
            self.reset_storage.setEnabled(True)
            for w in self.storage_inputs.values():
                w.setEnabled(True)
            self.storage_buttons()
            ok = not isinstance(reply, ClientError) and reply.get("writable")
            if ok:
                text = tr("Хранилище сохранено") if saving else tr("Запись, чтение и удаление проверены")
                if "free" in reply:
                    text += " · " + human_size(reply["free"])
                if saving:
                    self.storage_inputs["secret"].clear()
                    self.dash.infra.recorded.emit("backups")
                    self.load_vault(update_storage=True,reset=False)
            else:
                text = str(reply) if isinstance(reply, ClientError) else tr("Проверка не пройдена")
            self.disk.setText(text)
            styled(self.disk,"font-size:13px;color:"+(GREEN if ok else RED))
            self.feedback(text,ok)
        payload = dict(action="storage_save" if saving else "storage_check",storage=target,revision=self.revision)
        self.dash.infra.request.emit("POST","infra/backups",payload,done)

