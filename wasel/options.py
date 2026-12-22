"""Delivery options a customer can change alone: a new day and time, a new address in the same
city, or collecting the shipment from a pickup point. Every rule is here, in code, so the page
and the requests agent follow the same rules and a model can never apply a change they forbid.
"""
import time
from collections import defaultdict, deque
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import statuses
from .models import DeliveryChange, PickupPoint, Shipment, ShipmentEvent, now
from .ui import DAYS, KSA, MONTHS, local

CHANGEABLE = {"created", "picked_up", "in_transit", "at_hub", "failed_attempt"}
WINDOW_DAYS = 7
SLOTS = {"morning": ("الصباح", "9 ص إلى 12 م"), "afternoon": ("الظهر", "12 إلى 5 م"), "evening": ("المساء", "5 إلى 9 م")}
SATURDAY_SLOTS = {"afternoon": ("الظهر", "2 إلى 5 م"), "evening": ("المساء", "5 إلى 9 م")}
SLOT_END_HOUR = {"morning": 12, "afternoon": 17, "evening": 21}
KINDS = {"reschedule": "موعد جديد", "address": "عنوان جديد", "pickup_point": "الاستلام من نقطة"}
MAX_TRIES = 5


class OptionError(ValueError):
    pass


def why_not(s: Shipment) -> str:
    """Empty when the customer can change the delivery, otherwise the reason in Arabic."""
    if s.status in CHANGEABLE:
        return ""
    return {
        "out_for_delivery": "الشحنة مع المندوب الحين، فما نقدر نغيّر موعدها أو عنوانها. إذا ما قدرنا نسلّمك تقدر تختار موعد ثاني بعدها.",
        "at_pickup_point": "الشحنة جاهزة في نقطة الاستلام، تقدر تستلمها برمز التسليم.",
        "delivered": "الشحنة تم تسليمها.",
        "returned": "الشحنة رجعت للمرسل.",
    }.get(s.status, "ما نقدر نغيّر التوصيل في هذه المرحلة.")


def slots_for(day: date) -> dict:
    if day.weekday() == 4:  # Friday: no deliveries
        return {}
    return SATURDAY_SLOTS if day.weekday() == 5 else SLOTS


def open_days(s: Shipment, at: datetime | None = None) -> list[date]:
    """Days the customer can pick: from the expected day (or tomorrow if that passed), for a week, no Fridays."""
    today = local(at or now()).date()
    start = max(today + timedelta(days=1), local(s.expected_delivery).date())
    return [d for d in (start + timedelta(days=i) for i in range(WINDOW_DAYS + 1)) if slots_for(d)]


def day_label(d: date) -> str:
    return f"{DAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]}"


def points(db: Session, city: str) -> list[PickupPoint]:
    return list(db.scalars(select(PickupPoint).where(PickupPoint.city == city).order_by(PickupPoint.id)))


def current(s: Shipment) -> str:
    """How the shipment will be delivered now, in one Arabic line."""
    if s.pickup_point:
        return f"تستلمها من {s.pickup_point.name}"
    parts = []
    if s.delivery_day:
        d = date.fromisoformat(s.delivery_day)
        slot = slots_for(d).get(s.delivery_slot)
        parts.append(f"يوم {day_label(d)}" + (f"، {slot[0]} ({slot[1]})" if slot else ""))
    if s.address:
        parts.append(f"على {s.address}")
    return "، ".join(parts) or "على العنوان اللي أعطاه المرسل، في الموعد المتوقع"


# ---------- who is asking ----------
_tries: dict[str, deque] = defaultdict(deque)


def locked(s: Shipment) -> bool:
    q, t = _tries[s.tracking_number], time.monotonic()
    while q and t - q[0] > 3600:
        q.popleft()
    return len(q) >= MAX_TRIES


def verify(s: Shipment, last4: str) -> bool:
    """The customer proves the shipment is theirs with the last 4 digits of the receiver's phone."""
    digits = "".join(ch for ch in str(last4 or "") if ch.isdigit())
    if locked(s) or len(digits) != 4 or len(s.customer.phone or "") < 4:
        return False
    ok = s.customer.phone.strip()[-4:] == digits
    if not ok:
        _tries[s.tracking_number].append(time.monotonic())
    return ok


# ---------- checking and applying ----------

def check(db: Session, s: Shipment, kind: str, day: str = "", slot: str = "", address: str = "",
          point_id: int | None = None) -> dict:
    """Validate a change. Returns the clean values or raises OptionError with a message for the customer."""
    reason = why_not(s)
    if reason:
        raise OptionError(reason)
    if kind == "reschedule":
        try:
            d = date.fromisoformat(day)
        except (TypeError, ValueError):
            raise OptionError("اختر يومًا للتوصيل.")
        if d.weekday() == 4:
            raise OptionError("ما نوصل يوم الجمعة. اختر يوم ثاني.")
        if d not in open_days(s):
            days = open_days(s)
            raise OptionError(f"تقدر تختار يوم من {day_label(days[0])} إلى {day_label(days[-1])}.")
        if slot not in slots_for(d):
            raise OptionError("اختر وقت التوصيل: " + "، ".join(f"{a} ({b})" for a, b in slots_for(d).values()) + ".")
        return {"kind": kind, "day": d.isoformat(), "slot": slot}
    if kind == "address":
        address = " ".join((address or "").split())
        if len(address) < 10:
            raise OptionError("اكتب العنوان كامل: الحي والشارع ورقم المبنى.")
        return {"kind": kind, "address": address[:300]}
    if kind == "pickup_point":
        p = db.get(PickupPoint, point_id) if point_id else None
        if p is None or p.city != s.destination_city:
            raise OptionError(f"اختر نقطة استلام في {s.destination_city}.")
        return {"kind": kind, "point_id": p.id}
    raise OptionError("هذا التغيير يحتاج موظف خدمة العملاء.")


def describe(db: Session, s: Shipment, change: dict) -> str:
    if change["kind"] == "reschedule":
        d = date.fromisoformat(change["day"])
        name, hours = slots_for(d)[change["slot"]]
        return f"التوصيل يوم {day_label(d)}، {name} ({hours})"
    if change["kind"] == "address":
        return f"التوصيل على عنوان جديد: {change['address']}"
    p = db.get(PickupPoint, change["point_id"])
    return f"الاستلام من {p.name}، {p.area}"


listeners = []  # called with (db, shipment, change_row); emails.py adds the confirmation email


def apply(db: Session, s: Shipment, change: dict, source: str) -> DeliveryChange:
    change = check(db, s, **change)
    summary = describe(db, s, change)[:300]
    if change["kind"] == "reschedule":
        s.delivery_day, s.delivery_slot, s.pickup_point_id = change["day"], change["slot"], None
        d = date.fromisoformat(change["day"])
        s.expected_delivery = datetime(d.year, d.month, d.day, SLOT_END_HOUR[change["slot"]]) - KSA
    elif change["kind"] == "address":
        s.address, s.pickup_point_id = change["address"], None
    else:
        s.pickup_point_id, s.delivery_day, s.delivery_slot = change["point_id"], "", ""
    at = now()
    s.updated_at = at
    s.events.append(ShipmentEvent(status=s.status, location="", note=f"طلب العميل: {summary}"[:300], created_at=at))
    row = DeliveryChange(shipment=s, kind=change["kind"], summary=summary, source=source, created_at=at)
    db.add(row)
    db.flush()
    db.refresh(s)
    for listener in listeners:
        listener(db, s, row)
    return row
