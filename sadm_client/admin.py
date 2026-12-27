"""Role, permissions and backup pages using the same Qt table and request queue."""
from collections import Counter
from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem, QTabWidget

from .admin_actions import AdminActions, ROLE, PERMISSIONS, RULES, WEEK, human_size, error_name
from .directory import clear_layout, compact, pretty
from .forms import ICONS, TYPES
from .infra import InfraPage, COLORS, GOLD, add_button, field, flow, moment, paragraph
from .theme import WHITE, GREEN, MUTED, RED, box, icon, label, pix

ROLE_DETAILS = {
    "PDC": ("Обработка изменений паролей, блокировок и координация времени в домене.",
            "Домен", "Проверьте синхронизацию времени, Kerberos и репликацию домена."),
    "RID": ("Выдача контроллерам пулов RID для создания новых идентификаторов безопасности.",
            "Домен", "Проверьте доступность каталога и репликацию раздела домена."),
    "Infrastructure": ("Обновление ссылок на объекты других доменов.",
                       "Домен", "Учитывайте размещение глобальных каталогов в многодоменном лесу."),
    "Schema": ("Координация изменений классов и атрибутов схемы леса.",
               "Лес", "Требуются права на схему и исправная репликация раздела Schema."),
    "Domain Naming": ("Координация добавления и удаления доменов и разделов леса.",
                      "Лес", "Проверьте права в лесу и репликацию раздела Configuration."),
}
WELL_KNOWN = {"S-1-1-0":"Все", "S-1-5-11":"Прошедшие проверку", "S-1-5-18":"Система",
              "S-1-5-10":"Сам объект", "S-1-5-7":"Анонимный вход", "S-1-3-0":"Создатель-владелец",
              "S-1-5-9":"Контроллеры леса"}
OPERATIONS = {
    "edit":"Изменение", "copy":"Копирование", "link":"Привязка", "unlink":"Отвязка",
    "rename":"Переименование", "move":"Перемещение", "password":"Сброс пароля",
    "unlock":"Разблокировка", "enable":"Включение", "disable":"Отключение",
    "add_member":"Добавление участника", "remove_member":"Удаление участника",
    "delegate":"Делегирование", "revoke":"Отзыв права", "protect":"Защита", "unprotect":"Снятие защиты",
    "sync":"Синхронизация", "interval":"Интервал", "kcc":"KCC", "manage":"Изменение",
    "zone_create":"Создание зоны", "zone_delete":"Удаление зоны", "add":"Добавление",
    "create":"Создание", "verify":"Проверка целостности", "restore":"Восстановление",
    "delete":"Удаление", "prune":"Очистка по политике", "schedule":"Расписание", "retention":"Хранение",
    "transfer":"Перенос", "seize":"Захват", "policy":"Политика", "grant":"Добавление разрешения",
    "remove":"Удаление разрешения", "change":"Изменение разрешения", "inherit":"Наследование",
}
AREAS = {"user":"Пользователи", "group":"Группы", "ou":"Подразделения", "computer":"Компьютеры",
         "dns":"DNS", "policies":"GPO", "controllers":"Контроллеры", "replication":"Репликация",
         "security":"Безопасность", "backups":"Копирование", "fsmo":"FSMO"}
ADMIN = ("fsmo", "security", "backups")


