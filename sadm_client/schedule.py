"""Pure calendar calculations shared by the client and the isolated backup service."""
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import re


def _field(text, low, high):
    values = set()
    for part in text.split(","):
        if not re.fullmatch(r"(?:\*|[0-9]{1,2}(?:-[0-9]{1,2})?)(?:/[0-9]{1,2})?", part):
            raise ValueError("Invalid cron field")
        span, _, step = part.partition("/")
        if span == "*":
            start, end = low, high
        elif "-" in span:
            start, end = map(int, span.split("-"))
        else:
            start, end = int(span), high if step else int(span)
        if not low <= start <= end <= high or (step and not int(step)):
            raise ValueError("Invalid cron range")
        values.update(range(start, end + 1, int(step or 1)))
    return sorted(values)


@lru_cache(maxsize=32)
def parse(expression):
    fields = expression.split()
    if len(expression) > 96 or len(fields) != 5:
        raise ValueError("Expected five fields")
    return tuple(_field(f, *bounds) for f, bounds in zip(
        fields, [(0, 59), (0, 23), (1, 31), (1, 12), (0, 7)]))


def calendar_match(expr, day):
    _, _, dates, months, weekdays = parse(expr)
    weekday = day.isoweekday()
    dom = day.day in dates
    dow = weekday in weekdays or (weekday == 7 and 0 in weekdays)
    fields = expr.split()
    either = not fields[2].startswith("*") and not fields[4].startswith("*")
    return day.month in months and ((dom or dow) if either else (dom and dow))


def matches(expr, wall):
    minutes, hours, *_ = parse(expr)
    return wall.minute in minutes and wall.hour in hours and calendar_match(expr, wall)


def next_local(expr, current):
    """Server wall time, skipping nonexistent DST times. Never pass input to a shell."""
    minutes, hours, *_ = parse(expr)
    today = current.astimezone().date()
    for offset in range(366 * 8):
        day = today + timedelta(days=offset)
        if not calendar_match(expr, day):
            continue
        for hour in hours:
            for minute in minutes:
                wall = datetime(day.year, day.month, day.day, hour, minute)
                candidate = datetime.fromtimestamp(wall.timestamp(), timezone.utc)
                if candidate > current and datetime.fromtimestamp(candidate.timestamp()) == wall:
                    return candidate
    raise ValueError("No matching date")
