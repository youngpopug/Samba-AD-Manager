"""Client preferences and a bounded log of local application events only."""
from .i18n import tr, catalog
import sqlite3
import json
from datetime import datetime, timezone
from .preferences import formatted, read_profile, export_profile, validate

EVENTS = catalog({
    "fsmo":"Изменён владелец роли FSMO", "security":"Обновлены настройки безопасности",
    "backups":"Принят запрос резервного копирования",
    "policies": "Политика или её связи изменены", "dns": "Настройки DNS изменены",
    "controllers": "Описание контроллера обновлено", "replication": "Операция репликации выполнена",
    "diagnostics": "Диагностика завершена",
    "create": "Объект создан", "edit": "Свойства обновлены", "delete": "Объект удалён",
    "rename": "Объект переименован", "move": "Объект перемещён", "unlock": "Учётная запись разблокирована",
    "enable": "Учётная запись включена", "disable": "Учётная запись отключена",
    "password": "Пароль сброшен", "add_member": "Участник добавлен", "remove_member": "Участник удалён",
    "delegate": "Право делегировано", "revoke": "Делегирование отозвано",
    "protect": "Защита включена", "unprotect": "Защита снята",
    "link": "Политика привязана", "unlink": "Привязка политики удалена",
    "connect": "Установлено соединение с сервером",
    "login": "Выполнен вход в SADM",
    "denied": "Вход не выполнен",
    "logout": "Выполнен выход из SADM",
    "expired": "Сеанс завершён сервером",
    "lost": "Связь с сервером потеряна",
})


class Store:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(path)
        with self.db:
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS settings (
                    id INTEGER PRIMARY KEY CHECK(id=1), host TEXT, ca TEXT
                );
                CREATE TABLE IF NOT EXISTS history (
                    id INTEGER PRIMARY KEY, created TEXT DEFAULT CURRENT_TIMESTAMP, event TEXT
                );
                CREATE TABLE IF NOT EXISTS options (name TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS reports (
                    id INTEGER PRIMARY KEY, scope TEXT NOT NULL, kind TEXT NOT NULL,
                    created INTEGER DEFAULT (strftime('%s','now')), body TEXT NOT NULL
                );
            """)

    def preferences(self):
        return self.db.execute("SELECT host, ca FROM settings WHERE id=1").fetchone() or ("", "")

    def remember(self, host, ca):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO settings VALUES (1, ?, ?)", (host, ca))

    def record(self, event):
        if event not in EVENTS:
            raise ValueError("Unknown event")
        with self.db:
            self.db.execute("INSERT INTO history (event) VALUES (?)", (event,))
            self.db.execute("DELETE FROM history WHERE id <= (SELECT max(id) - 100 FROM history)")

    def recent(self, count=5):
        return [(EVENTS[event], formatted(datetime.fromisoformat(when).replace(tzinfo=timezone.utc)))
                for when, event in self.db.execute(
                    "SELECT created, event FROM history ORDER BY id DESC LIMIT ?", (count,))]

    def read(self, key, fallback=""):
        row = self.db.execute("SELECT value FROM options WHERE name=?", (key,)).fetchone()
        return row[0] if row else fallback

    def write(self, key, value):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO options VALUES (?,?)", (key, value))

    def settings(self):
        raw = self.read("profile")
        try:
            return read_profile(raw) if raw else validate({})
        except (ValueError, RecursionError):
            return validate({})

    def save_settings(self, data):
        self.write("profile", export_profile(data))

    def reports(self, scope, kind, days, entry=None):
        with self.db:
            args = (scope, kind)
            if entry is not None:
                self.db.execute("INSERT INTO reports(scope, kind, body) VALUES(?,?,?)",
                                (*args, json.dumps(entry, ensure_ascii=False)))
            self.db.execute("""DELETE FROM reports WHERE scope=? AND kind=? AND
                (created < CAST(strftime('%s','now') AS INTEGER)-? OR id NOT IN
                (SELECT id FROM reports WHERE scope=? AND kind=? ORDER BY id DESC LIMIT 300))""",
                            (*args, days*86400, *args))
            return [json.loads(row[0]) for row in self.db.execute(
                "SELECT body FROM reports WHERE scope=? AND kind=? ORDER BY id DESC", args)]