class AdminPage(InfraPage, AdminActions):
    open_object = Signal(int, str)

    def __init__(self, identity, directory):
        super().__init__(identity, directory)
        self.poll = QTimer(self)
        self.poll.setSingleShot(True)
        self.poll.timeout.connect(self.refresh)
        self.pending_job = None

    def reload(self):
        if self.section == "security":
            self.directory.refresh()
        self.refresh()

    def deactivate(self):
        self.poll.stop()
        super().deactivate()
        self.pending_job = None

    def render(self):
        if self.section == "security":
            self.names = dict(WELL_KNOWN)
            self.names.update({x["sid"]:x["name"] for x in self.directory.items.values() if x.get("sid")})
            self.subs = list(self.subs)
            self.subs[4] = "Рекомендации (" + str(len(self.advice_list())) + ")"
        super().render()
        if self.section == "backups":
            self.poll.stop()
            job = self.data["job"]
            if job:
                self.pending_job = job
                self.message(OPERATIONS[job["action"]] + " выполняется с " + moment(job["started"]) +
                             " · Можно перейти в другой раздел.", GOLD)
                self.poll.start(3000)
            elif self.pending_job:
                job, self.pending_job = self.pending_job, None
                event = next((e for e in self.data["events"] if e["id"] == job["id"] and e["action"] == job["action"]), None)
                if event:
                    state = event["outcome"]
                    self.message(OPERATIONS[event["action"]] + " · " + error_name(state), GREEN if state == "ok" else RED)

    def metrics(self):
        d = self.data
        if self.section not in ADMIN:
            return super().metrics()
        checked = ("clock", "Проверено", moment(d["checked"]).split(" ",1)[1], WHITE)
        if self.section == "fsmo":
            bad = sum(x["status"] != "ok" for x in d["items"])
            self.draw_tiles([("shield","Состояние ролей","В норме" if not bad else f"Проверить · {bad}",
                              GREEN if not bad else GOLD), ("crown","Ролей FSMO",len(d["items"]),WHITE),
                             ("server","Контроллеров",len(d["nodes"]),WHITE), checked])
        elif self.section == "security":
            total = len(self.advice_list())
            self.draw_tiles([("shield","Оценка настроек","Внимание" if total else "Без замечаний",GOLD if total else GREEN),
                             ("users","Привилегированных групп",len(d["groups"]),WHITE),
                             ("key","Широких прав на объект",sum(x["broad"] for x in d["items"]),WHITE),
                             ("info","Рекомендаций",total,GOLD if total else WHITE), checked])
        else:
            items = d["items"]
            last = moment(items[0]["created"],False) if items else "—"
            next_time = moment(d["settings"]["next"],False) if d["settings"]["enabled"] else "Отключено"
            warning = (not items or any(x["status"] == "error" for x in items)
                       or bool(d["events"] and d["events"][0]["outcome"] != "ok"))
            status = "В работе" if d["job"] else "Внимание" if warning else "В норме"
            self.draw_tiles([("shield","Состояние",status,GOLD if warning or d["job"] else GREEN),
                             ("db","Резервных копий",len(items),WHITE),
                             ("clock","Последняя копия",last,WHITE),
                             ("clock","Следующая копия",next_time,WHITE),
                             ("db","Общий размер",human_size(sum(i["size"] for i in items)),WHITE)])

    def build_toolbar(self):
        if self.section not in ADMIN:
            return super().build_toolbar()
        def put(key, text, symbol, slot, primary=False):
            b = add_button(self.toolbar, text, symbol, slot, primary)
            self.actions[key] = b
        if self.section == "fsmo":
            put("check", "Проверить роли", "sync", self.check_roles, True)
            put("transfer", "Перенести роль", "arrow", lambda: self.move_role(False))
            put("seize", "Захватить роль", "bolt", lambda: self.move_role(True))
        elif self.section == "security":
            if self.sub == 0:
                put("grant", "Добавить разрешение", "add", self.grant, True)
                put("change", "Изменить", "edit", lambda: self.grant("change"))
                put("remove", "Удалить", "delete", self.remove_grant)
                put("effective", "Эффективные права", "key", self.effective)
            elif self.sub == 1:
                put("group", "Открыть группу", "users", lambda: self.open_object.emit(2, self.selected["id"]), True)
            elif self.sub == 2:
                put("policy", "Изменить политику", "edit", self.edit_policy, True)
            elif self.sub == 3:
                self.toolbar.addWidget(label("Операции записи через эту службу SADM · до 300 последних", 13, MUTED))
            else:
                put("rules", "Политика паролей", "shield", lambda: self.switch(2))
                put("object", "Разрешения объекта", "key", lambda: self.switch(0))
        else:
            if self.sub == 1:
                put("schedule", "Настроить расписание", "clock", self.backup_schedule, True)
            elif self.sub == 2:
                put("retention", "Настроить хранение", "db", self.retention, True)
            else:
                if not self.sub:
                    put("create", "Создать копию", "add", self.new_backup, True)
                if self.sub != 4:
                    put("restore", "Восстановить", "back", lambda: self.backup_action("restore"), self.sub == 3)
                put("verify", "Проверить", "shield", lambda: self.backup_action("verify"), self.sub == 4)
                if not self.sub:
                    put("delete", "Удалить", "delete", lambda: self.backup_action("delete"))
            if self.data["job"]:
                for b in self.actions.values():
                    b.setEnabled(False)
        put("reload", "Обновить", "sync", self.reload)

    def security_tree(self):
        panel, col = box(True, 9, (8, 12, 8, 10), "sheet")
        panel.setMinimumWidth(140)
        col.addWidget(label(" Объекты домена", 14, WHITE, 600))
        tree = QTreeWidget()
        tree.setIndentation(12)
        tree.setHeaderHidden(True)
        tree.setMinimumWidth(100)
        mapping = {}
        selected = None
        rows = [r for r in self.directory.items.values() if r["kind"] in ("ou","root","container","group","user","computer")]
        for item in sorted(rows, key=lambda x:(x["dn"].count(","), x["kind"] not in ("ou","container"), x["name"].casefold())):
            parent = mapping.get(item["parent"].casefold(), tree)
            node = QTreeWidgetItem(parent, [self.identity["realm"] if item["kind"] == "root" else item["name"]])
            mapping[item["dn"].casefold()] = node
            node.setData(0, Qt.UserRole, item["id"])
            node.setIcon(0, QIcon(pix(ICONS[item["kind"]], 16, RED if item["kind"] == "ou" else MUTED)))
            node.setToolTip(0, item["dn"])
            if item["kind"] == "root":
                node.setExpanded(True)
            if item["id"] == self.data["object"]["id"]:
                selected = node
        if selected:
            tree.setCurrentItem(selected)
            tree.scrollToItem(selected)
        def select(item):
            if item and item.data(0, Qt.UserRole) != self.data["object"]["id"]:
                self.object_id = item.data(0, Qt.UserRole)
                self.query = self.focus = self.filter_text = ""
                self.page = 0
                self.refresh()
        tree.currentItemChanged.connect(select)
        col.addWidget(tree, 1)
        add_button(col, "Найти объект", "search", self.pick_object)
        return panel

    def distribution(self):
        strip, row = box(False, 10)
        owners, col = box(True, 7, (14, 10, 14, 10), "card")
        col.addWidget(label("Распределение ролей по контроллерам", 15, WHITE, 600))
        graph, chart = box(True, 8, (14, 10, 14, 10), "card")
        chart.addWidget(label("Схема распределения", 15, WHITE, 600))
        nodes, line = box(False, 10)
        lines, group = box(True, 6)
        for obj in self.data["nodes"]:
            roles = [ROLE[r["id"]][1] for r in self.data["items"] if r["owner"] == obj["id"]]
            text = "  ·  ".join(roles) or "Нет ролей"
            entry, pair = box(False, 8)
            pair.addWidget(icon("server", 17, GREEN if obj["ms"] is not None else RED))
            pair.addWidget(compact(obj["host"], 230), 1)
            pair.addWidget(compact(text, 280, 12, MUTED), 1)
            group.addWidget(entry)
            tile, v = box(True, 4)
            v.addWidget(label(text, 12, WHITE, 600), 0, Qt.AlignCenter)
            v.addWidget(icon("server", 26, RED), 0, Qt.AlignCenter)
            v.addWidget(label(obj["name"], 13), 0, Qt.AlignCenter)
            line.addWidget(tile, 1)
        group.addStretch()
        scroller = flow(lines)
        scroller.setFixedHeight(85)
        col.addWidget(scroller)
        chart.addWidget(flow(nodes, True))
        row.addWidget(owners, 6)
        row.addWidget(graph, 5)
        self.body.addWidget(strip)

    def advice_list(self):
        items = []
        def advise(title, detail):
            items.append(dict(name=title, note=detail, status="warn"))
        policy = self.data["policy"]
        rules = policy["values"]
        if not rules["complexity"]:
            advise("Сложность паролей отключена", "Сопоставьте правила домена с требованиями организации.")
        if not rules["threshold"]:
            advise("Блокировка отключена", "Оцените необходимость ограничения числа неудачных попыток входа.")
        if policy["reversible"]:
            advise("Обратимое хранение", "Проверьте требования приложений и настройки хранения паролей в AD.")
        if not rules["history"]:
            advise("История паролей отключена", "Проверьте требования к повторному использованию паролей.")
        if not self.data["object"]["inheriting"]:
            advise("Наследование отключено", "Проверьте явные записи и соответствие правам родительского контейнера.")
        for a in self.data["items"]:
            if a["broad"]:
                advise("Широкое разрешение · " + self.names.get(a["sid"], a["sid"]), a["rights"] + " · " + a["scope"])
        return items

    def dataset(self):
        d = self.data
        if self.section == "fsmo":
            return [dict(r, name=ROLE[r["id"]][0]) for r in d["items"]], {
                "name":"Роль", "host":"Владелец", "site":"Сайт", "status":"Статус"}
        if self.section == "security":
            if self.sub == 0:
                return [dict(r, name=self.names.get(r["sid"], r["sid"])) for r in d["items"]], {
                    "name":"Субъект", "effect":"Тип", "rights":"Разрешения", "scope":"Применение"}
            if self.sub == 1:
                return d["groups"], {"name":"Группа", "count":"Участники", "description":"Описание"}
            if self.sub == 2:
                values = d["policy"]["values"]
                return [dict(name=label, policy_value=values[key], note=note) for key,(label,note) in RULES.items()], {
                    "name":"Параметр", "policy_value":"Значение", "note":"Назначение"}
            if self.sub == 3:
                return [dict(e, when=e["created"], name=OPERATIONS.get(e["operation"], e["operation"])) for e in d["events"] or []], {
                    "when":"Время", "name":"Действие", "actor":"Администратор", "area":"Раздел", "outcome":"Результат"}
            return self.advice_list(), {"name":"Рекомендация", "note":"Подробности"}
        if self.section == "backups":
            cfg = d["settings"]
            if self.sub in (1, 2):
                if self.sub == 1:
                    values = [("Плановое копирование","Включено" if cfg["enabled"] else "Отключено"),
                              ("Дни запуска", cfg.get("cron") or WEEK[cfg["weekday"]]),
                              ("Время на сервере", "По cron · " + d["zone"] if cfg.get("cron") else f'{cfg["hour"]:02}:{cfg["minute"]:02} {d["zone"]}'),
                              ("Следующий запуск на часах клиента",moment(cfg["next"]))]
                else:
                    values = [("Хранить плановых копий",str(cfg["keep"])),("Ручные копии","До удаления"),
                              ("Свободно на диске",human_size(d["free"]))]
                return [dict(name=k, setting=v) for k,v in values], {"name":"Параметр","setting":"Значение"}
            items = [dict(r, name=moment(r["created"]), mode="Плановая" if r["scheduled"] else "Инкрементальная" if r.get("base") else "Полная") for r in d["items"]]
            return items, {"name":"Дата и время","mode":"Тип","size":"Размер","status":"Статус",
                           **({"verified":"Проверено"} if self.sub == 4 else {"description":"Описание"})}
        return super().dataset()

    def value(self, r, k):
        v = r.get(k)
        if k == "rights" and r.get("template"):
            return PERMISSIONS[r["template"]]
        if k == "effect":
            return {"allow":"Разрешить", "deny":"Запретить", "other":"Прочее"}[v]
        if k == "policy_value" and isinstance(v, bool):
            return "Да" if v else "Нет"
        if k == "verified":
            return moment(v)
        if k == "outcome":
            return error_name(v)
        if k == "area":
            return AREAS.get(v, v)
        if k == "size":
            return human_size(v)
        if self.section == "fsmo" and k == "status":
            return {"ok":"Активна", "warn":"Нет ответа", "error":"Не назначена"}[v]
        return super().value(r, k)

    def properties(self):
        if self.section not in ADMIN:
            return super().properties()
        clear_layout(self.props)
        r, d = self.selected, self.data
        title, header = box(False, 10)
        name = (r or {}).get("name") or self.identity["controller"]
        if self.section == "security" and not self.sub:
            name = d["object"]["name"]
        if self.section == "backups":
            name = "Параметры" if self.sub in (1,2) else "Свойства копии"
        header.addWidget(icon(self.symbol, 24, RED))
        header.addWidget(compact(name, 340, 17, WHITE, 600), 1)
        self.props.addWidget(title)
        self.tabs = self.tab_group = QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        self.props.addWidget(self.tabs, 1)
        info = self.tab("Сводка")
        if self.section == "fsmo":
            self.role_details(info, r)
        elif self.section == "security":
            self.security_details(info, r)
        else:
            self.backup_details(info, r)
        info.addStretch()

    def history_tab(self, rows):
        col = self.tab("История")
        if rows is None:
            paragraph(col, "История SADM недоступна", RED)
        elif not rows:
            paragraph(col, "Операций пока нет", MUTED)
        for e in (rows or [])[:30]:
            action = e.get("operation", e.get("action"))
            title = moment(e.get("when") or e.get("created")) + " · " + OPERATIONS.get(action, action)
            field(col, title, " · ".join(filter(None, (e.get("actor"), error_name(e["outcome"])))),
                  GREEN if e["outcome"] == "ok" else GOLD)
            if e.get("id") and "action" in e:
                paragraph(col, e["id"], MUTED, 12)
        col.addStretch()

    def role_details(self, info, r):
        for key in ("transfer", "seize"):
            self.actions[key].setEnabled(bool(self.candidates(key == "seize")))
        if r:
            desc, scope, note = ROLE_DETAILS[r["id"]]
            paragraph(info, desc)
            field(info, "Текущий владелец", r["host"])
            field(info, "Сайт", r["site"])
            field(info, "Область действия", scope)
            field(info, "Изменение владельца", moment(r["assigned"]))
            field(info, "Статус", self.value(r, "status"), COLORS[r["status"]])
            extra = self.tab("Зависимости")
            paragraph(extra, note)
            field(extra, "Объект NTDS Settings", r["dn"])
            paragraph(extra, "Статус основан на назначении в AD и отклике TCP 389. "
                      "Проверяйте репликацию перед переносом.", MUTED)
            extra.addStretch()
            events = self.data["events"]
            self.history_tab([e for e in events if e["target"] == r["id"]] if events is not None else None)
        add_button(self.props, "Проверить репликацию", "sync", lambda: self.navigate.emit(8))
        add_button(self.props, "Контроллеры домена", "server", lambda: self.navigate.emit(7))

    def security_details(self, info, r):
        d, obj = self.data, self.data["object"]
        if self.sub == 0:
            edit = obj["editable"]
            change = bool(r and edit and r["template"])
            self.actions["grant"].setEnabled(edit)
            self.actions["change"].setEnabled(change)
            self.actions["remove"].setEnabled(change)
            field(info, "Тип объекта", TYPES[obj["kind"]])
            field(info, "Путь в каталоге", obj["dn"])
            field(info, "Владелец", self.names.get(obj["owner"], obj["owner"]))
            field(info, "Наследование", "Включено" if obj["inheriting"] else "Отключено",
                  GREEN if obj["inheriting"] else GOLD)
            counts = Counter(e["effect"] for e in d["items"])
            field(info, "Разрешено  ·  запрещено  ·  субъектов",
                  f'{counts["allow"]}   ·   {counts["deny"]}   ·   {len({e["sid"] for e in d["items"]})}')
            field(info, "Создан", pretty(obj, "created"))
            field(info, "Изменён", pretty(obj, "changed"))
            if not edit:
                paragraph(info, "Управление разрешениями доступно для пользовательских подразделений.", MUTED)
            detail = self.tab("Разрешение")
            if r:
                field(detail, "Субъект", r["name"])
                field(detail, "SID", r["sid"])
                field(detail, self.value(r, "effect"), PERMISSIONS.get(r["template"], r["rights"]))
                field(detail, "Применение", r["scope"])
                field(detail, "Источник", "Наследование" if r["inherited"] else "Явная запись")
                field(detail, "SDDL", r["sddl"])
                if not change:
                    paragraph(detail, "Запись доступна только для чтения.", MUTED)
                if r["broad"]:
                    paragraph(detail, "Проверьте необходимость широкого доступа.", GOLD)
            detail.addStretch()
            owners = self.tab("Владелец")
            for key, title in (("owner","Владелец"), ("group","Основная группа")):
                field(owners, title, self.names.get(obj[key], obj[key]))
                field(owners, "SID", obj[key])
            owners.addStretch()
            events = d["events"]
            self.history_tab([e for e in events if e["target"] == obj["id"]] if events is not None else None)
            add_button(self.props, "Анализ доступа", "shield", lambda: self.switch(4))
            if edit:
                add_button(self.props, "Копировать разрешение", "file", lambda: self.grant("copy")).setEnabled(change)
                title = "Отключить" if obj["inheriting"] else "Включить"
                add_button(self.props, title + " наследование", "domain", self.inheritance)
        elif self.sub == 1:
            self.actions["group"].setEnabled(bool(r))
            if r:
                field(info, "SID", r["sid"])
                field(info, "Назначение", r["description"])
                field(info, "Прямые участники · " + r["count"], "\n".join(r["members"]))
        elif self.sub == 2:
            field(info, "Политика домена", self.identity["realm"])
            field(info, "Обратимое хранение паролей", "Включено" if d["policy"]["reversible"] else "Отключено")
            if r:
                field(info, r["name"], self.value(r,"policy_value"))
                paragraph(info, r["note"], MUTED)
        elif self.sub == 3:
            if d["events"] is None:
                paragraph(info, "Журнал недоступен", RED)
            if r:
                field(info, "Время", moment(r["created"]))
                field(info, "Администратор", r["actor"])
                field(info, "Объект операции", r["target"])
                field(info, "Результат", error_name(r["outcome"]))
            paragraph(info, "Журнал запросов на изменение через эту службу. Итог фоновых заданий доступен в истории копий.", MUTED)
        elif r:
            field(info, "Проверка", r["note"])
            field(info, "Объект", obj["dn"])
        else:
            paragraph(info, "По проверенным параметрам и правам выбранного объекта замечаний нет.", GREEN)

    def backup_details(self, info, r):
        d = self.data
        for key in ("restore","verify","delete"):
            if key in self.actions:
                self.actions[key].setEnabled(bool(r and not d["job"] and (key != "restore" or r["status"] == "ok")
                                                  and (key != "delete" or not r["dependent"])))
        if d["job"]:
            field(info, "Текущее задание", OPERATIONS[d["job"]["action"]], GOLD)
        if self.sub in (1,2):
            paragraph(info, "Планировщик работает на контроллере при запущенной службе копирования. "
                      "После простоя выполняется один пропущенный запуск.")
            paragraph(info, "При успешном плановом копировании удаляются старейшие исправные плановые "
                      "копии сверх лимита. Ручные копии и результаты восстановления остаются на сервере.", MUTED)
        elif r:
            field(info, "Создана", r["name"])
            field(info, "Тип копии", "Полная · по расписанию" if r["scheduled"] else r["mode"] + " · ручная")
            if r.get("base"):
                field(info, "Зависит от копии", r["base"])
            if r["dependent"]:
                paragraph(info, "Удаление заблокировано до удаления зависимых копий.", GOLD)
            field(info, "Размер", human_size(r["size"]))
            field(info, "Время создания", str(r["duration"]) + " с")
            field(info, "Описание", r["description"])
            field(info, "Последняя успешная проверка", moment(r["verified"]))
            field(info, "Идентификатор", r["id"])
            if self.sub == 4:
                field(info, "SHA-256", r["sha256"])
                paragraph(info, "Проверяются контрольные суммы, состав архива и все необходимые копии цепочки.", MUTED)
            if self.sub == 3 or r.get("recovered"):
                field(info, "Последнее восстановление", moment(r.get("restored")))
                field(info, "Отдельный каталог на DC", r.get("recovered"))
                paragraph(info, "Запуск восстановленного DC и замена рабочей базы не выполняются.", GOLD)
            content = self.tab("Состав")
            for k, caption in (("database","База и private"), ("sysvol","Архив SYSVOL"),
                               ("configuration","Конфигурация"), ("other","Прочие данные")):
                field(content, caption, human_size(r["parts"][k]))
            field(content, "SHA-256", r["sha256"])
            content.addStretch()
            if not self.sub:
                add_button(self.props, "Создать на основе этой", "add",
                           lambda: self.new_backup(r)).setEnabled(not d["job"] and r["can_extend"])
        elif not d["items"]:
            self.empty.setText("Резервных копий пока нет")
            paragraph(info, "Создайте первую полную копию. Копии содержат конфиденциальные данные домена.")
        field(info, "Хранилище на DC", "/var/lib/sadm-backup")
        field(info, "Свободно", human_size(d["free"]))
        self.history_tab(d["events"])
        add_button(self.props, "История заданий", "clock", lambda: self.tabs.setCurrentIndex(self.tabs.count()-1))
