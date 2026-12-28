"""Administrative dialogs. The server independently checks targets and confirmations."""
from .i18n import tr, catalog
from .forms import Form, Picker, ask
from .infra_actions import execute
from .network import ClientError, DIRECTORY_ERRORS
from .theme import GREEN, RED, WHITE

ROLE = catalog({"PDC":("Эмулятор PDC","PDC"), "RID":("Мастер RID","RID"),
        "Infrastructure":("Мастер инфраструктуры","IM"), "Schema":("Мастер схемы","SM"),
        "Domain Naming":("Мастер именования доменов","DNM")})
PERMISSIONS = catalog({"list":"Список дочерних объектов", "read":"Чтение подразделения",
               "describe":"Изменение описания OU", "reset":"Сброс пароля пользователей-потомков"})
RULES = catalog({"length":("Минимальная длина","1–128 символов"),
         "history":("История паролей","0–24 предыдущих пароля"),
         "min_age":("Минимальный срок, дн.","0–998 дней"),
         "max_age":("Максимальный срок, дн.","0–999 дней, 0 отключает истечение"),
         "complexity":("Требовать сложные пароли","Правила сложности домена"),
         "threshold":("Порог блокировки","0–999 попыток, 0 отключает блокировку"),
         "duration":("Блокировка, мин.","0–99999 минут, 0 до разблокировки администратором"),
         "window":("Сброс счётчика, мин.","1–99999 минут")})
WEEK = catalog(dict(enumerate(("Ежедневно","Понедельник","Вторник","Среда","Четверг","Пятница","Суббота","Воскресенье"), -1)))


def human_size(size):
    for unit in (tr("Б"), tr("КиБ"), tr("МиБ"), tr("ГиБ"), tr("ТиБ")):
        if size < 1024 or unit == tr("ТиБ"):
            return f"{size:.1f} {unit}" if unit != tr("Б") else tr('{0} Б').format(size)
        size /= 1024


def error_name(value):
    return {"ok":tr("Успешно"), "error":tr("Ошибка"), "accepted":tr("В очереди"), "integrity":tr("Нарушена целостность"),
            "restore_failed":tr("Не все компоненты восстановлены"), "archive_missing":tr("Архив не найден"),
            "interrupted":tr("Прервано перезапуском службы")}.get(value, DIRECTORY_ERRORS.get(value, value))


