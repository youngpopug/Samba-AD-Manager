"""Client preferences and a bounded log of local application events only."""
import sqlite3

EVENTS = {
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
}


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
        return [(EVENTS[event], when) for when, event in self.db.execute(
            "SELECT strftime('%d.%m %H:%M', created, 'localtime'), event "
            "FROM history ORDER BY id DESC LIMIT ?", (count,)
        )]
