from .i18n import tr
from collections import deque
from functools import partial
from pathlib import Path
import sqlite3
import sys
import time

from PySide6.QtCore import QEvent, QStandardPaths, QThread, QTimer, Qt, Slot
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QDialog, QMainWindow, QMessageBox, QStackedWidget

from .dashboard import Dashboard
from .login import LoginView
from .network import ClientError, Connection, SessionExpired, parse_host
from .store import Store
from .theme import ASSETS, apply_theme
from .preferences import current
from . import i18n


class Request(QThread):
    """Run a single bounded network call off the Qt GUI thread."""
    def __init__(self, operation, call, parent):
        super().__init__(parent)
        self.operation = operation
        self.call = call
        self.result = None

    def run(self):
        try:
            self.result = self.call()
        except ClientError as error:
            self.result = error.with_traceback(None)
        except Exception:
            self.result = ClientError(tr("Не удалось обработать ответ сервера."))
        finally:
            self.call = None


class Window(QMainWindow):
    def __init__(self, store, connector=Connection):
        super().__init__()
        self.setWindowTitle("Samba AD Manager")
        self.setMinimumSize(900, 600)
        self.store = store
        current.update(store.settings())
        i18n.set_language(current['language'])
        apply_theme(current)
        self.last_input = time.monotonic()
        self.next_host = None
        QApplication.instance().installEventFilter(self)
        QApplication.instance().styleHints().colorSchemeChanged.connect(self.system_theme)
        self.connector = connector
        self.connection = None
        self.token = None
        self.dashboard = None
        self.pending = None
        self.queued = deque()
        self.ending = False
        self.closing = False
        self.timer = QTimer(self)
        self.timer.setInterval(30000)
        self.timer.timeout.connect(self.heartbeat)
        self.views = QStackedWidget()
        self.setCentralWidget(self.views)
        self.create_login()
        self.fit(1120, 650)

    def create_login(self):
        self.login = LoginView(*self.store.preferences())
        self.login.connect_requested.connect(self.probe)
        self.login.login_requested.connect(self.authenticate)
        self.login.back_requested.connect(self.reset)
        self.views.addWidget(self.login)

    def attach(self, result, monitor=None):
        self.dashboard = Dashboard(result, self.store, monitor)
        self.dashboard.signout.connect(self.logout)
        self.dashboard.settings.change_server.connect(self.switch_server)
        self.dashboard.settings.verify.connect(self.verify_host)
        self.dashboard.directory.request.connect(self.directory_request)
        self.dashboard.infra.request.connect(self.directory_request)
        self.dashboard.refresh.connect(self.refresh)
        self.views.addWidget(self.dashboard)
        self.views.setCurrentWidget(self.dashboard)
        self.dashboard.settings.applied.connect(self.language_changed)

    def language_changed(self):
        if i18n.language != current["language"]:
            QTimer.singleShot(0,self,self.translate_window)

    def translate_window(self):
        if i18n.language == current["language"] or self.closing:
            return
        old = self.dashboard
        if self.pending or self.queued or (old and old.monitor.pending):
            QTimer.singleShot(100,self,self.translate_window)
            return
        i18n.set_language(current["language"])
        self.views.removeWidget(self.login)
        self.login.deleteLater()
        self.create_login()
        if not old:
            return
        # Preserve the authenticated session, its original expiry and in-memory channels.
        old.overview_timer.stop()
        old.infra.deactivate()
        old.settings.vault_poll.stop()
        tab = old.settings.tabs.currentIndex()
        self.attach(old.identity, old.monitor)
        new = self.dashboard
        new.settings.started = old.settings.started
        new.recent_sections = old.recent_sections
        new.infra.history = old.infra.history
        new.bell_count()
        self.views.removeWidget(old)
        old.deleteLater()
        new.settings.tabs.setCurrentIndex(tab)
        new.select(14)
        new.settings.feedback(tr("Настройки клиента сохранены"),True)
        new.directory.refresh()
        new.load_overview()

    def system_theme(self, *args):
        if self.dashboard and self.dashboard.settings.draft["theme"]=="system":
            self.dashboard.settings.preview()
        elif not self.dashboard and current["theme"]=="system":
            apply_theme(current)

    def eventFilter(self,obj,event):
        if event.type() in (QEvent.KeyPress,QEvent.MouseButtonPress,QEvent.Wheel):
            self.last_input = time.monotonic()
        return False

    def switch_server(self,host,ca):
        self.next_host = host,ca
        self.logout()

    def verify_host(self,host,ca,callback):
        def probe():
            try:
                return self.connector(host,ca).probe()
            except ClientError as error:
                return error.with_traceback(None)
        self.dashboard.monitor.task(probe,callback)

    def fit(self, width, height):
        if self.isMaximized() or self.isFullScreen():
            return
        rect = self.screen().availableGeometry()
        self.resize(min(width, rect.width() - 34), min(height, rect.height() - 55))
        center = rect.center()
        self.move(center.x() - self.width()//2, center.y() - self.height()//2)

    def reset(self):
        self.connection = None
        self.login.page(0)

    def start_request(self, operation, call):
        self.pending = Request(operation, call, self)
        self.pending.finished.connect(self.finished)
        self.pending.start()

    @Slot()
    def probe(self):
        if self.pending or self.login.forms.currentIndex() != 0:
            return
        try:
            host = parse_host(self.login.address.edit.text())
        except ClientError as error:
            self.login.message.setText(str(error))
            return
        self.connection = self.connector(host, self.login.ca)
        self.login.busy(True)
        self.start_request("connect", self.connection.probe)

    @Slot()
    def authenticate(self):
        if self.pending or not self.connection or self.login.forms.currentIndex() != 1:
            return
        username = self.login.user.edit.text().strip()
        password = self.login.password.edit.text()
        if not username or not password:
            self.login.message.setText(tr("Укажите имя пользователя и пароль."))
            return
        if any(c in username for c in "\\/@"):
            self.login.message.setText(tr("Введите только имя пользователя. Домен уже выбран."))
            return
        realm = self.login.domain.edit.text()
        self.login.clear_password()
        self.login.busy(True)
        self.start_request("login", partial(self.connection.login, realm, username, password))

    @Slot()
    def finished(self):
        task = self.pending
        task.wait()
        task.deleteLater()
        self.pending = None
        op, result = task.operation, task.result
        task.result = None
        error = isinstance(result, ClientError)
        if op == "login" and not error:
            self.token = result.pop("access_token")
        if op == "logout":
            self.return_to_login("logout", tr("Сервер не подтвердил выход. Сеанс имеет ограниченный срок.")
                                 if error else "")
        elif self.closing or self.ending:
            self.logout()
        elif op == "directory":
            if isinstance(result, SessionExpired):
                self.return_to_login("expired", str(result))
            else:
                self.dashboard.monitor.observe(task.path,result)
                task.callback(result)
        elif op in ("check", "heartbeat"):
            if error:
                self.return_to_login("expired" if isinstance(result, SessionExpired) else "lost", str(result))
            elif op == "check":
                self.dashboard.status.setText(tr("Соединение подтверждено"))
                QTimer.singleShot(2400, self.dashboard.status, self.restore_status)
        else:
            self.login.busy(False)
            if error:
                self.login.message.setText(str(result))
                if op == "login":
                    self.store.record("denied")
                    self.login.password.edit.setFocus()
                else:
                    self.login.address.edit.setFocus()
            elif op == "connect":
                self.store.remember(self.connection.host, self.connection.ca)
                self.store.record("connect")
                self.login.page(1, result)
            elif op == "login":
                self.store.record("login")
                self.login.user.edit.clear()
                self.attach(result)
                self.fit(1420, 830)
                self.expires = time.monotonic() + result["expires_in"]
                self.timer.start()
                self.dashboard.directory.refresh()
                self.dashboard.load_overview()
                self.last_input = time.monotonic()
                self.dashboard.monitor.start()
                if current["restore_tabs"]:
                    self.dashboard.settings.tabs.setCurrentIndex(int(self.store.read("settings_tab","0")))
                if current["remember"]:
                    page = int(self.store.read("last_page","0"))
                    if 0 < page <= 14:
                        self.dashboard.select(page)
        if self.queued and self.token and not self.pending and not self.ending:
            self.directory_request(*self.queued.popleft())

    def directory_request(self, verb, path, data, callback):
        if not self.token or self.ending:
            return
        if self.pending:
            self.queued.append((verb, path, data, callback))
            return
        self.start_request("directory", partial(self.connection.request, verb, path,
                                                data=data, token=self.token, timeout=(max(26,current["timeout"])
                                                if data and data.get("action") in ("storage_save","storage_check")
                                                else current["timeout"])))
        self.pending.path = path
        self.pending.callback = callback

    def restore_status(self):
        if self.dashboard:
            self.dashboard.status.setText(self.dashboard.status.fontMetrics().elidedText(
                tr("Подключено к ") + self.dashboard.dc, Qt.ElideMiddle, 250))

    @Slot()
    def refresh(self):
        if self.dashboard and self.dashboard.pages.currentIndex() in (0, 3):
            self.dashboard.directory.refresh()
            if self.dashboard.pages.currentIndex() == 0:
                self.dashboard.load_overview()
        elif self.dashboard and self.dashboard.pages.currentIndex() == 1:
            self.dashboard.settings.reload()
        elif self.dashboard and self.dashboard.pages.currentIndex() == 4:
            self.dashboard.infra.reload()
        else:
            self.check("check")

    @Slot()
    def heartbeat(self):
        if current["lock_idle"] and time.monotonic()-self.last_input >= 600:
            self.logout()
            return
        self.check("heartbeat")

    def check(self, operation):
        if self.token and not self.pending:
            if time.monotonic() >= self.expires:
                self.return_to_login("expired", tr("Срок сеанса истёк. Войдите заново."))
            else:
                self.start_request(operation, partial(self.connection.check, self.token))

    @Slot()
    def logout(self):
        self.timer.stop()
        self.ending = True
        if self.dashboard:
            self.dashboard.monitor.stop()
            self.dashboard.setEnabled(False)
        if self.pending:
            return
        if self.token:
            token, self.token = self.token, None
            self.start_request("logout", partial(self.connection.logout, token))
        else:
            self.return_to_login(None, "")

    def return_to_login(self, event, message):
        self.timer.stop()
        self.ending = False
        self.queued = deque()
        self.token = None
        if event:
            self.store.record(event)
        if self.dashboard:
            self.dashboard.monitor.stop()
            for dialog in self.dashboard.findChildren(QDialog):
                dialog.reject()
            self.views.removeWidget(self.dashboard)
            self.dashboard.deleteLater()
            self.dashboard = None
        apply_theme(current)
        self.reset()
        if self.next_host:
            host, ca = self.next_host
            self.next_host = None
            self.login.address.edit.setText(host)
            self.login.set_ca(ca)
            if not self.closing:
                QTimer.singleShot(0,self,self.probe)
        self.login.message.setText(message)
        if self.closing:
            self.close()
        else:
            self.fit(1120, 650)

    def closeEvent(self, event):
        if self.pending or self.token:
            event.ignore()
            self.closing = True
            self.setEnabled(False)
            self.logout()
        else:
            event.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Samba AD Manager")
    app.setDesktopFileName("samba-ad-manager")
    app.setWindowIcon(QIcon(str(ASSETS / "logo.svg")))
    app.setStyle("Fusion")
    path = Path(QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation))
    try:
        store = Store(path / "client.sqlite3")
    except (OSError, sqlite3.Error):
        QMessageBox.warning(None, "Samba AD Manager", tr("Локальная история и настройки недоступны. "
                            "До закрытия программы данные будут храниться только в памяти."))
        store = Store(Path(":memory:"))
    window = Window(store)
    window.show()
    sys.exit(app.exec())