def confirm(form, phrase):
    form.note(tr("Для подтверждения введите"), WHITE)
    entry = form.field("confirmation", tr("Подтверждение"))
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
        self.refresh(message=tr("Проверены назначения в каталоге и доступность LDAP владельцев."))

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
        title = (tr("Захват") if seize else tr("Перенос")) + " · " + r["name"]
        form = Form(self, title, tr("Продолжить"))
        form.note(tr("Текущий владелец · ") + r["host"], WHITE)
        form.choice("target", tr("Новый владелец"), choices, next(iter(choices)))
        form.note(tr("Проверьте репликацию и наличие резервной копии. Операция затронет одну роль."))
        if not execute(form):
            return
        target = form.values["target"]
        form = Form(self, title, tr("Захватить") if seize else tr("Перенести"), True)
        form.note(r["host"] + "   →   " + choices[target], WHITE)
        if seize:
            form.note(tr("Отсутствие связи не доказывает потерю DC. Захват допустим только при окончательной "
                      "утрате владельца. Возврат старой базы DC может привести к конфликту владельцев и RID."), RED)
            form.flag("retired", tr("Прежний DC выведен навсегда и не будет включён"), False)
        phrase = ("SEIZE" if seize else "TRANSFER") + " " + r["id"] + " " + choices[target]
        if confirm(form, phrase):
            self.post(dict(action="seize" if seize else "transfer", role=r["id"], target=target,
                           version=r["version"], owner=r["owner"], **form.values),
                      tr("Роль принята на ") + choices[target] + tr(". После репликации обновите список."))

    def pick(self, kinds, title):
        choices = [x for x in self.directory.items.values() if x["kind"] in kinds]
        if kinds == ("group","user"):
            choices = [x for x in choices if not x["readonly"] and (x["kind"] == "user" or x["security"])]
        form = Picker(self, title, choices, tr("Выбрать"))
        if execute(form):
            return form.picked

    def pick_object(self):
        item = self.pick(("root","container","user","group","computer","ou"), tr("Объект домена"))
        if item:
            self.object_id = item["id"]
            self.query = self.focus = self.filter_text = ""
            self.page = 0
            self.refresh()

    def grant(self, action="grant"):
        obj, r = self.data["object"], self.selected
        subject = self.pick(("group","user"), tr("Выберите пользователя или группу безопасности"))
        if not subject:
            return
        form = Form(self, tr("Изменить разрешение") if action == "change" else tr("Добавить разрешение"))
        form.note(obj["dn"])
        if action == "change":
            form.note(tr("Заменить · ") + r["name"] + " · " + PERMISSIONS[r["template"]], RED)
        form.note(subject["dn"], WHITE)
        form.choice("permission", tr("Разрешить"), PERMISSIONS, r["template"] if action != "grant" else "list")
        form.note(tr("Сброс пароля распространяется на вложенных пользователей. Остальные права касаются только OU."))
        if execute(form):
            self.post(dict(action="grant" if action == "copy" else action, object_id=obj["id"],
                           version=obj["version"], subject=subject["id"], **form.values,
                           entry=r["id"] if action == "change" else ""))

    def remove_grant(self):
        obj, r = self.data["object"], self.selected
        if ask(self, tr("Удалить разрешение"), obj["dn"] + "\n" + r["name"] + " · " + PERMISSIONS[r["template"]],
               tr("Удалить"), True):
            self.post(dict(action="remove", entry=r["id"], object_id=obj["id"], version=obj["version"]))

    def inheritance(self):
        obj = self.data["object"]
        enable = not obj["inheriting"]
        form = Form(self, (tr("Включить") if enable else tr("Отключить")) + tr(" наследование"), tr("Применить"), True)
        form.note(obj["dn"], WHITE)
        form.note(tr("Явные разрешения сохранятся, включая ранее скопированные. Дополнительно применятся права родителя.")
                  if enable else tr("Унаследованные записи станут явными. Изменения прав родителя перестанут применяться."), RED)
        if confirm(form, obj["name"]):
            self.post(dict(action="inherit", inheriting=enable, object_id=obj["id"], version=obj["version"], **form.values))

    def effective(self):
        user = self.pick(("user",), tr("Оценить права пользователя"))
        if not user:
            return
        obj, serial = self.data["object"], self.serial
        def done(result):
            if serial != self.serial:
                return
            if isinstance(result, ClientError):
                self.message(str(result), RED)
                return
            form = Form(self, tr("Оценка прав · ") + result["name"], tr("Закрыть"))
            form.note(obj["dn"])
            form.note(tr("Общие права по DACL и группам пользователя. Права на отдельные атрибуты, "
                      "привилегии и условия входа могут изменить фактический доступ."))
            for name, allowed in result["rights"].items():
                form.note((tr("Да   ·   ") if allowed else tr("Нет   ·   ")) + name, GREEN if allowed else WHITE)
            execute(form)
        self.request.emit("GET", "infra/security?object_id=" + obj["id"] + "&subject=" + user["id"], None, done)

    def edit_policy(self):
        p = self.data["policy"]
        form = Form(self, tr("Доменная политика паролей"), tr("Применить"), True)
        for key,(title,note) in RULES.items():
            value = p["values"][key]
            if key == "complexity":
                form.flag(key, title, value)
            else:
                form.field(key, title, str(value)).setToolTip(note)
        form.note(tr("Изменения затрагивают весь домен. Максимальный срок и порог 0 отключают ограничения. "
                  "Блокировка 0 требует ручной разблокировки. Учитывайте отдельные политики PSO."), RED)
        if confirm(form, self.identity["realm"]):
            self.post(dict(action="policy", version=p["version"], confirmation=form.values.pop("confirmation"),
                           rules=form.values))

    def new_backup(self, base=None):
        form = Form(self, tr("Инкрементальная копия") if base else tr("Полная резервная копия"), tr("Создать"))
        if base:
            form.note(tr("Основа · ") + base["name"] + " · " + base["id"], WHITE)
            form.note(tr("Samba создаст полный временный архив. SADM сохранит изменённые блоки. "
                      "Для восстановления потребуется вся цепочка, вплоть до полной копии."), RED)
        from .destinations import describe
        if self.data.get("storage"):
            form.note(describe(self.data["storage"]))
        form.note(tr("Копия Samba AD на ") + self.identity["controller"] +
                  tr(". Проверьте свободное место. Во время копирования возможны задержки записи."))
        form.field("description", tr("Описание"), base["description"] if base else "").setMaxLength(180)
        form.note(tr("Не указывайте пароли. Архив будет записан в выбранное хранилище."))
        if execute(form):
            self.post(dict(action="create", base=base["id"] if base else None, **form.values), tr("Создание запрошено"))

    def backup_schedule(self):
        cfg = self.data["settings"]
        form = Form(self, tr("Расписание · время сервера ") + self.data["zone"])
        form.flag("enabled", tr("Включить плановое копирование"), cfg["enabled"])
        form.choice("weekday", tr("Период"), WEEK, cfg["weekday"])
        form.field("cron", tr("Cron (5 полей)"), cfg.get("cron", "")).setMaxLength(96)
        form.note(tr("При заполненном cron учитывается только он. Очистите поле для обычного расписания."))
        for key,title,n in (("hour",tr("Часы"),24), ("minute",tr("Минуты"),60)):
            form.choice(key, title, {i:f"{i:02}" for i in range(n)}, cfg[key])
        form.note(tr('После успешного запуска останется до {0} исправных плановых копий.').format(cfg['keep']))
        if execute(form):
            self.post(dict(action="schedule", revision=cfg["revision"], **form.values))

    def retention(self):
        cfg = self.data["settings"]
        form = Form(self, tr("Политика хранения"))
        form.choice("keep", tr("Плановых копий"), {i:str(i) for i in range(1,366)}, cfg["keep"])
        form.note(tr("После успешной плановой копии более старые исправные плановые копии сверх лимита "
                  "будут удалены. Ручные копии и каталоги восстановления сохранятся."), RED)
        if execute(form):
            self.post(dict(action="retention", revision=cfg["revision"], **form.values))

    def backup_action(self, action):
        item = self.selected
        data = dict(action=action, backup=item["id"])
        if action in ("restore","delete"):
            restore = action == "restore"
            form = Form(self, tr("Проверочное восстановление") if restore else tr("Удаление копии"),
                        tr("Восстановить") if restore else tr("Удалить"), True)
            form.note(item["name"] + " · " + item["description"], WHITE)
            form.note(tr("Samba развернёт копию в отдельный каталог на сервере без запуска DC и замены рабочей базы. "
                      "Потребуется дополнительное место. Каталог остаётся до удаления администратором.")
                      if restore else tr("Архив будет удалён из хранилища без возможности отмены. "
                      "Ранее восстановленные каталоги сохранятся."), RED)
            if not confirm(form, action.upper() + " " + item["id"]):
                return
            data.update(form.values)
        self.post(data, tr("Задание принято"))
