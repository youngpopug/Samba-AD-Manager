"""Client-only, versioned settings. No domain objects, paths or credentials in profiles."""
from .i18n import tr, catalog
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json

from .schedule import next_local

THEMES = catalog({"dark":"Тёмная", "light":"Светлая", "system":"Системная"})
ACCENTS = catalog({"red":"Красный", "blue":"Синий", "violet":"Фиолетовый", "green":"Зелёный"})
CHANNELS = catalog({"local":"В приложении", "mail":"Электронная почта", "telegram":"Telegram",
            "teams":"Microsoft Teams", "hook":"Вебхук HTTPS"})
LEVELS = catalog({"error":"Критический", "high":"Высокий", "warn":"Предупреждение", "info":"Информация"})
EVENTS = catalog({"replica":"Сбой репликации", "fsmo":"Изменение ролей FSMO", "dc":"Недоступность контроллера",
          "dns":"Ошибки DNS", "backup":"Ошибка резервного копирования", "storage":"Заполнение хранилища",
          "account":"Создание или удаление объекта", "member":"Изменение членства в группах",
          "delay":"Задержка репликации", "errors":"Ошибки операций за час",
          "diagnosis":"Проблемы диагностики", "summary":"Сводка", "test":"Тестовое уведомление",
          "update":"Доступно обновление"})
CHECKS = catalog({"dc":"Контроллеры домена", "dns":"DNS и разрешение имён", "service":"Службы Samba",
          "ldap":"LDAP и чтение базы AD", "replica":"Репликация", "policy":"Политики и SYSVOL",
          "fsmo":"Владельцы ролей FSMO", "system":"Время и нагрузка CPU"})
ZONES = {"local":"Системный", **{i:f"UTC{i:+03}:00" for i in range(-12,15)}}
ZONES[3] = "UTC+03:00 Москва"
DATES = catalog({"%d.%m.%Y":"ДД.ММ.ГГГГ", "%Y-%m-%d":"ГГГГ-ММ-ДД", "%m/%d/%Y":"ММ/ДД/ГГГГ"})
SCHEDULES = catalog({"off":"Отключено", "daily":"Ежедневно", "weekly":"Еженедельно",
             "monthly":"Ежемесячно", "cron":"По расписанию cron"})
OPTIONS = dict(language={"ru":"Русский","en":"English"},theme=THEMES, accent=ACCENTS, density={"normal":"Комфортная", "compact":"Компактная"},
               scale=[90,100,110,120], zone=ZONES, date=DATES, clock=[24,12], numbers=["1 234,56","1,234.56"],
               page_size=[10,25,50,100], refresh_interval=[30,60,120,300],
               diag_plan=SCHEDULES, manual_type=["Полная","Инкрементальная"])
BOUNDS = dict(timeout=(5,180), connect_timeout=(3,60), repeat=(0,1440), history_days=(1,365),
              storage=(1,100), delay=(1,1440), errors=(1,1000), failures=(1,100),
              diag_days=(1,365), diag_hour=(0,23), diag_minute=(0,59), diag_day=(1,31),
              diag_weekday=(0,6), summary_hour=(0,23), workers=(1,4))
DEFAULTS = dict(language="ru",theme="dark", accent="red", density="normal", scale=100, zone="local", date="%d.%m.%Y",
                clock=24, numbers="1 234,56", page_size=10, timeout=60, workers=2, connect_timeout=15,
                retry=True, nearest=False, auto_refresh=True, refresh_interval=60, cache=False,
                updates=False, extra_confirm=False, log=True, lock_idle=False, hints=True,
                remember=False, restore_tabs=False, expand=True, counts=True, columns=True,
                filters=True, extended=True, panels=True, effects=True, recent=True,
                favorites=[], manual_type="Полная", notifications=True, repeat=15, history_days=30,
                storage=90, delay=15, errors=10, failures=1, summary=False, summary_hour=9,
                diag_start=False, diag_extended=True, diag_store=True, diag_days=30,
                diag_notify=True, diag_log=True, diag_retry=False, diag_plan="off", diag_hour=3,
                diag_minute=0, diag_weekday=6, diag_day=1, diag_cron="0 3 * * *",
                checks=list(CHECKS), rules=[
                    dict(event=e, level=lev, channels=["local"], enabled=True)
                    for e,lev in zip(EVENTS, ("error","high","error","high","high","warn","info",
                                               "high","warn","warn","high","info")) if e != "account"])
current = deepcopy(DEFAULTS)


def expression(cfg):
    prefix = f"{cfg['diag_minute']} {cfg['diag_hour']}"
    return {"off":"", "daily":prefix+" * * *", "weekly":prefix+f" * * {(cfg['diag_weekday']+1)%7}",
            "monthly":prefix+f" {cfg['diag_day']} * *", "cron":cfg["diag_cron"]}[cfg["diag_plan"]]


def validate(data):
    if not isinstance(data, dict) or data.keys() - DEFAULTS.keys():
        raise ValueError("Unknown settings")
    cfg = deepcopy(DEFAULTS)
    cfg.update(deepcopy(data))
    for k, v in cfg.items():
        valid = type(v) is type(DEFAULTS[k])
        if k in OPTIONS:
            valid = any(type(v) is type(x) and v == x for x in OPTIONS[k])
        if not valid or (k in BOUNDS and not BOUNDS[k][0] <= v <= BOUNDS[k][1]):
            raise ValueError(k)
    if not cfg["checks"] or any(type(x) is not str or x not in CHECKS for x in cfg["checks"]):
        raise ValueError("Select checks")
    if len(set(cfg["checks"])) != len(cfg["checks"]):
        raise ValueError("Duplicate checks")
    fav = cfg["favorites"]
    if len(fav)>14 or any(type(n) is not int or not 0 <= n < 14 for n in fav):
        raise ValueError("Favorites")
    seen = set()
    for r in cfg["rules"]:
        if (not isinstance(r, dict) or set(r) != {"event","level","channels","enabled"}
                or type(r["event"]) is not str or r["event"] not in EVENTS or r["event"] in ("update","test") or r["event"] in seen
                or type(r["level"]) is not str or r["level"] not in LEVELS
                or type(r["enabled"]) is not bool or not isinstance(r["channels"],list)
                or not r["channels"] or any(type(c) is not str or c not in CHANNELS for c in r["channels"])
                or len(set(r["channels"])) != len(r["channels"])):
            raise ValueError("Invalid rule")
        seen.add(r["event"])
    next_local(cfg["diag_cron"], datetime.now(timezone.utc))
    return cfg


def export_profile(data):
    return json.dumps({"format":"SADM/1", "preferences":validate(data)}, ensure_ascii=False, indent=2)


def read_profile(raw):
    if len(raw) > 65536:
        raise ValueError("Too large")
    doc = json.loads(raw)
    if not isinstance(doc,dict) or set(doc) != {"format","preferences"} or doc["format"] != "SADM/1":
        raise ValueError("Unsupported profile")
    return validate(doc["preferences"])


def local(dt):
    zone = current["zone"]
    return dt.astimezone(None if zone == "local" else timezone(timedelta(hours=zone)))


def formatted(dt, seconds=False):
    pattern = "%H:%M" if current["clock"] == 24 else "%I:%M"
    return local(dt).strftime(current["date"] + " " + pattern + (":%S" if seconds else "")
                               + (" %p" if current["clock"] == 12 else ""))


def number(value):
    s = f"{value:,}"
    return s if current["numbers"] == "1,234.56" else s.replace(",", " ").replace(".", ",")
