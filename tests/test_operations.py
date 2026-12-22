import json
from datetime import timedelta
from types import SimpleNamespace

from sqlalchemy import select

from wasel import shipments
from wasel.agents import llm, operations, writer
from wasel.models import AgentAction, EmailLog, now


def fake(decision=None, written=None, fail=False):
    def chat(messages, tools=None, temperature=0.2, json_mode=False, model=None):
        if fail:
            raise llm.LLMUnavailable("down")
        if "operations agent" in messages[0]["content"]:
            return SimpleNamespace(content=json.dumps(decision or {"action": "notify_delay", "reason": "متأخرة"}))
        return SimpleNamespace(content=json.dumps(written or {"subject": "تحديث", "text": "شحنتك تأخرت ونتابعها لك الحين."}))
    return chat


def late_shipment(db, days_late=1, quiet_hours=5, status="in_transit"):
    c = shipments.get_or_create_customer(db, "خالد الحربي", f"k{days_late}{quiet_hours}{status}@example.com")
    start = now() - timedelta(days=4 + days_late)
    s = shipments.create(db, c, "الرياض", "تبوك", days=4, at=start)
    path = {"in_transit": ["picked_up", "in_transit"], "failed_attempt": ["picked_up", "in_transit", "out_for_delivery", "failed_attempt"]}[status]
    for k, st in enumerate(path):
        at = now() - timedelta(hours=quiet_hours) if k == len(path) - 1 else start + timedelta(hours=k + 1)
        shipments.update_status(db, s, st, at=at, notify=False)
    return s


def test_candidates_are_found_by_rules(db):
    on_time = shipments.create(db, shipments.get_or_create_customer(db, "x", "x@example.com"), "أ", "ب", days=3)
    late = late_shipment(db, days_late=1)
    failed = late_shipment(db, days_late=-2, status="failed_attempt")
    stuck = late_shipment(db, days_late=-3, quiet_hours=60)
    found = {s.id: why for s, why in operations.candidates(db)}
    assert found == {late.id: "late", failed.id: "failed_attempt", stuck.id: "stuck"} and on_time.id not in found


def test_scan_makes_a_pending_proposal_and_sends_nothing(db, monkeypatch):
    monkeypatch.setattr(llm, "chat", fake())
    s = late_shipment(db)
    made = operations.scan(db)
    assert len(made) == 1 and made[0].status == "pending" and made[0].shipment_id == s.id
    assert db.scalar(select(EmailLog)) is None
    assert operations.scan(db) == [], "no second proposal while one is open"


def test_bad_model_output_is_made_safe(db, monkeypatch):
    monkeypatch.setattr(llm, "chat", fake({"action": "refund_everyone", "new_delivery_in_days": 99}))
    late_shipment(db)
    a = operations.scan(db)[0]
    assert a.action == "investigate"


def test_reschedule_days_are_kept_between_1_and_7(db, monkeypatch):
    monkeypatch.setattr(llm, "chat", fake({"action": "reschedule", "new_delivery_in_days": 30, "reason": "r"}))
    late_shipment(db)
    a = operations.scan(db)[0]
    assert json.loads(a.customer_message)["days"] == 7


def test_writer_text_with_invented_numbers_is_replaced(db, monkeypatch):
    monkeypatch.setattr(llm, "chat", fake(written={"subject": "تحديث", "text": "بنعوضك 50 ريال وتوصلك خلال 3 ساعات."}))
    s = late_shipment(db)
    msg = json.loads(operations.scan(db)[0].customer_message)
    assert "50" not in msg["text"] and s.tracking_number in msg["subject"], "fell back to the template"


def test_approve_sends_the_edited_email_and_moves_the_date(db, monkeypatch):
    monkeypatch.setattr(llm, "chat", fake({"action": "reschedule", "new_delivery_in_days": 2, "reason": "r"}))
    s = late_shipment(db)
    a = operations.scan(db)[0]
    old = s.expected_delivery
    operations.approve(db, a, "موعد جديد", "نص عدّله الموظف")
    mail = db.scalar(select(EmailLog))
    assert a.status == "approved" and mail.kind == "delay" and "نص عدّله الموظف" in mail.html
    assert s.expected_delivery > old and not shipments.is_late(s)


def test_reject_sends_nothing(db, monkeypatch):
    monkeypatch.setattr(llm, "chat", fake())
    late_shipment(db)
    a = operations.scan(db)[0]
    operations.reject(db, a)
    assert a.status == "rejected" and db.scalar(select(EmailLog)) is None


def test_model_down_stops_the_scan_quietly(db, monkeypatch):
    monkeypatch.setattr(llm, "chat", fake(fail=True))
    late_shipment(db)
    assert operations.scan(db) == []


def test_invented_numbers():
    facts = {"date": "الأربعاء 23 ديسمبر", "n": "WS12345678"}
    assert writer.invented_numbers("موعدها ٢٣ ديسمبر، رقمها WS12345678", facts) == set()
    assert writer.invented_numbers("خصم 20%", facts) == {"20"}


def test_agent_pages(staff, db, monkeypatch):
    monkeypatch.setattr(llm, "chat", fake())
    late_shipment(db)
    operations.scan(db)
    db.commit()
    page = staff.get("/admin/agents").text
    assert "وافق وأرسل" in page and "أرسل للعميل اعتذار" in page
    a = db.scalar(select(AgentAction))
    r = staff.post(f"/admin/agents/{a.id}/approve", data={"subject": "s", "text": "نص الرسالة هنا"}, follow_redirects=True)
    assert "تم:" in r.text
    assert "انتهى من قبل" in staff.post(f"/admin/agents/{a.id}/approve", data={}, follow_redirects=True).text
    assert staff.get("/admin/api/badges").json()["agents"] == 0


def test_broken_json_is_asked_again_then_falls_back_to_the_rule(db, monkeypatch):
    calls = []

    def broken(messages, tools=None, temperature=0.2, json_mode=False, model=None):
        calls.append(json_mode)
        return SimpleNamespace(content='{"action": "notify_delay", "reason": "\\u06"')
    monkeypatch.setattr(llm, "chat", broken)
    s = late_shipment(db, days_late=-2, status="failed_attempt")
    d = operations.decide(operations.facts(s, "failed_attempt"))
    assert calls == [True, False] and d["action"] == "contact_customer"
