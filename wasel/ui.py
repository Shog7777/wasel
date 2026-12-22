"""Template helpers: Saudi time, Arabic dates, status names."""
from datetime import datetime, timedelta

from fastapi.templating import Jinja2Templates

from . import statuses
from .config import settings
from .models import now

KSA = timedelta(hours=3)
MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]
DAYS = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]


def local(dt: datetime) -> datetime:
    return dt + KSA


def fmt_time(dt: datetime) -> str:
    t = local(dt)
    hour = t.hour % 12 or 12
    return f"{hour}:{t.minute:02d} {'ص' if t.hour < 12 else 'م'}"


def fmt_date(dt: datetime, weekday: bool = False) -> str:
    t = local(dt)
    text = f"{t.day} {MONTHS[t.month - 1]}"
    return f"{DAYS[t.weekday()]} {text}" if weekday else text


def fmt_dt(dt: datetime) -> str:
    return f"{fmt_date(dt)}، {fmt_time(dt)}"


def ago(dt: datetime) -> str:
    minutes = int((now() - dt).total_seconds() // 60)
    if minutes < 1:
        return "الآن"
    if minutes < 60:
        return f"قبل {minutes} دقيقة"
    hours = minutes // 60
    if hours < 24:
        return f"قبل {hours} ساعة"
    return f"قبل {hours // 24} يوم"


def bars(code: str) -> list[tuple[float, float]]:
    """Barcode-looking stripes for the waybill, made from the tracking number. Decoration, not a scannable code."""
    out, x = [], 0.0
    for ch in code:
        v = ord(ch)
        for k in range(4):
            w = 1 + (v >> k) % 3
            out.append((x, w))
            x += w + 1 + (v >> (k + 2)) % 2
    return [(round(a / x * 100, 2), round(w / x * 100, 2)) for a, w in out]


templates = Jinja2Templates(directory=str(__import__("pathlib").Path(__file__).parent / "templates"))
templates.env.globals.update(
    company=settings.company_name, label=statuses.label, STATUSES=statuses.STATUSES, JOURNEY=statuses.JOURNEY,
    journey_step=statuses.journey_step, fmt_dt=fmt_dt, fmt_date=fmt_date, fmt_time=fmt_time, ago=ago,
    bars=bars, FINAL=statuses.FINAL, demo_mode=settings.demo_mode)
