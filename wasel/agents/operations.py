"""The operations agent: finds shipments that need attention and proposes what to do.

1. Code finds the candidates (no model): late, stuck without an update, or a failed delivery.
2. The agent picks one action from a fixed list and says why.
3. The writer agent drafts the customer's email.
4. A staff member approves or rejects. Nothing reaches a customer before that.
"""
import json
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import shipments, statuses
from ..ui import fmt_date, fmt_dt
from ..models import AgentAction, Shipment, now
from . import llm, writer

ACTIONS = {
    "notify_delay": "أرسل للعميل اعتذار وتحديث بالتأخير",
    "reschedule": "حدّد موعدًا جديدًا وأبلغ العميل",
    "investigate": "افتح تحقيقًا، الشحنة متوقفة",
    "contact_customer": "تواصل مع العميل لترتيب التسليم",
    "no_action": "لا يحتاج إجراء",
}
STAGE = {
    "created": "not picked up yet: the shipment is still with the sender",
    "picked_up": "picked up but has not left the origin city",
    "in_transit": "moving between cities",
    "at_hub": "at a sorting hub near the destination",
    "out_for_delivery": "with the courier for delivery today",
    "failed_attempt": "the courier tried to deliver and could not",
    "at_pickup_point": "waiting at a pickup point for the customer to collect it",
}
COLLECT_DAYS = 4
STUCK_HOURS = 48
INVESTIGATE_DAYS = 5

PROMPT = """You are the operations agent of a Saudi shipping company. For one shipment, choose the next step.
Actions:
Read "stage": a shipment that was never picked up, or is late and quiet for days, is not "moving".
- notify_delay: it is late but still moving (it had an update in the last 2 days). Tell the customer.
- reschedule: it is late and you can give a realistic new date. Give new_delivery_in_days (1-7).
- investigate: no update for %d days or more. Company policy opens an investigation.
- contact_customer: a delivery attempt failed and the customer must choose a time or place, or the shipment has waited at a pickup point for days and the customer has not collected it.
- no_action: nothing is needed now.
Return JSON only: {"action": "...", "new_delivery_in_days": number or null, "reason": "one short Arabic sentence for staff"}""" % INVESTIGATE_DAYS


def candidates(db: Session, at=None) -> list[tuple[Shipment, str]]:
    at = at or now()
    out = []
    for s in db.scalars(select(Shipment).where(Shipment.status.not_in(statuses.FINAL))):
        if s.status == "failed_attempt":
            out.append((s, "failed_attempt"))
        elif s.status == "at_pickup_point":
            if at - s.updated_at > timedelta(days=COLLECT_DAYS):
                out.append((s, "not_collected"))
        elif shipments.is_late(s, at):
            out.append((s, "late"))
        elif at - s.updated_at > timedelta(hours=STUCK_HOURS):
            out.append((s, "stuck"))
    return out


