"""Administrative dialogs. The server independently checks targets and confirmations."""
from .forms import Form, Picker, ask
from .infra_actions import execute
from .network import ClientError, DIRECTORY_ERRORS
from .theme import GREEN, RED, WHITE

ROLE = {"PDC":("Эмулятор PDC","PDC"), "RID":("Мастер RID","RID"),
        "Infrastructure":("Мастер инфраструктуры","IM"), "Schema":("Мастер схемы","SM"),
        "Domain Naming":("Мастер именования доменов","DNM")}
PERMISSIONS = {"list":"Список дочерних объектов", "read":"Чтение подразделения",
               "describe":"Изменение описания OU", "reset":"Сброс пароля пользователей-потомков"}
RULES = {"length":("Минимальная длина","1–128 символов"),
         "history":("История паролей","0–24 предыдущих пароля"),
         "min_age":("Минимальный срок, дн.","0–998 дней"),
         "max_age":("Максимальный срок, дн.","0–999 дней, 0 отключает истечение"),
         "complexity":("Требовать сложные пароли","Правила сложности домена"),
         "threshold":("Порог блокировки","0–999 попыток, 0 отключает блокировку"),
         "duration":("Блокировка, мин.","0–99999 минут, 0 до разблокировки администратором"),
         "window":("Сброс счётчика, мин.","1–99999 минут")}
WEEK = dict(enumerate(("Ежедневно","Понедельник","Вторник","Среда","Четверг","Пятница","Суббота","Воскресенье"), -1))


def human_size(size):
    for unit in ("Б", "КиБ", "МиБ", "ГиБ", "ТиБ"):
        if size < 1024 or unit == "ТиБ":
            return f"{size:.1f} {unit}" if unit != "Б" else f"{size} Б"
        size /= 1024


def error_name(value):
    return {"ok":"Успешно", "error":"Ошибка", "accepted":"В очереди", "integrity":"Нарушена целостность",
            "restore_failed":"Не все компоненты восстановлены", "archive_missing":"Архив не найден",
            "interrupted":"Прервано перезапуском службы"}.get(value, DIRECTORY_ERRORS.get(value, value))


def confirm(form, phrase):
    form.note("Для подтверждения введите", WHITE)
    entry = form.field("confirmation", "Подтверждение")
    entry.setMaxLength(320)
    entry.setPlaceholderText(phrase)
    form.note(phrase, WHITE)
    form.submit.setEnabled(False)
    def validate():
        flag = form.inputs.get("retired")
        form.submit.setEnabled(entry.text().strip() == phrase and (not flag or flag.isChecked()))
    entry.textChanged.connect(validate)
    if "retired" in form.inputs:
        form.inputs["retired"].toggled.connect(validate)
    return execute(form)


