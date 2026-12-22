"""Creating shipments and moving them between statuses."""
import secrets
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import statuses
from .models import Customer, Shipment, ShipmentEvent, now

# Called after every status change, with (db, shipment, event). The email module adds itself here.
status_listeners = []


class StatusError(ValueError):
    pass


def normalize_tracking(number: str) -> str:
    return "".join(ch for ch in (number or "").upper() if ch.isalnum())


def new_tracking_number(db: Session) -> str:
    while True:
        number = "WS" + "".join(secrets.choice("0123456789") for _ in range(8))
        if not db.scalar(select(Shipment.id).where(Shipment.tracking_number == number)):
            return number


def find(db: Session, tracking_number: str) -> Shipment | None:
    return db.scalar(select(Shipment).where(Shipment.tracking_number == normalize_tracking(tracking_number)))


def get_or_create_customer(db: Session, name: str, email: str, phone: str = "", city: str = "",
                           marketing_opt_in: bool = False) -> Customer:
    email = email.strip().lower()
    customer = db.scalar(select(Customer).where(Customer.email == email))
    if customer is None:
        customer = Customer(name=name.strip()[:120], email=email[:200], phone=phone.strip()[:30], city=city.strip()[:80],
                            marketing_opt_in=marketing_opt_in)
        db.add(customer)
        db.flush()
    return customer


def create(db: Session, customer: Customer, origin: str, destination: str, description: str = "",
           weight_kg: float = 1.0, days: int = 3, at: datetime | None = None) -> Shipment:
    at = at or now()
    shipment = Shipment(
        tracking_number=new_tracking_number(db), customer=customer, origin_city=origin.strip()[:80],
        destination_city=destination.strip()[:80], description=description.strip()[:200], weight_kg=weight_kg,
        status="created", expected_delivery=at + timedelta(days=days), created_at=at, updated_at=at)
    shipment.events.append(ShipmentEvent(status="created", location=shipment.origin_city, created_at=at))
    db.add(shipment)
    db.flush()
    return shipment


def update_status(db: Session, shipment: Shipment, new_status: str, location: str = "", note: str = "",
                  at: datetime | None = None, notify: bool = True) -> ShipmentEvent:
    if new_status not in statuses.STATUSES:
        raise StatusError(f"Unknown status: {new_status}")
    if not statuses.can_move(shipment.status, new_status):
        raise StatusError(f"A shipment cannot move from {shipment.status} to {new_status}")
    at = at or now()
    event = ShipmentEvent(status=new_status, location=location.strip()[:80], note=note.strip()[:300], created_at=at)
    shipment.events.append(event)
    shipment.status = new_status
    shipment.updated_at = at
    if new_status == "delivered":
        shipment.delivered_at = at
    db.flush()
    if notify:
        for listener in status_listeners:
            listener(db, shipment, event)
    return event


def is_late(shipment: Shipment, at: datetime | None = None) -> bool:
    return statuses.is_late(shipment.status, shipment.expected_delivery, at or now())


def hand_over(db: Session, shipment: Shipment, pin: str = "", without_pin_note: str = "", location: str = "") -> ShipmentEvent:
    """Mark a shipment delivered. Proof: the customer's 4-digit code, or a staff note saying why there was none."""
    if not statuses.can_move(shipment.status, "delivered"):
        raise StatusError(f"A shipment cannot move from {shipment.status} to delivered")
    pin = "".join(ch for ch in pin if ch.isdigit())
    note = " ".join(without_pin_note.split())
    if pin:
        if pin != shipment.pin:
            raise StatusError("رمز التسليم غير صحيح.")
        shipment.proof = "سُلّمت برمز التسليم"
    elif len(note) >= 5:
        shipment.proof = f"بدون رمز: {note}"[:300]
    else:
        raise StatusError("اكتب رمز التسليم من العميل، أو سبب التسليم بدون رمز.")
    where = location or (shipment.pickup_point.name if shipment.pickup_point else shipment.destination_city)
    return update_status(db, shipment, "delivered", where)
