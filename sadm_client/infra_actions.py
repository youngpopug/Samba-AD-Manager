"""Forms and explicit confirmations for infrastructure operations."""
from .i18n import tr, catalog
import json
from pathlib import Path
import shlex

from PySide6.QtWidgets import QFileDialog

from .forms import Form, Picker, ask
from .theme import RED, GREEN

FLAGS = catalog({0:"Включена", 1:"Без пользователей", 2:"Без компьютеров", 3:"Отключена"})
OPTIONS = catalog({0:"Включена", 1:"Отключена", 2:"Принудительно", 3:"Принудительная, отключена"})
SWITCH = catalog({None:"Не задано", 1:"Включено", 0:"Отключено"})
SETTINGS = catalog({
    "NoControlPanel":"Запрет панели управления",
    "NoRun":"Запрет команды «Выполнить»",
    "NoChangingWallPaper":"Запрет смены обоев",
    "DisableWindowsConsumerFeatures":"Отключить предложения Windows",
})
RECORDS = dict.fromkeys(("A", "AAAA", "CNAME", "PTR", "MX", "SRV", "TXT", "NS"))


def execute(form):
    result = form.exec()
    form.deleteLater()
    return bool(result)


def save(parent, suggestion, data):
    path, _ = QFileDialog.getSaveFileName(parent, tr("Сохранить JSON"), suggestion, "JSON (*.json)")
    if path:
        try:
            Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            parent.message(tr("Файл сохранён"), GREEN)
        except OSError:
            parent.message(tr("Не удалось сохранить файл. Проверьте путь и права."), RED)


def profile(text):
    item = json.loads(text)
    if (not isinstance(item, dict) or set(item) != {"format", "name", "flags", "description", "settings"}
            or item["format"] != "SADM-GPO-1" or not isinstance(item["settings"], dict)
            or not isinstance(item["name"], str) or not 1 <= len(item["name"]) <= 128
            or not isinstance(item["description"], str) or len(item["description"]) > 1024
            or type(item["flags"]) is not int or item["flags"] not in FLAGS
            or any(k not in SETTINGS or type(v) is not int or v not in (0, 1)
                   for k, v in item["settings"].items())):
        raise ValueError
    return item


