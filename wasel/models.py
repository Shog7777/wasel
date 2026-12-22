"""Tables. Times are stored in UTC."""
import secrets
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def token():
    return secrets.token_urlsafe(24)


def pin():
    return "".join(secrets.choice("0123456789") for _ in range(4))


class Customer(Base):
    __tablename__ = "customers"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    phone: Mapped[str] = mapped_column(String(30), default="")
    city: Mapped[str] = mapped_column(String(80), default="")
    marketing_opt_in: Mapped[bool] = mapped_column(Boolean, default=False)
    unsubscribe_token: Mapped[str] = mapped_column(String(64), default=token, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    shipments: Mapped[list["Shipment"]] = relationship(back_populates="customer")


class Shipment(Base):
    __tablename__ = "shipments"
    id: Mapped[int] = mapped_column(primary_key=True)
    tracking_number: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"))
    origin_city: Mapped[str] = mapped_column(String(80))
    destination_city: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(String(200), default="")
    weight_kg: Mapped[float] = mapped_column(Float, default=1.0)
    status: Mapped[str] = mapped_column(String(30), default="created", index=True)
    expected_delivery: Mapped[datetime] = mapped_column(DateTime)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    # Delivery details the customer can change (see options.py).
    address: Mapped[str] = mapped_column(String(300), default="")
    delivery_day: Mapped[str] = mapped_column(String(10), default="")    # YYYY-MM-DD the customer chose
    delivery_slot: Mapped[str] = mapped_column(String(20), default="")   # morning | afternoon | evening
    pickup_point_id: Mapped[int | None] = mapped_column(ForeignKey("pickup_points.id"), nullable=True)
    cod_amount: Mapped[float] = mapped_column(Float, default=0)           # cash on delivery, SAR
    # Proof of delivery: the customer gives the courier this code.
    pin: Mapped[str] = mapped_column(String(4), default=pin)
    proof: Mapped[str] = mapped_column(String(300), default="")
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rating_comment: Mapped[str] = mapped_column(Text, default="")
    rating_tag: Mapped[str] = mapped_column(String(30), default="")       # set by the feedback agent
    rating_summary: Mapped[str] = mapped_column(String(300), default="")
    rating_follow_up: Mapped[bool] = mapped_column(Boolean, default=False)
    rated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    customer: Mapped[Customer] = relationship(back_populates="shipments")
    pickup_point: Mapped["PickupPoint | None"] = relationship()
    events: Mapped[list["ShipmentEvent"]] = relationship(
        back_populates="shipment", order_by="ShipmentEvent.created_at", cascade="all, delete-orphan")


class ShipmentEvent(Base):
    __tablename__ = "shipment_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id"), index=True)
    status: Mapped[str] = mapped_column(String(30))
    location: Mapped[str] = mapped_column(String(80), default="")
    note: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    shipment: Mapped[Shipment] = relationship(back_populates="events")


class Staff(Base):
    __tablename__ = "staff"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(200), unique=True)
    password_hash: Mapped[str] = mapped_column(String(200))


class Conversation(Base):
    """A support chat. status: ai -> waiting -> human -> closed."""
    __tablename__ = "conversations"
    id: Mapped[int] = mapped_column(primary_key=True)
    token: Mapped[str] = mapped_column(String(64), default=token, unique=True, index=True)
    status: Mapped[str] = mapped_column(String(20), default="ai", index=True)
    customer_name: Mapped[str] = mapped_column(String(120), default="")
    customer_email: Mapped[str] = mapped_column(String(200), default="")
    tracking_number: Mapped[str] = mapped_column(String(20), default="")
    handoff_reason: Mapped[str] = mapped_column(String(300), default="")
    draft: Mapped[str] = mapped_column(Text, default="")        # a change the requests agent is collecting, JSON
    verified: Mapped[str] = mapped_column(String(20), default="")  # tracking number the customer proved is theirs
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    messages: Mapped[list["Message"]] = relationship(
        back_populates="conversation", order_by="Message.id", cascade="all, delete-orphan")


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), index=True)
    role: Mapped[str] = mapped_column(String(20))  # customer | ai | staff | system
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    conversation: Mapped[Conversation] = relationship(back_populates="messages")


class Campaign(Base):
    __tablename__ = "campaigns"
    id: Mapped[int] = mapped_column(primary_key=True)
    subject: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    audience: Mapped[str] = mapped_column(String(80), default="all")  # all | city:<name>
    sent_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class EmailLog(Base):
    """Every email, sent or only saved. kind: status | delay | campaign."""
    __tablename__ = "emails"
    id: Mapped[int] = mapped_column(primary_key=True)
    to: Mapped[str] = mapped_column(String(200), index=True)
    subject: Mapped[str] = mapped_column(String(200))
    html: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(20))
    state: Mapped[str] = mapped_column(String(20), default="saved")  # saved | sent | failed
    error: Mapped[str] = mapped_column(String(300), default="")
    shipment_id: Mapped[int | None] = mapped_column(ForeignKey("shipments.id"), nullable=True)
    campaign_id: Mapped[int | None] = mapped_column(ForeignKey("campaigns.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class AgentAction(Base):
    """A step an agent proposes. Staff approve or reject it. status: pending | approved | rejected."""
    __tablename__ = "agent_actions"
    id: Mapped[int] = mapped_column(primary_key=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id"), index=True)
    action: Mapped[str] = mapped_column(String(30))
    reason: Mapped[str] = mapped_column(String(500))
    customer_message: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    shipment: Mapped[Shipment] = relationship()


class PickupPoint(Base):
    """A locker or partner store where a customer can collect a shipment."""
    __tablename__ = "pickup_points"
    id: Mapped[int] = mapped_column(primary_key=True)
    city: Mapped[str] = mapped_column(String(80), index=True)
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(20), default="locker")  # locker | store
    area: Mapped[str] = mapped_column(String(160), default="")
    hours: Mapped[str] = mapped_column(String(80), default="")


class DeliveryChange(Base):
    """A change to how a shipment is delivered, made by the customer on the page or through the agent."""
    __tablename__ = "delivery_changes"
    id: Mapped[int] = mapped_column(primary_key=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))   # reschedule | address | pickup_point
    summary: Mapped[str] = mapped_column(String(300))
    source: Mapped[str] = mapped_column(String(10))  # page | chat | staff
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    shipment: Mapped[Shipment] = relationship()


class Booking(Base):
    """A shipment request from the public "send a shipment" page. Staff accept it to create the shipment."""
    __tablename__ = "bookings"
    id: Mapped[int] = mapped_column(primary_key=True)
    sender_name: Mapped[str] = mapped_column(String(120))
    sender_email: Mapped[str] = mapped_column(String(200))
    sender_phone: Mapped[str] = mapped_column(String(30))
    pickup_address: Mapped[str] = mapped_column(String(300))
    origin_city: Mapped[str] = mapped_column(String(80))
    receiver_name: Mapped[str] = mapped_column(String(120))
    receiver_email: Mapped[str] = mapped_column(String(200))
    receiver_phone: Mapped[str] = mapped_column(String(30))
    receiver_address: Mapped[str] = mapped_column(String(300))
    destination_city: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(String(200), default="")
    weight_kg: Mapped[float] = mapped_column(Float)
    cod_amount: Mapped[float] = mapped_column(Float, default=0)
    price: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(20), default="new", index=True)  # new | accepted | rejected
    shipment_id: Mapped[int | None] = mapped_column(ForeignKey("shipments.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    shipment: Mapped[Shipment | None] = relationship()
