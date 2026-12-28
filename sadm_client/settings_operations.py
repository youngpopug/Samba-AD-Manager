"""Interactive operations bound to the settings page and the current authenticated session."""
from .i18n import tr
from datetime import datetime, timezone
from pathlib import Path
import re
from urllib.parse import urlsplit

from PySide6.QtCore import QTime
from PySide6.QtWidgets import QFileDialog, QTableWidgetItem, QPlainTextEdit

from .admin_actions import human_size, ROLE
from .forms import Form, ask
from .infra import STATUS
from .infra_actions import save, execute
from .network import ClientError, Connection, parse_host
from .preferences import CHANNELS, CHECKS, EVENTS, LEVELS, current, formatted, number
from .schedule import next_local
from .theme import styled, RED, GREEN, MUTED


class Operations:
    def favorites(self):
        f = Form(self,tr("Избранные разделы"),tr("Выбрать"))
        for i in range(14):
            f.flag(i,self.dash.nav.button(i).text().strip(),i in self.draft["favorites"])
        if execute(f):
            self.edit("favorites",[k for k,v in f.values.items() if v])

    def session_time(self):
        seconds = max(0,self.dash.identity["expires_in"]-int((datetime.now().astimezone()-self.started).total_seconds()))
        self.since.setText(tr('Вход · {0}     Осталось · {1:02}:{2:02}').format(formatted(self.started), seconds // 60, seconds % 60))

    def check_session(self):
        self.message(tr("Проверка полномочий…"))
        def done(reply):
            ok = not isinstance(reply, ClientError)
            text = tr("Сервер подтвердил доступ администратора") if ok else str(reply)
            self.check_label.setText(text)
            styled(self.check_label,"font-size:13px;color:"+(GREEN if ok else RED))
            self.feedback(text,ok)
        self.dash.infra.request.emit("GET","session",None,done)

    def ca_title(self):
        self.pick.setText(Path(self.ca).name[:27] if self.ca else tr("Системное доверие"))
        self.pick.setToolTip(self.ca or tr("Выбор сертификата"))

    def certificate(self):
        if self.ca and ask(self,tr("Сертификат"),tr("Перейти на системное доверие? Для выбора другого файла нажмите «Отмена»."),tr("Системное доверие")):
            self.ca = ""
        else:
            path,_ = QFileDialog.getOpenFileName(self,tr("Сертификат или CA"),"","PEM (*.crt *.cer *.pem)")
            if path:
                self.ca = path
        self.ca_title()

    def probe(self, connect=False):
        try:
            host = parse_host(self.address.text())
        except ClientError as error:
            return self.message(str(error),RED)
        ca = self.ca
        self.message(tr("Проверка HTTPS и домена…"))
        def done(realm):
            if isinstance(realm,ClientError):
                return self.message(str(realm),RED)
            if realm is None:
                return self.message(tr("Нет ответа службы SADM."),RED)
            self.message(tr('Служба SADM доступна · {0} · {1}').format(host, realm),GREEN)
            if connect and ask(self,tr("Смена подключения"),tr('Завершить текущий сеанс и перейти ко входу на {0} ({1})? Несохранённые параметры будут потеряны.').format(host, realm),tr("Ко входу")):
                self.change_server.emit(host,ca)
        self.verify.emit(host,ca,done)

    def reconnect(self):
        self.probe(True)

    def pick_host(self, row, column):
        if 0 <= row < len(self.controllers):
            self.address.setText(self.controllers[row]["host"])

    def load_hosts(self):
        if self.loading_hosts:
            return
        self.loading_hosts = True
        self.message(tr("Получение списка контроллеров…"))
        def done(data):
            self.loading_hosts = False
            if isinstance(data, ClientError):
                return self.message(str(data), RED)
            self.controllers = data.get("items",[])
            fill(self.hosts,[(c["host"],c.get("ip") or "—", c.get("site","—"),
                              " ".join(ROLE.get(r,(r,r))[1] for r in c.get("roles",[])) or "—",
                              tr("Нет связи") if c.get("ms") is None else str(c["ms"])+tr(" мс"))
                             for c in self.controllers])
            self.message(tr('Контроллеров в домене · {0}').format(len(self.controllers)),GREEN)
            if current["nearest"]:
                self.nearest()
        self.dash.infra.request.emit("GET","infra/controllers",None,done)

    def nearest(self):
        import time
        hosts = [x["host"] for x in self.controllers[:12] if x.get("host")]
        start_text = self.address.text()
        ca = self.ca
        times = []
        def check(host):
            start = time.monotonic()
            realm = Connection(parse_host(host),ca).probe(timeout=3)
            return realm, time.monotonic()-start, host
        def received(result):
            if result and result[0] == self.dash.realm:
                times.append(result)
                if self.address.text() == start_text or self.address.text() in hosts:
                    self.address.setText(min(times)[2])
                    self.message(tr("Предложен ближайший доступный SADM · ")+min(times)[2],GREEN)
        for host in hosts:
            self.monitor.task(lambda h=host:check(h),received)

    def configure(self,key):
        form = Form(self,CHANNELS[key],tr("Применить"))
        old = self.monitor.channels.get(key,{})
        form.note(tr("Настройка действует до выхода. Передаётся только название события и уровень. Для проверки используйте тестовую отправку."))
        if key=="mail":
            form.field("host",tr("Сервер SMTP с TLS"),old.get("host",""))
            form.field("port",tr("Порт"),old.get("port","465"))
            form.field("sender",tr("Отправитель"),old.get("sender",""))
            form.field("target",tr("Получатель"),old.get("target",""))
            form.field("login",tr("Логин SMTP"),old.get("login",""))
            form.field("secret",tr("Пароль SMTP"),secret=True)
        elif key=="telegram":
            form.field("target",tr("ID чата"),old.get("target",""))
            form.field("secret",tr("Токен бота"),secret=True)
        else:
            form.field("url",tr("URL вебхука HTTPS"),secret=True).setMaxLength(2048)
        if old:
            form.flag("remove",tr("Отключить канал"),False)
            form.note(tr("Оставьте секретное поле пустым, чтобы сохранить текущее значение."))
        if not execute(form):
            return
        cfg = form.values
        if cfg.pop("remove",False):
            self.monitor.channels.pop(key,None)
        else:
            valid = True
            if key=="mail":
                valid = bool(cfg["host"] and cfg["port"].isdigit() and 0<int(cfg["port"])<=65535
                             and all(re.fullmatch(r"[^@\s,;]+@[^@\s,;]+",cfg[k]) for k in ("sender","target")))
                if not cfg["secret"] and cfg["host"] == old.get("host") and cfg["port"] == old.get("port"):
                    cfg["secret"] = old.get("secret","")
            elif key=="telegram":
                cfg["secret"] = cfg["secret"] or old.get("secret","")
                valid = bool(cfg["target"] and re.fullmatch(r"[0-9]+:[\w-]+",cfg["secret"]))
            else:
                cfg["url"] = cfg["url"] or old.get("url","")
                try:
                    url = urlsplit(cfg["url"])
                    valid = url.scheme=="https" and url.hostname and not url.username and not url.fragment
                except ValueError:
                    valid = False
            if not valid:
                return self.message(tr("Проверьте параметры канала."),RED)
            self.monitor.channels[key] = cfg
        active = key in self.monitor.channels
        self.channel_text[key].setText(tr("Настроено") if active else tr("Не настроено"))
        styled(self.channel_text[key],"font-size:12px;color:"+(GREEN if active else MUTED))

    def test_channels(self):
        f = Form(self,tr("Тестовое уведомление"),tr("Отправить"))
        f.flag("local",tr("В приложении"),True)
        for key in self.monitor.channels:
            f.flag(key,CHANNELS[key],False)
        if execute(f):
            chosen = [k for k,v in f.values.items() if v]
            if chosen:
                self.monitor.alert("test",force=True,targets=chosen)

    def show_rules(self):
        fill(self.rules,[(EVENTS[r["event"]],LEVELS[r["level"]],", ".join(CHANNELS[c] for c in r["channels"]),
                          tr("Вкл.") if r["enabled"] else tr("Выкл.")) for r in self.draft["rules"]])
        self.rules.horizontalHeader().setSectionResizeMode(0,self.rules.horizontalHeader().ResizeMode.Stretch)
        self.rules.horizontalHeader().setMinimumSectionSize(70)
        for i,r in enumerate(self.draft["rules"]):
            self.rules.item(i,0).setToolTip(EVENTS[r["event"]])

    def edit_rule(self, new):
        rows = list(self.draft["rules"])
        index = -1 if new else self.rules.currentRow()
        if index < 0 and not new:
            return self.message(tr("Выберите правило."),RED)
        existing = rows[index] if index>=0 else {}
        options = {k:v for k,v in EVENTS.items() if k not in ("update","test") and
                   not any(row["event"]==k and i!=index for i,row in enumerate(rows))}
        if not options:
            return self.message(tr("Для всех событий уже созданы правила."),RED)
        f = Form(self,tr("Правило уведомления"),tr("Применить"))
        f.choice("event",tr("Событие"),options,existing.get("event"))
        f.choice("level",tr("Уровень"),LEVELS,existing.get("level","warn"))
        f.flag("enabled",tr("Включено"),existing.get("enabled",True))
        for key,name in CHANNELS.items():
            f.flag(key,name,key in existing.get("channels",["local"]))
        if execute(f):
            rule = f.values
            rule["channels"] = [c for c in CHANNELS if rule.pop(c)]
            if not rule["channels"]:
                return self.message(tr("Нужен хотя бы один канал."),RED)
            if index < 0:
                rows.append(rule)
            else:
                rows[index] = rule
            self.edit("rules",rows)
            self.show_rules()

    def remove_rule(self):
        idx = self.rules.currentRow()
        if idx >= 0 and ask(self,tr("Правила"),tr("Удалить выбранное правило?"),tr("Удалить"),True):
            self.edit("rules",[r for i,r in enumerate(self.draft["rules"]) if i!=idx])
            self.show_rules()

    def view_text(self,title,text):
        form = Form(self,title,tr("Закрыть"))
        area = QPlainTextEdit()
        area.setReadOnly(True)
        area.setPlainText(text or tr("Нет записей"))
        area.setMinimumHeight(285)
        form.form.addRow(area)
        execute(form)

    def alert_history(self):
        self.monitor.unread = 0
        self.monitor.changed.emit()
        lines = []
        for a in self.monitor.alerts:
            stamp = formatted(datetime.fromtimestamp(a["time"],timezone.utc))
            delivery = ", ".join(CHANNELS[c]+(tr(" · ошибка") if c in a["failed"] else " · OK") for c in a["channels"])
            lines.append(f'{stamp}  {EVENTS[a["event"]]} · {LEVELS[a["level"]]}\n{delivery}')
        self.view_text(tr("История уведомлений"),"\n\n".join(lines))

    def results(self):
        rows = []
        for report in self.monitor.results:
            count = sum(status in ("warn","error") for _,status,_ in report["checks"])
            rows.append((formatted(datetime.fromisoformat(report["when"])), tr("Базовая") if report["basic"] else tr("Расширенная"),
                         len(report["checks"]),tr('Замечаний {0}').format(count) if count else tr("Успешно"),number(report["duration"])))
        fill(self.reports,rows)

    def show_report(self,export=False):
        if not self.monitor.results:
            return self.message(tr("История пуста. Запустите диагностику."),RED)
        entry = self.monitor.results[max(0,self.reports.currentRow())]
        if export:
            return save(self,"sadm-report.json",entry)
        self.view_text(tr("Результаты · ")+formatted(datetime.fromisoformat(entry["when"])),
                       "\n".join(f"{CHECKS[k]} · {STATUS[s]}" + (tr(' · {0} мс').format(n) if n is not None else "")
                                 for k,s,n in entry["checks"]))

    def clear_reports(self):
        if ask(self,tr("История проверок"),tr("Очистить локальную историю диагностики этой учётной записи?"),tr("Очистить"),True):
            self.monitor.results.clear()
            self.dash.infra.history["diagnostics"].clear()
            self.store.reports(self.scope,"check",-1)
            self.results()

    def show_diag_log(self):
        self.view_text(tr("Журнал диагностики"), "\n".join(formatted(datetime.fromisoformat(row["when"]))+
                       " · "+row["name"] for row in self.dash.infra.history["diagnostics"]))

    def plan_view(self,idx):
        for widget,visible in [(self.week,idx==1),(self.day,idx==2),(self.cron,idx==3),(self.time,idx!=3)]:
            widget.parentWidget().setVisible(visible)

    def poll_vault(self):
        if self.isVisible() and self.tabs.currentIndex()==3:
            self.load_vault(False)
        else:
            self.vault_poll.stop()

    def load_vault(self,reset=True,update_storage=False):
        if self.busy_vault:
            return
        self.busy_vault = True
        self.storage_buttons()
        def done(data):
            self.busy_vault = False
            if isinstance(data, ClientError):
                self.vault_poll.stop()
                self.apply_schedule.setEnabled(False)
                self.vault = None
                return self.message(str(data),RED)
            self.vault = data
            self.storage_buttons()
            cfg = data["settings"]
            if reset or update_storage:
                self.saved_target = data.get("storage",dict(kind="local",path="/var/lib/sadm-backup"))
                self.revision = cfg.get("revision",0)
                self.restore_storage()
            if reset:
                self.enabled.setChecked(cfg["enabled"])
                self.keep.setValue(cfg["keep"])
                self.week.setCurrentIndex(max(0,cfg["weekday"]))
                self.time.setTime(QTime(cfg.get("hour",2),cfg.get("minute",0)))
                expr = cfg.get("cron","")
                self.cron.setText(expr)
                monthly = re.fullmatch(r"(\d+) (\d+) (\d+) \* \*",expr)
                self.plan.setCurrentIndex(2 if monthly else 3 if expr else 1 if cfg["weekday"]>=0 else 0)
                if monthly:
                    self.day.setValue(int(monthly[3]))
                    self.time.setTime(QTime(int(monthly[2]),int(monthly[1])))
            when = formatted(datetime.fromisoformat(cfg["next"])) if cfg.get("next") else "—"
            self.next_run.setText(tr('Сервер · {0}   Следующий запуск по часам клиента · {1}').format(data['zone'], when))
            self.apply_schedule.setEnabled(not data.get("job"))
            if reset or update_storage:
                if data.get("unavailable"):
                    self.disk.setText(tr("Хранилище недоступно. Проверьте подключение."))
                    styled(self.disk,"font-size:13px;color:"+RED)
                elif self.saved_target["kind"] in ("local","external"):
                    self.disk.setText(tr("Свободно ") + human_size(data["free"]) +
                                      (tr(" из ")+human_size(data["total"]) if data.get("total") else ""))
                    styled(self.disk,"font-size:13px;color:"+GREEN)
            self.archives = data["items"]
            fill(self.copies,[(formatted(datetime.fromisoformat(i["created"])),
                               tr("Плановая") if i["scheduled"] else tr("Инкрем.") if i.get("base") else tr("Полная"),
                               human_size(i["size"]), tr("Успешно") if i["status"]=="ok" else tr("Ошибка"))
                              for i in self.archives])
            if data.get("job"):
                self.message(tr("На контроллере выполняется задание…"))
                self.vault_poll.start()
            elif self.vault_poll.isActive():
                self.vault_poll.stop()
                if data["events"]:
                    ok = data["events"][0]["outcome"]=="ok"
                    self.feedback(tr("Задание завершено") if ok else tr("Ошибка задания. Проверьте историю копий."),ok)
        self.dash.infra.request.emit("GET","infra/backups",None,done)

    def post_vault(self,payload):
        if self.busy_vault:
            return
        self.busy_vault = True
        def done(reply):
            self.busy_vault = False
            if isinstance(reply,ClientError):
                return self.message(str(reply), RED)
            self.dash.infra.recorded.emit("backups")
            if reply.get("queued"):
                self.vault_poll.start()
            self.message(tr("Сервер принял задание") if reply.get("queued") else tr("Параметры сервера сохранены"),GREEN)
            self.load_vault(payload["action"]=="schedule")
        self.dash.infra.request.emit("POST","infra/backups",payload,done)

    def save_vault(self):
        if not self.vault:
            return
        t = self.time.time()
        idx = self.plan.currentIndex()
        cron = (f"{t.minute()} {t.hour()} {self.day.value()} * *" if idx==2 else
                self.cron.text().strip() if idx==3 else "")
        if idx in (2,3):
            try:
                next_local(cron,datetime.now(timezone.utc))
            except ValueError:
                return self.message(tr("Проверьте пять полей cron и календарную дату."),RED)
        if ask(self,tr("Расписание копирования"),tr('Применить настройки на {0}? Лимит плановых копий · {1}. После успешного копирования более старые будут удалены.').format(self.dash.dc, self.keep.value()),
               tr("Применить"), True):
            self.post_vault(dict(action="schedule",enabled=self.enabled.isChecked(),hour=t.hour(),minute=t.minute(),
                            weekday=self.week.currentIndex() if idx==1 else -1,cron=cron,keep=self.keep.value(),
                            revision=self.revision))

    def backup_action(self,action):
        if not self.vault or self.vault.get("job"):
            return self.message(tr("Проверьте доступность хранилища и окончание текущего задания."),RED)
        idx = self.copies.currentRow()
        item = self.archives[idx] if idx >= 0 else None
        payload = dict(action=action)
        if action=="create":
            if self.draft["manual_type"]=="Инкрементальная":
                if not item or not item.get("can_extend"):
                    return self.message(tr("Выберите исправную ручную копию с доступным приращением."), RED)
                payload["base"] = item["id"]
            form = Form(self,tr(self.draft["manual_type"])+tr(" резервная копия"),tr("Создать"))
            form.field("description",tr("Описание")).setMaxLength(180)
            form.note(tr("Проверьте свободное место на контроллере. Для приращения требуется полная исходная цепочка."))
            if not execute(form):
                return
            payload.update(form.values)
        else:
            if not item:
                return self.message(tr("Выберите копию."),RED)
            payload["backup"] = item["id"]
            if action=="restore":
                from .admin_actions import confirm
                form = Form(self,tr("Проверочное восстановление"),tr("Восстановить"),True)
                form.note(tr("Копия разворачивается в отдельном каталоге на контроллере. Рабочая база не заменяется."))
                if not confirm(form,"RESTORE "+item["id"]):
                    return
                payload.update(form.values)
        self.post_vault(payload)



def fill(w, rows):
    old = max(w.currentRow(),0)
    w.setRowCount(len(rows))
    for i, row in enumerate(rows):
        for j, text in enumerate(row):
            cell = QTableWidgetItem(str(text))
            cell.setToolTip(str(text))
            w.setItem(i,j,cell)
    if rows:
        w.selectRow(min(len(rows)-1,old))