class Actions:
    def policy_payload(self, action):
        return dict(policy=self.selected["id"], version=self.selected["version"], action=action)

    def policy_form(self, action="create", template=None):
        create = action == "create"
        copying = action == "copy"
        item = (template or {}) if create else self.selected
        title = {"create":tr("Создать GPO"), "edit":tr("Изменить GPO"), "copy":tr("Копировать профиль GPO")}[action]
        f = Form(self, title, tr("Создать") if create or copying else tr("Сохранить"))
        name = f.field("name", tr("Имя политики"))
        name.setMaxLength(128)
        name.setText(item.get("name", "") + (tr(" — копия") if copying else ""))
        if copying:
            f.note(tr("Копируются описание, состояние и четыре поддерживаемых параметра. "
                   "Связи, делегирование и прочие файлы SYSVOL не переносятся."))
        else:
            f.field("description", tr("Описание"), item.get("description", ""))
            f.choice("flags", tr("Состояние"), FLAGS, item.get("flags", 0))
            settings = item.get("settings", {}) if create else self.detail["settings"]
            ready = create or self.detail.get("gpt") == item.get("number")
            f.note(tr("Параметры Windows · первые три для пользователя, последний для компьютера.")
                   if ready else tr("Параметры недоступны. Проверьте версии AD и SYSVOL."))
            for key, title in SETTINGS.items():
                f.choice(key, title, SWITCH, settings.get(key)).setEnabled(ready)
        if execute(f):
            data = dict(action="create") if create else self.policy_payload(action)
            if not copying:
                values = {k:f.values.pop(k) for k in SETTINGS}
                data["settings"] = {k:v for k, v in values.items() if ready and v != settings.get(k)}
                if create:
                    data["settings"] = {k:v for k, v in values.items() if v is not None}
            self.post(dict(data, **f.values), tr("Политика сохранена"))

    def delete_policy(self):
        if ask(self, tr("Удалить GPO"), self.selected["name"] + tr("\nБудут удалены объект AD и файлы политики в SYSVOL."),
               tr("Удалить"), True):
            self.post(self.policy_payload("delete"), tr("Политика удалена"))

    def export_policy(self):
        if ask(self, tr("Экспорт профиля SADM"), tr("В файл войдут имя, описание, состояние и поддерживаемые параметры. "
               "Связи, права и прочее содержимое SYSVOL в профиль не входят."), tr("Продолжить")):
            save(self, "sadm-policy.json", dict(format="SADM-GPO-1", settings=self.detail["settings"],
                 **{k:self.selected[k] for k in ("name", "description", "flags")}))

    def import_policy(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("Импорт профиля SADM"), "", "JSON (*.json)")
        if path:
            try:
                with open(path, "rb") as f:
                    data = f.read(65537)
                if len(data) > 65536:
                    raise ValueError
                self.policy_form(template=profile(data.decode("utf-8")))
            except (OSError, ValueError, RecursionError):
                self.message(tr("Не удалось прочитать профиль SADM-GPO-1. Проверьте формат JSON и размер до 64 КиБ."), RED)

    def binding(self, targets, inherit=False):
        f = Form(self, tr("Наследование") if inherit else tr("Связать политику"))
        if inherit:
            targets = [x for x in targets if x["dn"].upper().startswith("OU=")]
            f.note(tr("Блокировка касается всех обычных связей, унаследованных подразделением."))
        if not targets:
            f.deleteLater()
            return self.message(tr("Нет доступных объектов."), RED)
        choice = f.choice("target", tr("Расположение"), {r["id"]:r["dn"] for r in targets}, targets[0]["id"])
        current = lambda: next(r for r in targets if r["id"] == choice.currentData())
        if not inherit:
            opt = f.choice("options", tr("Связь"), OPTIONS, 0)
        def update():
            o = current()
            if inherit:
                f.submit.setText(tr("Разрешить наследование") if o["blocked"] else tr("Заблокировать наследование"))
            else:
                opt.setCurrentIndex(o["links"].get(self.selected["dn"].lower(), 0))
            choice.setToolTip(o["dn"])
        choice.currentIndexChanged.connect(update)
        update()
        if execute(f):
            data = self.policy_payload("inherit" if inherit else "link")
            self.post(dict(data, target_version=current()["version"], **f.values))

    def unbind(self, obj):
        if ask(self, tr("Снять связь"), self.selected["name"] + "\n" + obj["dn"], tr("Снять"), True):
            self.post(dict(self.policy_payload("unlink"), target=obj["id"], target_version=obj["version"]))

    def delegate(self):
        choices = [o for o in self.directory.items.values()
                   if o["kind"] == "user" or o["kind"] == "group" and o["security"]]
        f = Picker(self, tr("Право применения политики"), choices, tr("Предоставить"),
                   tr("Добавится явное разрешение Apply Group Policy. Существующие разрешения сохранятся."))
        if execute(f):
            self.post(dict(self.policy_payload("delegate"), target=f.picked["id"]))

    def revoke(self, obj):
        if ask(self, tr("Отозвать явное право применения"), obj["dn"], tr("Отозвать"), True):
            self.post(dict(self.policy_payload("revoke"), target=obj["id"]))

    def new_zone(self):
        f = Form(self, tr("Новая зона DNS"), tr("Создать"))
        f.field("zone", tr("Имя зоны"))
        f.note(tr("Зона с безопасными обновлениями в DomainDnsZones. Для обратной зоны укажите, например, 2.0.192.in-addr.arpa."))
        if execute(f):
            self.post(dict(action="zone_create", **f.values), tr("Зона создана"))

    def delete_zone(self, z):
        if ask(self, tr("Удалить пустую зону"), z["name"], tr("Удалить"), True):
            self.post(dict(action="zone_delete", zone=z["name"], version=z["version"]), tr("Зона удалена"))

    def record_form(self, action="add"):
        edit = action == "edit"
        r = self.selected if action != "add" else {}
        f = Form(self, (tr("Изменить запись") if edit else tr("Создать запись")) + " · " + self.zone)
        name = f.field("name", tr("Имя узла"))
        name.setMaxLength(253)
        name.setText(r.get("name", "") if action != "copy" else "")
        name.setPlaceholderText(tr("Относительное имя или @"))
        name.setEnabled(not edit)
        t = f.choice("record", tr("Тип"), {k:k for k in RECORDS}, r.get("record", "A"))
        t.setEnabled(not edit)
        value = f.field("value", tr("Значение"))
        value.setMaxLength(1024)
        value.setText(r.get("value", ""))
        def example():
            value.setPlaceholderText({"A":"192.0.2.10", "AAAA":"2001:db8::10", "SRV":tr("хост порт приоритет вес"),
                                      "MX":tr("хост приоритет"), "TXT":tr("Строка до 255 байт")}.get(t.currentData(), tr("Полное DNS-имя")))
        t.currentIndexChanged.connect(example)
        example()
        f.field("ttl", tr("TTL, секунд"), str(r.get("ttl", 3600)))
        if execute(f):
            data = dict(action="edit" if edit else "add", zone=self.zone, **f.values)
            if edit:
                data.update(version=r["version"], previous=r["id"])
            self.post(data, tr("Запись DNS сохранена"))

    def delete_record(self):
        r = self.selected
        if ask(self, tr("Удалить запись DNS"), f'{self.zone}\n{r["name"]}   {r["record"]}   {r["value"]}', tr("Удалить"), True):
            self.post(dict(action="delete", zone=self.zone, name=r["name"], record=r["record"],
                           version=r["version"], previous=r["id"]), tr("Запись DNS удалена"))

    def edit_controller(self):
        r = self.selected
        f = Form(self, tr("Изменить объект сервера"))
        f.note(r["host"] + " · " + r["site"])
        f.field("description", tr("Описание"), r["description"])
        if execute(f):
            self.post(dict(controller=r["id"], version=r["version"], **f.values))

    def join(self):
        f = Form(self, tr("Добавить контроллер"), tr("Обновить список"))
        f.note(tr("На новом сервере настройте уникальное полное имя, DNS действующего DC и синхронизацию времени. "
               "Для подготовленного узла Samba выполните от root следующую команду. Пароль вводится по запросу на узле."))
        command = shlex.join(["samba-tool", "domain", "join", self.identity["realm"], "DC",
                              "--server=" + self.identity["controller"], "-U", self.identity["username"]])
        w = f.field("command", tr("На новом DC"))
        w.setMaxLength(1024)
        w.setText(command)
        w.setReadOnly(True)
        w.selectAll()
        f.note(tr("После успешного присоединения настройте DNS, SYSVOL и запустите службу AD DC на новом сервере. "
               "Обновите список и проверьте репликацию."))
        if execute(f):
            self.refresh()

    def kcc(self):
        if ask(self, tr("Пересчитать топологию"), tr("Запустить KCC на ") + self.identity["controller"] + "?", tr("Запустить")):
            self.post(dict(action="kcc"), tr("Запрос KCC принят"))

    def sync(self):
        r = self.selected
        if ask(self, tr("Входящая репликация"), f'{r["name"]} → {self.identity["controller"]}\n{r["nc"]}', tr("Запустить")):
            self.post(dict(action="sync", connection=r["id"]), tr("Синхронизация запрошена. Обновите связи для проверки."))

    def interval(self):
        r = self.selected
        f = Form(self, tr("Интервал межсайтовой репликации"))
        f.note(r["name"] + tr(" · от 15 до 10 080 минут с шагом 15. Изменение действует на все сайты этой связи."))
        f.field("minutes", tr("Минуты"), str(r["minutes"]))
        if execute(f):
            self.post(dict(action="interval", site_link=r["id"], version=r["version"], **f.values))

    def schedule_title(self):
        return tr('Каждые {0} мин').format(self.schedule.interval() // 60000) if self.schedule.isActive() else tr("Расписание")

    def set_schedule(self):
        f = Form(self, tr("Расписание диагностики"))
        f.note(tr("Автоматический запуск в этом клиенте до завершения текущего сеанса. Результаты доступны в журнале диагностики."))
        f.choice("minutes", tr("Интервал"), {0:tr("Отключить"), 1:tr("1 мин"), 5:tr("5 мин"), 10:tr("10 мин"), 15:tr("15 мин")},
                 self.schedule.interval()//60000 if self.schedule.isActive() else 0)
        if execute(f):
            minutes = f.values["minutes"]
            self.schedule.stop()
            if minutes:
                self.schedule.start(minutes * 60000)
            self.actions["schedule"].setText(" " + self.schedule_title())

    def save_report(self):
        save(self, "sadm-diagnostics.json", {k:self.data[k] for k in ("controller", "checked", "duration", "items")})
