"""Role, permissions and backup pages using the same Qt table and request queue."""
from .i18n import tr, catalog
from collections import Counter
from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem, QTabWidget

from .destinations import describe
from .admin_actions import AdminActions, ROLE, PERMISSIONS, RULES, WEEK, human_size, error_name
from .directory import clear_layout, compact, pretty
from .forms import ICONS, TYPES
from .infra import InfraPage, COLORS, GOLD, add_button, field, flow, moment, paragraph
from .theme import WHITE, GREEN, MUTED, RED, box, icon, label, pix

ROLE_DETAILS = catalog({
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
})
WELL_KNOWN = catalog({"S-1-1-0":"Все", "S-1-5-11":"Прошедшие проверку", "S-1-5-18":"Система",
              "S-1-5-10":"Сам объект", "S-1-5-7":"Анонимный вход", "S-1-3-0":"Создатель-владелец",
              "S-1-5-9":"Контроллеры леса"})
OPERATIONS = catalog({
    "edit":"Изменение", "copy":"Копирование", "link":"Привязка", "unlink":"Отвязка",
    "rename":"Переименование", "move":"Перемещение", "password":"Сброс пароля",
    "unlock":"Разблокировка", "enable":"Включение", "disable":"Отключение",
    "add_member":"Добавление участника", "remove_member":"Удаление участника",
    "delegate":"Делегирование", "revoke":"Отзыв права", "protect":"Защита", "unprotect":"Снятие защиты",
    "sync":"Синхронизация", "interval":"Интервал", "kcc":"KCC", "manage":"Изменение",
    "storage_save":"Смена хранилища", "storage_check":"Проверка хранилища",
    "zone_create":"Создание зоны", "zone_delete":"Удаление зоны", "add":"Добавление",
    "create":"Создание", "verify":"Проверка целостности", "restore":"Восстановление",
    "delete":"Удаление", "prune":"Очистка по политике", "schedule":"Расписание", "retention":"Хранение",
    "transfer":"Перенос", "seize":"Захват", "policy":"Политика", "grant":"Добавление разрешения",
    "remove":"Удаление разрешения", "change":"Изменение разрешения", "inherit":"Наследование",
})
AREAS = catalog({"user":"Пользователи", "group":"Группы", "ou":"Подразделения", "computer":"Компьютеры",
         "dns":"DNS", "policies":"GPO", "controllers":"Контроллеры", "replication":"Репликация",
         "security":"Безопасность", "backups":"Копирование", "fsmo":"FSMO"})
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
            for entry in self.data.get("items",[]):
                if "scope" in entry and "rights" in entry:
                    entry["scope"] = tr(entry["scope"])
                    entry["rights"] = ", ".join(map(tr,entry["rights"].split(", ")))
            self.names = dict(WELL_KNOWN)
            self.names.update({x["sid"]:x["name"] for x in self.directory.items.values() if x.get("sid")})
            self.subs = list(self.subs)
            self.subs[4] = tr("Рекомендации (") + str(len(self.advice_list())) + ")"
        super().render()
        if self.section == "backups":
            self.poll.stop()
            job = self.data["job"]
            if job:
                self.pending_job = job
                self.message(OPERATIONS[job["action"]] + tr(" выполняется с ") + moment(job["started"]) +
                             tr(" · Можно перейти в другой раздел."), GOLD)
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
        checked = ("clock", tr("Проверено"), moment(d["checked"]).split(" ",1)[1], WHITE)
        if self.section == "fsmo":
            bad = sum(x["status"] != "ok" for x in d["items"])
            self.draw_tiles([("shield",tr("Состояние ролей"),tr("В норме") if not bad else tr('Проверить · {0}').format(bad),
                              GREEN if not bad else GOLD), ("crown",tr("Ролей FSMO"),len(d["items"]),WHITE),
                             ("server",tr("Контроллеров"),len(d["nodes"]),WHITE), checked])
        elif self.section == "security":
            total = len(self.advice_list())
            self.draw_tiles([("shield",tr("Оценка настроек"),tr("Внимание") if total else tr("Без замечаний"),GOLD if total else GREEN),
                             ("users",tr("Привилегированных групп"),len(d["groups"]),WHITE),
                             ("key",tr("Широких прав на объект"),sum(x["broad"] for x in d["items"]),WHITE),
                             ("info",tr("Рекомендаций"),total,GOLD if total else WHITE), checked])
        else:
            items = d["items"]
            last = moment(items[0]["created"],False) if items else "—"
            next_time = moment(d["settings"]["next"],False) if d["settings"]["enabled"] else tr("Отключено")
            warning = (not items or any(x["status"] == "error" for x in items)
                       or bool(d["events"] and d["events"][0]["outcome"] != "ok"))
            status = tr("В работе") if d["job"] else tr("Внимание") if warning else tr("В норме")
            self.draw_tiles([("shield",tr("Состояние"),status,GOLD if warning or d["job"] else GREEN),
                             ("db",tr("Резервных копий"),len(items),WHITE),
                             ("clock",tr("Последняя копия"),last,WHITE),
                             ("clock",tr("Следующая копия"),next_time,WHITE),
                             ("db",tr("Общий размер"),human_size(sum(i["size"] for i in items)),WHITE)])

    def build_toolbar(self):
        if self.section not in ADMIN:
            return super().build_toolbar()
        def put(key, text, symbol, slot, primary=False):
            b = add_button(self.toolbar, text, symbol, slot, primary)
            self.actions[key] = b
        if self.section == "fsmo":
            put("check", tr("Проверить роли"), "sync", self.check_roles, True)
            put("transfer", tr("Перенести роль"), "arrow", lambda: self.move_role(False))
            put("seize", tr("Захватить роль"), "bolt", lambda: self.move_role(True))
        elif self.section == "security":
            if self.sub == 0:
                put("grant", tr("Добавить разрешение"), "add", self.grant, True)
                put("change", tr("Изменить"), "edit", lambda: self.grant("change"))
                put("remove", tr("Удалить"), "delete", self.remove_grant)
                put("effective", tr("Эффективные права"), "key", self.effective)
            elif self.sub == 1:
                put("group", tr("Открыть группу"), "users", lambda: self.open_object.emit(2, self.selected["id"]), True)
            elif self.sub == 2:
                put("policy", tr("Изменить политику"), "edit", self.edit_policy, True)
            elif self.sub == 3:
                self.toolbar.addWidget(label(tr("Операции записи через эту службу SADM · до 300 последних"), 13, MUTED))
            else:
                put("rules", tr("Политика паролей"), "shield", lambda: self.switch(2))
                put("object", tr("Разрешения объекта"), "key", lambda: self.switch(0))
        else:
            if self.sub == 1:
                put("schedule", tr("Настроить расписание"), "clock", self.backup_schedule, True)
            elif self.sub == 2:
                put("retention", tr("Настроить хранение"), "db", self.retention, True)
            else:
                if not self.sub:
                    put("create", tr("Создать копию"), "add", self.new_backup, True)
                if self.sub != 4:
                    put("restore", tr("Восстановить"), "back", lambda: self.backup_action("restore"), self.sub == 3)
                put("verify", tr("Проверить"), "shield", lambda: self.backup_action("verify"), self.sub == 4)
                if not self.sub:
                    put("delete", tr("Удалить"), "delete", lambda: self.backup_action("delete"))
            if self.data["job"]:
                for b in self.actions.values():
                    b.setEnabled(False)
        put("reload", tr("Обновить"), "sync", self.reload)

    def security_tree(self):
        panel, col = box(True, 9, (8, 12, 8, 10), "sheet")
        panel.setMinimumWidth(140)
        col.addWidget(label(tr(" Объекты домена"), 14, WHITE, 600))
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
        add_button(col, tr("Найти объект"), "search", self.pick_object)
        return panel

    def distribution(self):
        strip, row = box(False, 10)
        owners, col = box(True, 7, (14, 10, 14, 10), "card")
        col.addWidget(label(tr("Распределение ролей по контроллерам"), 15, WHITE, 600))
        graph, chart = box(True, 8, (14, 10, 14, 10), "card")
        chart.addWidget(label(tr("Схема распределения"), 15, WHITE, 600))
        nodes, line = box(False, 10)
        lines, group = box(True, 6)
        for obj in self.data["nodes"]:
            roles = [ROLE[r["id"]][1] for r in self.data["items"] if r["owner"] == obj["id"]]
            text = "  ·  ".join(roles) or tr("Нет ролей")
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
            advise(tr("Сложность паролей отключена"), tr("Сопоставьте правила домена с требованиями организации."))
        if not rules["threshold"]:
            advise(tr("Блокировка отключена"), tr("Оцените необходимость ограничения числа неудачных попыток входа."))
        if policy["reversible"]:
            advise(tr("Обратимое хранение"), tr("Проверьте требования приложений и настройки хранения паролей в AD."))
        if not rules["history"]:
            advise(tr("История паролей отключена"), tr("Проверьте требования к повторному использованию паролей."))
        if not self.data["object"]["inheriting"]:
            advise(tr("Наследование отключено"), tr("Проверьте явные записи и соответствие правам родительского контейнера."))
        for a in self.data["items"]:
            if a["broad"]:
                advise(tr("Широкое разрешение · ") + self.names.get(a["sid"], a["sid"]), a["rights"] + " · " + a["scope"])
        return items

    def dataset(self):
        d = self.data
        if self.section == "fsmo":
            return [dict(r, name=ROLE[r["id"]][0]) for r in d["items"]], {
                "name":tr("Роль"), "host":tr("Владелец"), "site":tr("Сайт"), "status":tr("Статус")}
        if self.section == "security":
            if self.sub == 0:
                return [dict(r, name=self.names.get(r["sid"], r["sid"])) for r in d["items"]], {
                    "name":tr("Субъект"), "effect":tr("Тип"), "rights":tr("Разрешения"), "scope":tr("Применение")}
            if self.sub == 1:
                return d["groups"], {"name":tr("Группа"), "count":tr("Участники"), "description":tr("Описание")}
            if self.sub == 2:
                values = d["policy"]["values"]
                return [dict(name=label, policy_value=values[key], note=note) for key,(label,note) in RULES.items()], {
                    "name":tr("Параметр"), "policy_value":tr("Значение"), "note":tr("Назначение")}
            if self.sub == 3:
                return [dict(e, when=e["created"], name=OPERATIONS.get(e["operation"], e["operation"])) for e in d["events"] or []], {
                    "when":tr("Время"), "name":tr("Действие"), "actor":tr("Администратор"), "area":tr("Раздел"), "outcome":tr("Результат")}
            return self.advice_list(), {"name":tr("Рекомендация"), "note":tr("Подробности")}
        if self.section == "backups":
            cfg = d["settings"]
            if self.sub in (1, 2):
                if self.sub == 1:
                    values = [(tr("Плановое копирование"),tr("Включено") if cfg["enabled"] else tr("Отключено")),
                              (tr("Дни запуска"), cfg.get("cron") or WEEK[cfg["weekday"]]),
                              (tr("Время на сервере"), tr("По cron · ") + d["zone"] if cfg.get("cron") else f'{cfg["hour"]:02}:{cfg["minute"]:02} {d["zone"]}'),
                              (tr("Следующий запуск на часах клиента"),moment(cfg["next"]))]
                else:
                    values = [(tr("Хранить плановых копий"),str(cfg["keep"])),(tr("Ручные копии"),tr("До удаления")),
                              (tr("Свободно на диске"),human_size(d["free"]))]
                return [dict(name=k, setting=v) for k,v in values], {"name":tr("Параметр"),"setting":tr("Значение")}
            items = [dict(r, name=moment(r["created"]), mode=tr("Плановая") if r["scheduled"] else tr("Инкрементальная") if r.get("base") else tr("Полная")) for r in d["items"]]
            return items, {"name":tr("Дата и время"),"mode":tr("Тип"),"size":tr("Размер"),"status":tr("Статус"),
                           **({"verified":tr("Проверено")} if self.sub == 4 else {"description":tr("Описание")})}
        return super().dataset()

    def value(self, r, k):
        v = r.get(k)
        if k == "rights" and r.get("template"):
            return PERMISSIONS[r["template"]]
        if k == "effect":
            return {"allow":tr("Разрешить"), "deny":tr("Запретить"), "other":tr("Прочее")}[v]
        if k == "policy_value" and isinstance(v, bool):
            return tr("Да") if v else tr("Нет")
        if k == "verified":
            return moment(v)
        if k == "outcome":
            return error_name(v)
        if k == "area":
            return AREAS.get(v, v)
        if k == "size":
            return human_size(v)
        if self.section == "fsmo" and k == "status":
            return {"ok":tr("Активна"), "warn":tr("Нет ответа"), "error":tr("Не назначена")}[v]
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
            name = tr("Параметры") if self.sub in (1,2) else tr("Свойства копии")
        header.addWidget(icon(self.symbol, 24, RED))
        header.addWidget(compact(name, 340, 17, WHITE, 600), 1)
        self.props.addWidget(title)
        self.tabs = self.tab_group = QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        self.props.addWidget(self.tabs, 1)
        info = self.tab(tr("Сводка"))
        if self.section == "fsmo":
            self.role_details(info, r)
        elif self.section == "security":
            self.security_details(info, r)
        else:
            self.backup_details(info, r)
        info.addStretch()

    def history_tab(self, rows):
        col = self.tab(tr("История"))
        if rows is None:
            paragraph(col, tr("История SADM недоступна"), RED)
        elif not rows:
            paragraph(col, tr("Операций пока нет"), MUTED)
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
            field(info, tr("Текущий владелец"), r["host"])
            field(info, tr("Сайт"), r["site"])
            field(info, tr("Область действия"), scope)
            field(info, tr("Изменение владельца"), moment(r["assigned"]))
            field(info, tr("Статус"), self.value(r, "status"), COLORS[r["status"]])
            extra = self.tab(tr("Зависимости"))
            paragraph(extra, note)
            field(extra, tr("Объект NTDS Settings"), r["dn"])
            paragraph(extra, tr("Статус основан на назначении в AD и отклике TCP 389. "
                      "Проверяйте репликацию перед переносом."), MUTED)
            extra.addStretch()
            events = self.data["events"]
            self.history_tab([e for e in events if e["target"] == r["id"]] if events is not None else None)
        add_button(self.props, tr("Проверить репликацию"), "sync", lambda: self.navigate.emit(8))
        add_button(self.props, tr("Контроллеры домена"), "server", lambda: self.navigate.emit(7))

    def security_details(self, info, r):
        d, obj = self.data, self.data["object"]
        if self.sub == 0:
            edit = obj["editable"]
            change = bool(r and edit and r["template"])
            self.actions["grant"].setEnabled(edit)
            self.actions["change"].setEnabled(change)
            self.actions["remove"].setEnabled(change)
            field(info, tr("Тип объекта"), TYPES[obj["kind"]])
            field(info, tr("Путь в каталоге"), obj["dn"])
            field(info, tr("Владелец"), self.names.get(obj["owner"], obj["owner"]))
            field(info, tr("Наследование"), tr("Включено") if obj["inheriting"] else tr("Отключено"),
                  GREEN if obj["inheriting"] else GOLD)
            counts = Counter(e["effect"] for e in d["items"])
            field(info, tr("Разрешено  ·  запрещено  ·  субъектов"),
                  f'{counts["allow"]}   ·   {counts["deny"]}   ·   {len({e["sid"] for e in d["items"]})}')
            field(info, tr("Создан"), pretty(obj, "created"))
            field(info, tr("Изменён"), pretty(obj, "changed"))
            if not edit:
                paragraph(info, tr("Управление разрешениями доступно для пользовательских подразделений."), MUTED)
            detail = self.tab(tr("Разрешение"))
            if r:
                field(detail, tr("Субъект"), r["name"])
                field(detail, "SID", r["sid"])
                field(detail, self.value(r, "effect"), PERMISSIONS.get(r["template"], r["rights"]))
                field(detail, tr("Применение"), r["scope"])
                field(detail, tr("Источник"), tr("Наследование") if r["inherited"] else tr("Явная запись"))
                field(detail, "SDDL", r["sddl"])
                if not change:
                    paragraph(detail, tr("Запись доступна только для чтения."), MUTED)
                if r["broad"]:
                    paragraph(detail, tr("Проверьте необходимость широкого доступа."), GOLD)
            detail.addStretch()
            owners = self.tab(tr("Владелец"))
            for key, title in (("owner",tr("Владелец")), ("group",tr("Основная группа"))):
                field(owners, title, self.names.get(obj[key], obj[key]))
                field(owners, "SID", obj[key])
            owners.addStretch()
            events = d["events"]
            self.history_tab([e for e in events if e["target"] == obj["id"]] if events is not None else None)
            add_button(self.props, tr("Анализ доступа"), "shield", lambda: self.switch(4))
            if edit:
                add_button(self.props, tr("Копировать разрешение"), "file", lambda: self.grant("copy")).setEnabled(change)
                title = tr("Отключить") if obj["inheriting"] else tr("Включить")
                add_button(self.props, title + tr(" наследование"), "domain", self.inheritance)
        elif self.sub == 1:
            self.actions["group"].setEnabled(bool(r))
            if r:
                field(info, "SID", r["sid"])
                field(info, tr("Назначение"), r["description"])
                field(info, tr("Прямые участники · ") + r["count"], "\n".join(r["members"]))
        elif self.sub == 2:
            field(info, tr("Политика домена"), self.identity["realm"])
            field(info, tr("Обратимое хранение паролей"), tr("Включено") if d["policy"]["reversible"] else tr("Отключено"))
            if r:
                field(info, r["name"], self.value(r,"policy_value"))
                paragraph(info, r["note"], MUTED)
        elif self.sub == 3:
            if d["events"] is None:
                paragraph(info, tr("Журнал недоступен"), RED)
            if r:
                field(info, tr("Время"), moment(r["created"]))
                field(info, tr("Администратор"), r["actor"])
                field(info, tr("Объект операции"), r["target"])
                field(info, tr("Результат"), error_name(r["outcome"]))
            paragraph(info, tr("Журнал запросов на изменение через эту службу. Итог фоновых заданий доступен в истории копий."), MUTED)
        elif r:
            field(info, tr("Проверка"), r["note"])
            field(info, tr("Объект"), obj["dn"])
        else:
            paragraph(info, tr("По проверенным параметрам и правам выбранного объекта замечаний нет."), GREEN)

    def backup_details(self, info, r):
        d = self.data
        for key in ("restore","verify","delete"):
            if key in self.actions:
                self.actions[key].setEnabled(bool(r and not d["job"] and (key != "restore" or r["status"] == "ok")
                                                  and (key != "delete" or not r["dependent"])))
        if d["job"]:
            field(info, tr("Текущее задание"), OPERATIONS[d["job"]["action"]], GOLD)
        if self.sub in (1,2):
            paragraph(info, tr("Планировщик работает на контроллере при запущенной службе копирования. "
                      "После простоя выполняется один пропущенный запуск."))
            paragraph(info, tr("При успешном плановом копировании удаляются старейшие исправные плановые "
                      "копии сверх лимита. Ручные копии и результаты восстановления сохраняются."), MUTED)
        elif r:
            field(info, tr("Создана"), r["name"])
            field(info, tr("Тип копии"), tr("Полная · по расписанию") if r["scheduled"] else r["mode"] + tr(" · ручная"))
            if r.get("base"):
                field(info, tr("Зависит от копии"), r["base"])
            if r["dependent"]:
                paragraph(info, tr("Удаление заблокировано до удаления зависимых копий."), GOLD)
            field(info, tr("Размер"), human_size(r["size"]))
            field(info, tr("Время создания"), str(r["duration"]) + tr(" с"))
            field(info, tr("Описание"), r["description"])
            field(info, tr("Последняя успешная проверка"), moment(r["verified"]))
            field(info, tr("Идентификатор"), r["id"])
            if self.sub == 4:
                field(info, "SHA-256", r["sha256"])
                paragraph(info, tr("Проверяются контрольные суммы, состав архива и все необходимые копии цепочки."), MUTED)
            if self.sub == 3 or r.get("recovered"):
                field(info, tr("Последнее восстановление"), moment(r.get("restored")))
                field(info, tr("Отдельный каталог на DC"), r.get("recovered"))
                paragraph(info, tr("Запуск восстановленного DC и замена рабочей базы не выполняются."), GOLD)
            content = self.tab(tr("Состав"))
            for k, caption in (("database",tr("База и private")), ("sysvol",tr("Архив SYSVOL")),
                               ("configuration",tr("Конфигурация")), ("other",tr("Прочие данные"))):
                field(content, caption, human_size(r["parts"][k]))
            field(content, "SHA-256", r["sha256"])
            content.addStretch()
            if not self.sub:
                add_button(self.props, tr("Создать на основе этой"), "add",
                           lambda: self.new_backup(r)).setEnabled(not d["job"] and r["can_extend"])
        elif not d["items"]:
            self.empty.setText(tr("Резервных копий пока нет"))
            paragraph(info, tr("Создайте первую полную копию. Копии содержат конфиденциальные данные домена."))
        active = d.get("storage",dict(kind="local",path="/var/lib/sadm-backup"))
        field(info,tr("Место хранения"),describe((r or {}).get("storage",active)))
        field(info,tr("Свободно на контроллере") if active["kind"] not in ("local","external") else tr("Свободно"),
              human_size(d["free"]))
        self.history_tab(d["events"])
        add_button(self.props, tr("История заданий"), "clock", lambda: self.tabs.setCurrentIndex(self.tabs.count()-1))
