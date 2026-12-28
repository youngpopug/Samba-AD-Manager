"""Runtime UI language. Only application messages and display catalogs are translated."""
from copy import deepcopy
import re
from .english import ENGLISH

language = "ru"
_catalogs = []

# The Samba worker returns a few preformatted diagnostic messages.
_diagnostics = (
    (r"Связей с ошибками — (\d+) из (\d+)", "Failed links · {} of {}"),
    (r"Входящих связей без ошибок — (\d+)", "Healthy inbound links · {}"),
    (r"Проверено (\d+) из (\d+) · расхождений (\d+)", "Checked {} of {} · mismatches {}"),
    (r"За минуту ([\d.]+) · логических ядер (\d+)", "One-minute load {} · logical CPUs {}"),
)


def tr(text):
    if language == "ru" or not text:
        return text
    key = text.strip()
    if key in ENGLISH:
        return text.replace(key, ENGLISH[key], 1)
    for pattern, fmt in _diagnostics:
        if found := re.fullmatch(pattern, text):
            return fmt.format(*found.groups())
    return text


def _render(obj):
    if isinstance(obj, dict):
        return {k:_render(v) for k,v in obj.items()}
    if isinstance(obj, (tuple,list)):
        return type(obj)(_render(v) for v in obj)
    return tr(obj) if isinstance(obj,str) else obj


def catalog(source):
    """Keep the original keys stable, including in modules importing the same display table."""
    entries = deepcopy(source) if isinstance(source,dict) else list(source)
    _catalogs.append((source,entries))
    _refresh(source,entries)
    return entries


def _refresh(source, entries):
    if isinstance(entries,dict):
        entries.update(_render(source))
    else:
        entries[:] = _render(source)


def set_language(code):
    global language
    if code not in ("ru","en"):
        raise ValueError("Unsupported language")
    language = code
    for source,entries in _catalogs:
        _refresh(source,entries)

