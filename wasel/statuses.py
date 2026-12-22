"""Shipment statuses, their Arabic and English names, and the allowed moves between them."""
from datetime import datetime

STATUSES = {
    "created": ("تم إنشاء الشحنة", "Shipment created"),
    "picked_up": ("تم استلام الشحنة", "Picked up"),
    "in_transit": ("في الطريق", "In transit"),
    "at_hub": ("في مركز الفرز", "At sorting hub"),
    "out_for_delivery": ("خرجت للتوصيل", "Out for delivery"),
    "at_pickup_point": ("جاهزة في نقطة الاستلام", "Ready at pickup point"),
    "delivered": ("تم التسليم", "Delivered"),
    "failed_attempt": ("تعذّر التسليم", "Delivery attempt failed"),
    "returned": ("أُعيدت للمرسل", "Returned to sender"),
}

NEXT = {
    "created": ["picked_up"],
    "picked_up": ["in_transit"],
    "in_transit": ["at_hub", "out_for_delivery", "at_pickup_point"],
    "at_hub": ["in_transit", "out_for_delivery", "at_pickup_point"],
    "out_for_delivery": ["delivered", "failed_attempt"],
    "at_pickup_point": ["delivered", "returned"],
    "failed_attempt": ["out_for_delivery", "at_pickup_point", "returned"],
    "delivered": [],
    "returned": [],
}

FINAL = {"delivered", "returned"}

# The steps drawn on the tracking page, in order.
JOURNEY = ["created", "picked_up", "in_transit", "out_for_delivery", "delivered"]


def label(status: str, lang: str = "ar") -> str:
    ar, en = STATUSES.get(status, (status, status))
    return ar if lang == "ar" else en


def can_move(old: str, new: str) -> bool:
    return new in NEXT.get(old, [])


def is_late(status: str, expected: datetime, now: datetime) -> bool:
    return status not in FINAL and status != "at_pickup_point" and now > expected


def journey_step(status: str) -> int:
    """How far along the journey bar a status is (0..4)."""
    if status == "at_hub":
        return JOURNEY.index("in_transit")
    if status == "failed_attempt":
        return JOURNEY.index("out_for_delivery")
    if status in ("returned", "at_pickup_point"):
        return JOURNEY.index("out_for_delivery")
    return JOURNEY.index(status) if status in JOURNEY else 0
