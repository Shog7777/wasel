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
from .models import Booking, Customer, PickupPoint, Staff, now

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
    "at_pickup_point": ["created", "picked_up", "in_transit", "at_hub", "at_pickup_point"],
}
NOTES = {"failed_attempt": "لم نتمكن من الوصول للمستلم، سنعيد المحاولة."}
# Pickup points: city -> [(name, kind, area, hours)]
POINTS = {
    "الرياض": [("خزانة واصل، النرجس", "locker", "حي النرجس، طريق أبو بكر الصديق", "24 ساعة"),
               ("خزانة واصل، الملقا", "locker", "حي الملقا، شارع الأمير محمد بن سعد", "24 ساعة"),
               ("نقطة استلام، السليمانية", "store", "حي السليمانية، شارع الضباب", "9 ص إلى 11 م")],
    "جدة": [("خزانة واصل، الروضة", "locker", "حي الروضة، شارع صاري", "24 ساعة"),
            ("نقطة استلام، الحمراء", "store", "حي الحمراء، طريق الكورنيش", "9 ص إلى 11 م")],
    "الدمام": [("خزانة واصل، الفيصلية", "locker", "حي الفيصلية، شارع الملك فهد", "24 ساعة")],
    "الخبر": [("خزانة واصل، العقربية", "locker", "حي العقربية، شارع الأمير بندر", "24 ساعة")],
    "مكة المكرمة": [("نقطة استلام، العزيزية", "store", "حي العزيزية، الطريق الدائري الثالث", "9 ص إلى 11 م")],
    "المدينة المنورة": [("خزانة واصل، العزيزية", "locker", "حي العزيزية، طريق الملك عبدالله", "24 ساعة")],
}
STREETS = ["شارع الأمير سلطان", "شارع التحلية", "طريق الملك عبدالعزيز", "شارع الستين", "شارع عثمان بن عفان", "شارع الأمير ماجد"]
AREAS = ["حي الياسمين", "حي الصفا", "حي الروضة", "حي النزهة", "حي المروج", "حي الشاطئ", "حي الربيع", "حي العليا"]
REVIEWS = [
    (5, "المندوب محترم ووصلها قبل الموعد، شكرًا"), (5, ""), (4, "ممتازة بس تأخرت يوم"), (5, "خدمة سريعة"),
    (2, "تأخرت ثلاث أيام عن الموعد وما أحد بلغني"), (1, "الكرتون وصل مفتوح وناقص قطعة"),
    (3, "المندوب ما اتصل قبل لا يجي وانتظرته"), (2, "المندوب كلمني بأسلوب مو حلو"), (4, ""), (5, "كل شي تمام"),
]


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
        for city, rows in POINTS.items():
            db.add_all(PickupPoint(city=city, name=n, kind=k, area=a, hours=h) for n, k, a, h in rows)
        db.flush()
        points = {}
        for p in db.scalars(select(PickupPoint)):
            points.setdefault(p.city, []).append(p)
        customers = []
        for i in range(n_customers):
            name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
            customers.append(Customer(
                name=name, email=f"customer{i + 1}@example.com", phone=f"05{rng.randint(10000000, 99999999)}",
                city=rng.choice(CITIES), marketing_opt_in=rng.random() < 0.6))
        db.add_all(customers)
        db.flush()

        weights = {"created": 6, "picked_up": 6, "in_transit": 10, "at_hub": 8, "out_for_delivery": 8,
                   "delivered": 24, "failed_attempt": 4, "returned": 2, "at_pickup_point": 3}
        final_states = rng.choices(list(weights), weights=list(weights.values()), k=n_shipments)
        reviews = list(REVIEWS)
        for final in final_states:
            customer = rng.choice(customers)
            origin = rng.choice(CITIES)
            if final == "at_pickup_point" and customer.city not in points:
                customer = rng.choice([c for c in customers if c.city in points])
            dest = customer.city if customer.city != origin else rng.choice([c for c in CITIES if c != origin])
            if final == "at_pickup_point" and dest not in points:
                final = "at_hub"
            path = PATHS[final]
            days_ago = rng.uniform(len(path) * 0.6, 12) if final in statuses.FINAL else rng.uniform(0.2, 3.6)
            start = now() - timedelta(days=days_ago)
            s = shipments.create(db, customer, origin, dest, rng.choice(ITEMS),
                                 round(rng.uniform(0.3, 25), 1), days=rng.choice([2, 3, 3, 4, 5]), at=start)
            s.address = f"{rng.choice(AREAS)}، {rng.choice(STREETS)}، مبنى {rng.randint(1, 90)}"
            s.cod_amount = rng.choice([0, 0, 0, 0, 0, 85, 120, 249])
            if final == "at_pickup_point":
                s.pickup_point_id = rng.choice(points[dest]).id
                db.flush()
                db.refresh(s)
            step = (now() - start) / max(len(path), 2)
            for k, status in enumerate(path[1:], start=1):
                at = start + step * k * rng.uniform(0.7, 1.0)
                place = s.pickup_point.name if status == "at_pickup_point" else where(status, origin, dest)
                shipments.update_status(db, s, status, place, NOTES.get(status, ""), at=at, notify=False)
            if final == "delivered":
                s.proof = "سُلّمت برمز التسليم"
                if reviews and rng.random() < 0.6:
                    s.rating, s.rating_comment = reviews.pop(0)
                    s.rated_at = s.delivered_at
        sender = customers[0]
        db.add(Booking(sender_name="متجر ورد الخزامى", sender_email="orders@example.com", sender_phone="0551234567",
                       pickup_address="حي الملقا، شارع الأمير محمد بن سعد، مبنى 14", origin_city="الرياض",
                       receiver_name=sender.name, receiver_email=sender.email, receiver_phone=sender.phone,
                       receiver_address="حي الروضة، شارع صاري، مبنى 8", destination_city="جدة",
                       description="باقة هدايا", weight_kg=3, cod_amount=0, price=25))
        db.commit()
        print(f"Added 1 staff account, {n_customers} customers and {n_shipments} shipments.")


if __name__ == "__main__":
    if "--reset" in sys.argv:
        Base.metadata.drop_all(engine)
    seed()
