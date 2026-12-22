"""Support chats: the customer talks to the agent until the chat moves to a person.

status: ai -> waiting (a person was asked for) -> human (staff replied) -> closed
"""
from sqlalchemy.orm import Session

from . import shipments
from .agents import support
from .models import Conversation, Message, now

GREETING = "أهلًا! أنا مساعد {company}. اسألني عن شحنتك أو عن الأسعار والتوصيل، وإذا احتجت موظف أحوّلك له."


def start(db: Session, tracking_number: str = "", company: str = "") -> Conversation:
    conv = Conversation(tracking_number=shipments.normalize_tracking(tracking_number)[:20])
    conv.messages.append(Message(role="ai", text=GREETING.format(company=company)))
    db.add(conv)
    db.flush()
    return conv


def history(conv: Conversation) -> list[dict]:
    roles = {"customer": "user", "ai": "assistant", "staff": "assistant"}
    return [{"role": roles[m.role], "content": m.text} for m in conv.messages if m.role in roles][1:]


def hand_off(db: Session, conv: Conversation, reason: str):
    if conv.status == "ai":
        conv.status = "waiting"
        conv.handoff_reason = reason[:300]
        conv.messages.append(Message(role="system", text="تحوّلت المحادثة لموظف خدمة العملاء."))


def customer_says(db: Session, conv: Conversation, text: str, answer=support.answer) -> list[Message]:
    """Save the customer's message and, while the agent is in charge, its reply. Returns the new messages."""
    text = text.strip()[:2000]
    before = len(conv.messages)
    conv.messages.append(Message(role="customer", text=text))
    conv.updated_at = now()
    if conv.status == "closed":
        conv.status = "ai"
    if conv.status == "ai":
        reply = answer(db, history(conv), conv.tracking_number)
        conv.messages.append(Message(role="ai", text=reply.text))
        if reply.tracking_number and not conv.tracking_number:
            conv.tracking_number = reply.tracking_number
        if reply.handoff:
            hand_off(db, conv, reply.handoff)
    db.flush()
    return conv.messages[before:]


def staff_says(db: Session, conv: Conversation, text: str) -> Message:
    msg = Message(role="staff", text=text.strip()[:2000])
    conv.messages.append(msg)
    conv.status = "human"
    conv.updated_at = now()
    db.flush()
    return msg


def close(db: Session, conv: Conversation):
    conv.status = "closed"
    conv.messages.append(Message(role="system", text="أُغلقت المحادثة. إذا كتبت من جديد يرد عليك المساعد."))
    db.flush()