class AdminActions:
    def check_roles(self):
        self.refresh(message="Проверены назначения в каталоге и доступность LDAP владельцев.")

    def candidates(self, seize):
        r = self.selected
        if not r or r["status"] != ("warn" if seize else "ok"):
            return {}
        return {n["id"]:n["host"] for n in self.data["nodes"] if n["writable"] and n["ms"] is not None
                and n["id"] != r["owner"] and (not seize or n["local"])}

    def move_role(self, seize):
        r, choices = self.selected, self.candidates(seize)
        if not choices:
            return
        title = ("Захват" if seize else "Перенос") + " · " + r["name"]
        form = Form(self, title, "Продолжить")
        form.note("Текущий владелец · " + r["host"], WHITE)
        form.choice("target", "Новый владелец", choices, next(iter(choices)))
        form.note("Проверьте репликацию и наличие резервной копии. Операция затронет одну роль.")
        if not execute(form):
            return
        target = form.values["target"]
        form = Form(self, title, "Захватить" if seize else "Перенести", True)
        form.note(r["host"] + "   →   " + choices[target], WHITE)
        if seize:
            form.note("Отсутствие связи не доказывает потерю DC. Захват допустим только при окончательной "
                      "утрате владельца. Возврат старой базы DC может привести к конфликту владельцев и RID.", RED)
            form.flag("retired", "Прежний DC выведен навсегда и не будет включён", False)
        phrase = ("SEIZE" if seize else "TRANSFER") + " " + r["id"] + " " + choices[target]
        if confirm(form, phrase):
            self.post(dict(action="seize" if seize else "transfer", role=r["id"], target=target,
                           version=r["version"], owner=r["owner"], **form.values),
                      "Роль принята на " + choices[target] + ". После репликации обновите список.")

    def pick(self, kinds, title):
        choices = [x for x in self.directory.items.values() if x["kind"] in kinds]
        if kinds == ("group","user"):
            choices = [x for x in choices if not x["readonly"] and (x["kind"] == "user" or x["security"])]
        form = Picker(self, title, choices, "Выбрать")
        if execute(form):
            return form.picked

    def pick_object(self):
        item = self.pick(("root","container","user","group","computer","ou"), "Объект домена")
        if item:
            self.object_id = item["id"]
            self.query = self.focus = self.filter_text = ""
            self.page = 0
            self.refresh()

    def grant(self, action="grant"):
        obj, r = self.data["object"], self.selected
        subject = self.pick(("group","user"), "Выберите пользователя или группу безопасности")
        if not subject:
            return
        form = Form(self, "Изменить разрешение" if action == "change" else "Добавить разрешение")
        form.note(obj["dn"])
        if action == "change":
            form.note("Заменить · " + r["name"] + " · " + PERMISSIONS[r["template"]], RED)
        form.note(subject["dn"], WHITE)
        form.choice("permission", "Разрешить", PERMISSIONS, r["template"] if action != "grant" else "list")
        form.note("Сброс пароля распространяется на вложенных пользователей. Остальные права касаются только OU.")
        if execute(form):
            self.post(dict(action="grant" if action == "copy" else action, object_id=obj["id"],
                           version=obj["version"], subject=subject["id"], **form.values,
                           entry=r["id"] if action == "change" else ""))

    def remove_grant(self):
        obj, r = self.data["object"], self.selected
        if ask(self, "Удалить разрешение", obj["dn"] + "\n" + r["name"] + " · " + PERMISSIONS[r["template"]],
               "Удалить", True):
            self.post(dict(action="remove", entry=r["id"], object_id=obj["id"], version=obj["version"]))

    def inheritance(self):
        obj = self.data["object"]
        enable = not obj["inheriting"]
        form = Form(self, ("Включить" if enable else "Отключить") + " наследование", "Применить", True)
        form.note(obj["dn"], WHITE)
        form.note("Явные разрешения сохранятся, включая ранее скопированные. Дополнительно применятся права родителя."
                  if enable else "Унаследованные записи станут явными. Изменения прав родителя перестанут применяться.", RED)
        if confirm(form, obj["name"]):
            self.post(dict(action="inherit", inheriting=enable, object_id=obj["id"], version=obj["version"], **form.values))

    def effective(self):
        user = self.pick(("user",), "Оценить права пользователя")
        if not user:
            return
        obj, serial = self.data["object"], self.serial
        def done(result):
            if serial != self.serial:
                return
            if isinstance(result, ClientError):
                self.message(str(result), RED)
                return
            form = Form(self, "Оценка прав · " + result["name"], "Закрыть")
            form.note(obj["dn"])
            form.note("Общие права по DACL и группам пользователя. Права на отдельные атрибуты, "
                      "привилегии и условия входа могут изменить фактический доступ.")
            for name, allowed in result["rights"].items():
                form.note(("Да   ·   " if allowed else "Нет   ·   ") + name, GREEN if allowed else WHITE)
            execute(form)
        self.request.emit("GET", "infra/security?object_id=" + obj["id"] + "&subject=" + user["id"], None, done)

    def edit_policy(self):
        p = self.data["policy"]
        form = Form(self, "Доменная политика паролей", "Применить", True)
        for key,(title,note) in RULES.items():
            value = p["values"][key]
            if key == "complexity":
                form.flag(key, title, value)
            else:
                form.field(key, title, str(value)).setToolTip(note)
        form.note("Изменения затрагивают весь домен. Максимальный срок и порог 0 отключают ограничения. "
                  "Блокировка 0 требует ручной разблокировки. Учитывайте отдельные политики PSO.", RED)
        if confirm(form, self.identity["realm"]):
            self.post(dict(action="policy", version=p["version"], confirmation=form.values.pop("confirmation"),
                           rules=form.values))

    def new_backup(self, base=None):
        form = Form(self, "Инкрементальная копия" if base else "Полная резервная копия", "Создать")
        if base:
            form.note("Основа · " + base["name"] + " · " + base["id"], WHITE)
            form.note("Samba создаст полный временный архив. SADM сохранит изменённые блоки. "
                      "Для восстановления потребуется вся цепочка, вплоть до полной копии.", RED)
        form.note("Локальная копия Samba AD на " + self.identity["controller"] +
                  ". Проверьте свободное место. Во время копирования возможны задержки записи.")
        form.field("description", "Описание", base["description"] if base else "").setMaxLength(180)
        form.note("Не указывайте пароли. Архив останется на сервере.")
        if execute(form):
            self.post(dict(action="create", base=base["id"] if base else None, **form.values), "Создание запрошено")

    def backup_schedule(self):
        cfg = self.data["settings"]
        form = Form(self, "Расписание · время сервера " + self.data["zone"])
        form.flag("enabled", "Включить плановое копирование", cfg["enabled"])
        form.choice("weekday", "Период", WEEK, cfg["weekday"])
        form.field("cron", "Cron (5 полей)", cfg.get("cron", "")).setMaxLength(96)
        form.note("При заполненном cron учитывается только он. Очистите поле для обычного расписания.")
        for key,title,n in (("hour","Часы",24), ("minute","Минуты",60)):
            form.choice(key, title, {i:f"{i:02}" for i in range(n)}, cfg[key])
        form.note(f'После успешного запуска останется до {cfg["keep"]} исправных плановых копий.')
        if execute(form):
            self.post(dict(action="schedule", revision=cfg["revision"], **form.values))

    def retention(self):
        cfg = self.data["settings"]
        form = Form(self, "Политика хранения")
        form.choice("keep", "Плановых копий", {i:str(i) for i in range(1,366)}, cfg["keep"])
        form.note("После успешной плановой копии более старые исправные плановые копии сверх лимита "
                  "будут удалены. Ручные копии и каталоги восстановления сохранятся.", RED)
        if execute(form):
            self.post(dict(action="retention", revision=cfg["revision"], **form.values))

    def backup_action(self, action):
        item = self.selected
        data = dict(action=action, backup=item["id"])
        if action in ("restore","delete"):
            restore = action == "restore"
            form = Form(self, "Проверочное восстановление" if restore else "Удаление копии",
                        "Восстановить" if restore else "Удалить", True)
            form.note(item["name"] + " · " + item["description"], WHITE)
            form.note("Samba развернёт копию в отдельный каталог на сервере без запуска DC и замены рабочей базы. "
                      "Потребуется дополнительное место. Каталог остаётся до удаления администратором."
                      if restore else "Архив будет удалён с сервера без возможности отмены. "
                      "Ранее восстановленные каталоги сохранятся.", RED)
            if not confirm(form, action.upper() + " " + item["id"]):
                return
            data.update(form.values)
        self.post(data, "Задание принято")