def facts(s: Shipment, why: str, at=None) -> dict:
    at = at or now()
    hours_quiet = int((at - s.updated_at).total_seconds() // 3600)
    return {
        "tracking_number": s.tracking_number, "status": statuses.label(s.status, "en"), "flag": why,
        "stage": STAGE.get(s.status, ""),
        "from": s.origin_city, "to": s.destination_city,
        "expected_delivery": fmt_date(s.expected_delivery), "days_late": max(0, (at - s.expected_delivery).days),
        "hours_since_last_update": hours_quiet, "days_since_last_update": hours_quiet // 24,
        "history": [{"status": statuses.label(e.status, "en"), "place": e.location, "time": fmt_dt(e.created_at),
                     "note": e.note} for e in s.events[-4:]],
    }


def by_rule(f: dict) -> dict:
    """What staff would do without the agent. Used when the model's answer can't be read."""
    if f.get("flag") in ("failed_attempt", "not_collected"):
        return {"action": "contact_customer"}
    if f.get("flag") == "stuck" or f.get("hours_since_last_update", 0) >= STUCK_HOURS:
        return {"action": "investigate"}
    return {"action": "notify_delay"}


def decide(f: dict) -> dict:
    messages = [{"role": "system", "content": PROMPT}, {"role": "user", "content": json.dumps(f, ensure_ascii=False)}]
    data = None
    for json_mode in (True, False):  # the model sometimes returns broken JSON: ask once more
        text = llm.chat(messages, temperature=0, json_mode=json_mode).content or ""
        try:
            data = json.loads(text[text.find("{"):text.rfind("}") + 1])
            break
        except ValueError:
            continue
    if data is None:
        data = by_rule(f) | {"reason": "ما قدرنا نقرأ رد الوكيل، فاقترحنا الخطوة المعتادة لهذي الحالة."}
    action = data.get("action") if data.get("action") in ACTIONS else "investigate"
    days = data.get("new_delivery_in_days")
    days = min(7, max(1, int(days))) if action == "reschedule" and isinstance(days, (int, float)) else None
    return {"action": action, "days": days, "reason": str(data.get("reason") or ACTIONS[action])[:300]}


def customer_email(s: Shipment, decision: dict, at=None) -> tuple[str, str]:
    """Subject and text for the customer. Falls back to a template when the writer fails its guard."""
    at = at or now()
    new_date = fmt_date(at + timedelta(days=decision["days"]), True) if decision["days"] else None
    name = s.customer.name.split()[0]
    templates = {
        "notify_delay": (f"تحديث عن شحنتك {s.tracking_number}",
                         f"أهلًا {name}، نعتذر، شحنتك تأخرت عن موعدها المتوقع ({fmt_date(s.expected_delivery)}). "
                         "فريقنا يتابعها الحين، وبنرسل لك أول ما تتحرك."),
        "reschedule": (f"موعد جديد لشحنتك {s.tracking_number}",
                       f"أهلًا {name}، نعتذر عن تأخر شحنتك. الموعد الجديد المتوقع لوصولها هو {new_date}."),
        "investigate": (f"نتابع شحنتك {s.tracking_number}",
                        f"أهلًا {name}، لاحظنا إن شحنتك ما تحدثت من فترة، وفتحنا طلب متابعة عليها. بنبلغك بالنتيجة أول ما تظهر."),
        "contact_customer": (f"نحتاج موعد تسليم لشحنتك {s.tracking_number}",
                             f"أهلًا {name}، حاول المندوب يسلّمك الشحنة وما قدر. افتح صفحة التتبّع واختر موعد أو نقطة استلام تناسبك."),
    }
    if s.status == "at_pickup_point":
        templates["contact_customer"] = (
            f"شحنتك {s.tracking_number} تنتظرك",
            f"أهلًا {name}، شحنتك جاهزة في {s.pickup_point.name if s.pickup_point else 'نقطة الاستلام'} من أيام. "
            "استلمها برمز التسليم اللي وصلك قبل ما ترجع للمرسل.")
    if decision["action"] not in templates:
        return "", ""
    subject, text = templates[decision["action"]]
    written = writer.write(f"رسالة للعميل: {ACTIONS[decision['action']]}", {
        "customer_first_name": name, "tracking_number": s.tracking_number, "from": s.origin_city,
        "to": s.destination_city, "old_expected_delivery": fmt_date(s.expected_delivery),
        "new_expected_delivery": new_date, "situation": decision["reason"],
        "where_now": statuses.label(s.status)})
    if written:
        subject, text = written["subject"], written["text"]
    return subject, text


def scan(db: Session, limit: int = 15, at=None, on_made=None) -> list[AgentAction]:
    """Propose actions for shipments that have no open or recent proposal. Returns the new ones."""
    at = at or now()
    recent = {a.shipment_id for a in db.scalars(select(AgentAction).where(
        (AgentAction.status == "pending") | (AgentAction.created_at > at - timedelta(hours=24))))}
    made = []
    for s, why in candidates(db, at):
        if s.id in recent or len(made) >= limit:
            continue
        f = facts(s, why, at)
        try:
            decision = decide(f)
        except (llm.LLMUnavailable, json.JSONDecodeError):
            break  # try again on the next scan
        if decision["action"] == "no_action":
            continue
        subject, text = customer_email(s, decision, at)
        action = AgentAction(shipment_id=s.id, action=decision["action"], reason=decision["reason"],
                             customer_message=json.dumps({"subject": subject, "text": text, "days": decision["days"]},
                                                         ensure_ascii=False), created_at=at)
        db.add(action)
        made.append(action)
        if on_made:
            on_made(action)
    db.flush()
    return made


def approve(db: Session, action: AgentAction, subject: str, text: str):
    """Do what the proposal says, with the text the staff member approved."""
    from .. import emails
    s = action.shipment
    data = json.loads(action.customer_message or "{}")
    if action.action == "reschedule" and data.get("days"):
        s.expected_delivery = now() + timedelta(days=int(data["days"]))
    if subject.strip() and text.strip():
        body = emails.paragraphs(text) + (
            f'<p style="margin:0 0 20px">{emails.button("تتبّع شحنتك", emails.track_url(s))}</p>')
        emails.deliver(db, s.customer.email, subject.strip(), emails.layout(subject, body), "delay", shipment_id=s.id)
    action.status = "approved"
    db.flush()


def reject(db: Session, action: AgentAction):
    action.status = "rejected"
    db.flush()
