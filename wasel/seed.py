"""Demo data: an admin account, customers, and shipments at every stage.

python -m wasel.seed          adds the data to an empty database
python -m wasel.seed --reset  deletes the database first

Customer emails use example.com, a domain that never receives mail.
"""
import random
import sys
from datetime import timedelta

from sqlalchemy import select

from . import shipments, statuses
from .auth import hash_password
from .config import settings
from .db import Base, SessionLocal, engine, init_db
from .models import Customer, Staff, now

CITIES = ["الرياض", "جدة", "الدمام", "مكة المكرمة", "المدينة المنورة", "الخبر", "تبوك", "أبها", "حائل", "بريدة"]
HUBS = {"الرياض": "مركز فرز الرياض", "جدة": "مركز فرز جدة", "الدمام": "مركز فرز الدمام"}
FIRST = ["محمد", "نورة", "عبدالله", "سارة", "فهد", "ريم", "خالد", "لمى", "سلطان", "هيا", "تركي", "جود",
         "فيصل", "شهد", "ناصر", "رغد", "بندر", "دانة", "ماجد", "العنود"]
LAST = ["العتيبي", "القحطاني", "الشهري", "الحربي", "الدوسري", "الغامدي", "الزهراني", "المطيري", "السبيعي", "العنزي"]
ITEMS = ["أجهزة إلكترونية", "ملابس", "كتب", "مستلزمات منزلية", "عطور", "قطع غيار", "أدوات رياضية", "مستندات"]
PATHS = {
    "created": ["created"],
    "picked_up": ["created", "picked_up"],
    "in_transit": ["created", "picked_up", "in_transit"],
    "at_hub": ["created", "picked_up", "in_transit", "at_hub"],
    "out_for_delivery": ["created", "picked_up", "in_transit", "at_hub", "out_for_delivery"],
    "delivered": ["created", "picked_up", "in_transit", "at_hub", "out_for_delivery", "delivered"],
    "failed_attempt": ["created", "picked_up", "in_transit", "out_for_delivery", "failed_attempt"],
    "returned": ["created", "picked_up", "in_transit", "out_for_delivery", "failed_attempt", "returned"],
}
NOTES = {"failed_attempt": "لم نتمكن من الوصول للمستلم، سنعيد المحاولة."}


def where(status, origin, dest):
    if status in ("created", "picked_up"):
        return origin
    if status == "in_transit":
        return f"بين {origin} و{dest}"
    if status == "at_hub":
        return HUBS.get(dest, f"مركز فرز {dest}")
    return dest


def seed(n_customers=40, n_shipments=70, rng=None):
    rng = rng or random.Random(7)
    init_db()
    with SessionLocal() as db:
        if db.scalar(select(Staff.id)):
            print("The database already has data. Use --reset to start again.")
            return
        db.add(Staff(name="مدير النظام", email=settings.admin_email.lower(),
                     password_hash=hash_password(settings.admin_password)))
        customers = []
        for i in range(n_customers):
            name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
            customers.append(Customer(
                name=name, email=f"customer{i + 1}@example.com", phone=f"05{rng.randint(10000000, 99999999)}",
                city=rng.choice(CITIES), marketing_opt_in=rng.random() < 0.6))
        db.add_all(customers)
        db.flush()

        weights = {"created": 6, "picked_up": 6, "in_transit": 10, "at_hub": 8, "out_for_delivery": 8,
                   "delivered": 24, "failed_attempt": 4, "returned": 2}
        final_states = rng.choices(list(weights), weights=list(weights.values()), k=n_shipments)
        for final in final_states:
            customer = rng.choice(customers)
            origin = rng.choice(CITIES)
            dest = customer.city if customer.city != origin else rng.choice([c for c in CITIES if c != origin])
            path = PATHS[final]
            days_ago = rng.uniform(len(path) * 0.6, 12) if final in statuses.FINAL else rng.uniform(0.2, 3.6)
            start = now() - timedelta(days=days_ago)
            s = shipments.create(db, customer, origin, dest, rng.choice(ITEMS),
                                 round(rng.uniform(0.3, 25), 1), days=rng.choice([2, 3, 3, 4, 5]), at=start)
            step = (now() - start) / max(len(path), 2)
            for k, status in enumerate(path[1:], start=1):
                at = start + step * k * rng.uniform(0.7, 1.0)
                shipments.update_status(db, s, status, where(status, origin, dest), NOTES.get(status, ""),
                                        at=at, notify=False)
        db.commit()
        print(f"Added 1 staff account, {n_customers} customers and {n_shipments} shipments.")


if __name__ == "__main__":
    if "--reset" in sys.argv:
        Base.metadata.drop_all(engine)
    seed()
