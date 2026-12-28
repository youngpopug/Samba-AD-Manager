"""Session-bound client monitoring. Notification transports never receive AD credentials."""
from .i18n import tr
from collections import deque
from datetime import datetime, timezone
from email.message import EmailMessage
import hashlib
import http.client
import json
import re
import smtplib
import ssl
import time
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal, Slot

from .preferences import CHANNELS, EVENTS, LEVELS, current, local, expression
from .schedule import matches
from .network import ClientError


def https(url, data=None):
    target = urlsplit(url)
    if target.scheme != "https" or not target.hostname or target.username or target.fragment:
        raise ValueError("Invalid endpoint")
    conn = http.client.HTTPSConnection(target.hostname, target.port or 443,
                                       context=ssl.create_default_context(), timeout=8)
    try:
        path = (target.path or "/") + (("?" + target.query) if target.query else "")
        conn.request("GET" if data is None else "POST", path,
                     None if data is None else json.dumps(data).encode(),
                     {"Content-Type":"application/json", "User-Agent":"Samba-AD-Manager"})
        reply = conn.getresponse()
        if not 200 <= reply.status < 300:
            raise OSError("HTTP failure")
        return reply.read(262144)
    finally:
        conn.close()


def latest():
    raw = https("https://api.github.com/repos/youngpopug/Samba-AD-Manager/releases/latest")
    tag = json.loads(raw)["tag_name"].lstrip("v")
    if not re.fullmatch(r"\d{1,5}\.\d{1,5}\.\d{1,5}", tag):
        raise ValueError("Unknown version")
    return tag


def send(channel, config, text):
    if channel == "mail":
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = config["sender"], config["target"], "SADM"
        msg.set_content(text)
        with smtplib.SMTP_SSL(config["host"], int(config["port"]), timeout=8,
                              context=ssl.create_default_context()) as server:
            if config.get("login"):
                server.login(config["login"], config["secret"])
            server.send_message(msg)
    elif channel == "telegram":
        if not re.fullmatch(r"[0-9]+:[\w-]+", config["secret"]):
            raise ValueError("Invalid token")
        https("https://api.telegram.org/bot" + config["secret"] + "/sendMessage",
              {"chat_id":config["target"], "text":text})
    else:
        https(config["url"], {"text":text})


class Task(QRunnable):
    def __init__(self, signal, key, work):
        super().__init__()
        self.signal, self.key, self.work = signal, key, work

    def run(self):
        try:
            result = self.work()
        except Exception:
            result = None  # Never include transport errors, URLs or secrets in notifications.
        try:
            self.signal.emit(self.key, result)
        except RuntimeError:
            pass


def check_id(item):
    name = item["name"]
    if name.startswith("LDAP ·"):
        return "dc"
    return {"DNS":"dns","Разрешение имени DC":"dns","Владельцы FSMO":"fsmo","Репликация":"replica",
            "LDAP":"ldap","Чтение базы AD":"ldap","Версии GPO в AD и SYSVOL":"policy", "SYSVOL":"policy",
            "Синхронизация времени":"system","Нагрузка CPU":"system"}.get(name,"service")


class Monitor(QObject):
    finished = Signal(int, object)
    changed = Signal()
    feedback = Signal(str, bool)

    def __init__(self, dashboard):
        super().__init__(dashboard)
        self.dashboard = dashboard
        self.store = dashboard.store
        self.scope = hashlib.sha256((dashboard.realm + "\0" + dashboard.identity["username"]).casefold().encode()).hexdigest()
        self.pool = QThreadPool(self)
        self.pending = {}
        self.sequence = self.unread = 0
        self.finished.connect(self.complete)
        self.channels = {}
        self.errors = deque(maxlen=1000)
        self.last = {}
        self.last_run = self.digest = ""
        self.busy = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.results = []
        self.apply()

    def apply(self):
        self.pool.setMaxThreadCount(current["workers"])
        self.alerts = self.store.reports(self.scope, "alert", current["history_days"])
        if current["diag_store"]:
            self.results = self.store.reports(self.scope, "check", current["diag_days"])
        self.changed.emit()

    def start(self):
        self.timer.start(15000)
        if current["updates"]:
            self.check_update(False)
        if current["diag_start"]:
            self.run()
        self.tick()

    def stop(self):
        self.timer.stop()
        self.pending.clear()
        self.pool.clear()
        self.channels.clear()

    def task(self, work, callback):
        if len(self.pending) >= 16:
            self.feedback.emit(tr("Много фоновых задач. Повторите через минуту."), False)
            return
        self.sequence += 1
        self.pending[self.sequence] = callback
        self.pool.start(Task(self.finished, self.sequence, work))

    @Slot(int, object)
    def complete(self, key, result):
        callback = self.pending.pop(key, None)
        if callback:
            callback(result)

    def check_update(self, manual=True):
        def answer(version):
            if version and tuple(map(int,version.split("."))) > (0,5,1):
                self.alert("update", force=True)
                self.feedback.emit(tr("Доступна версия ") + version + tr(" в GitHub Releases"), True)
            elif manual:
                self.feedback.emit(tr("Установлена актуальная версия") if version else
                                   tr("Не удалось получить сведения о выпуске GitHub"), bool(version))
        self.task(latest, answer)

    def tick(self):
        now = local(datetime.now(timezone.utc))
        stamp = now.strftime("%Y%m%d%H%M")
        expr = expression(current)
        if expr and self.last_run != stamp and matches(expr, now) and not self.busy:
            self.last_run = stamp
            self.run()
        if current["notifications"] and current["summary"] and now.hour == current["summary_hour"]:
            day = stamp[:8]
            if self.store.read("summary."+self.scope) != day:
                self.store.write("summary."+self.scope,day)
                self.alert("summary")

    def record(self, operation):
        event = {"fsmo":"fsmo","create":"account","delete":"account",
                 "add_member":"member","remove_member":"member"}.get(operation)
        if event:
            self.alert(event)

    def failed(self):
        stamp = time.monotonic()
        self.errors.append(stamp)
        if sum(t >= stamp-3600 for t in self.errors) >= current["errors"]:
            self.alert("errors")

    def alert(self, event, force=False, targets=None):
        rule = next((r for r in current["rules"] if r["event"] == event), None)
        if not force:
            if not current["notifications"] or not rule or not rule["enabled"]:
                return
            now = time.monotonic()
            if now - self.last.get(event,float("-inf")) < current["repeat"] * 60:
                return
            self.last[event] = now
        level = "info" if force else rule["level"]
        channels = list(targets or (["local"] if force else rule["channels"]))
        text = f"SADM · {LEVELS[level]} · {EVENTS[event]}"
        if event == "summary":
            text += tr(' · За сутки {0} уведомлений').format(sum((time.time() - x['time'] < 86400 for x in self.alerts)))
        configs = dict(self.channels)
        def deliver():
            failed = []
            for key in channels:
                if key != "local":
                    try:
                        send(key, configs[key], text)
                    except Exception:
                        failed.append(key)
            return failed

        def log(failed):
            row = dict(time=time.time(), event=event, level=level, channels=channels,
                       failed=channels if failed is None else failed)
            self.alerts = self.store.reports(self.scope, "alert", current["history_days"], row)
            self.unread += 1
            self.changed.emit()
            if row["failed"]:
                self.feedback.emit(tr("Не доставлено · ") + ", ".join(CHANNELS[c] for c in row["failed"]), False)
            elif event == "test" or "local" in channels:
                self.feedback.emit(text, True)
        if channels == ["local"]:
            log([])
        else:
            self.task(deliver, log)

    def observe(self, path, data):
        if isinstance(data, ClientError):
            self.failed()
            return
        if path == "infra/backups":
            total = data.get("total",0)
            if total and 100*(total-data["free"]) >= current["storage"]*total:
                self.alert("storage")
            failures = 0
            for event in data.get("events",[]):
                if event["action"] == "create":
                    if event["outcome"] == "ok":
                        break
                    failures += 1
            if failures >= current["failures"]:
                self.alert("backup")
        for item in data.get("services",[]):
            if item["status"] == "error":
                self.alert("dns" if item["name"] == "DNS" else "dc")
        if path == "infra/controllers" and any(n.get("ms") is None for n in data.get("items",[])):
            self.alert("dc")
        repl = data.get("replication",{})
        if repl.get("status") in ("warn", "error"):
            self.alert("replica")
        for edge in repl.get("links",[]):
            if edge.get("success") and time.time()-datetime.fromisoformat(edge["success"]).timestamp() >= current["delay"]*60:
                self.alert("delay")
                break

    def run(self, basic=False, retry=False):
        if self.busy:
            return
        basic = basic or not current["diag_extended"]
        checks = [k for k in current["checks"] if not basic or k in ("dc", "ldap", "dns", "service")]
        if not checks:
            self.feedback.emit(tr("Для базовой проверки выберите DC, LDAP, DNS или службы Samba."), False)
            return
        self.busy = True
        self.feedback.emit(tr("Выполняется диагностика…"), True)
        def done(reply):
            self.busy = False
            if isinstance(reply, ClientError):
                self.feedback.emit(str(reply),False)
                if current["diag_notify"]:
                    self.alert("dc")
                if current["diag_retry"] and not retry:
                    QTimer.singleShot(10000, self, lambda: self.run(basic,True))
                return
            self.report(reply, basic, True, checks)
        self.dashboard.infra.request.emit("GET","infra/diagnostics?checks="+",".join(checks), None, done)

    def report(self, data, basic=False, custom=False, checks=None):
        rows = [r for r in data["items"] if not custom or check_id(r) in (checks or current["checks"])]
        if not rows:
            self.feedback.emit(tr("Нет результатов для выбранных проверок"), False)
            return
        if custom:
            if current["log"]:
                self.store.record("diagnostics")
            if current["diag_log"]:
                for r in rows:
                    self.dashboard.infra.log("diagnostics",tr(r["name"])+" · "+tr(r["note"]),r["status"])
        # Persist only check category, status and timing, never names, AD rows or notes.
        entry = dict(when=data["checked"], basic=basic, duration=data.get("duration",0),
                     checks=[[check_id(r),r["status"],r.get("ms")] for r in rows])
        self.results.insert(0, entry)
        self.results = self.results[:300]
        if current["diag_store"]:
            self.results = self.store.reports(self.scope,"check",current["diag_days"],entry)
        self.changed.emit()
        bad = sum(r["status"] in ("error","warn") for r in rows)
        if custom:
            self.feedback.emit(tr('Выполнено проверок {0} · замечаний {1}').format(len(rows), bad),not bad)
        if current["diag_notify"] and bad:
            self.alert("diagnosis")

