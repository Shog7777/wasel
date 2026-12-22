"""The support pipeline with a stand-in model, so these tests need no API key or internet."""
import json
from types import SimpleNamespace

import pytest

from wasel import chat, shipments
from wasel.agents import knowledge, llm, support


class FakeLLM:
    """Answers triage calls with a fixed JSON and reply calls with the facts it was given."""
    def __init__(self, triage=None, fail=False):
        self.triage = triage or {}
        self.fail = fail
        self.calls = []

    def __call__(self, messages, tools=None, temperature=0.2, json_mode=False, model=None):
        self.calls.append(messages)
        if self.fail:
            raise llm.LLMUnavailable("down")
        if json_mode:
            return SimpleNamespace(content=json.dumps(self.triage))
        return SimpleNamespace(content="REPLY:" + messages[0]["content"][-400:])


@pytest.fixture
def ship(db):
    c = shipments.get_or_create_customer(db, "نورة", "noura@example.com", "0522222222", "جدة")
    s = shipments.create(db, c, "الرياض", "جدة", "عطور", 1)
    db.commit()
    return s


def run(monkeypatch, db, text, triage, history=None, hint=""):
    fake = FakeLLM(triage)
    monkeypatch.setattr(llm, "chat", fake)
    reply = support.answer(db, (history or []) + [{"role": "user", "content": text}], hint)
    return reply, fake


def test_status_question_looks_up_the_typed_number(monkeypatch, db, ship):
    wrong = {"intent": "shipment_status", "tracking_number": "WS11111111"}  # the model copied the number wrong
    reply, fake = run(monkeypatch, db, f"وين شحنتي {ship.tracking_number.lower()}؟", wrong)
    assert reply.tracking_number == ship.tracking_number and not reply.handoff
    facts = fake.calls[-1][0]["content"]
    assert "جدة" in facts and "noura@example.com" not in facts and "0522222222" not in facts and "نورة" not in facts


def test_unknown_number_is_reported_not_invented(monkeypatch, db, ship):
    reply, fake = run(monkeypatch, db, "وين WS00000001", {"intent": "shipment_status"})
    assert '"found": false' in fake.calls[-1][0]["content"] and not reply.tracking_number


def test_follow_up_uses_the_number_from_earlier(monkeypatch, db, ship):
    history = [{"role": "user", "content": f"رقمي {ship.tracking_number}"}, {"role": "assistant", "content": "تمام"}]
    reply, _ = run(monkeypatch, db, "ومتى توصل؟", {"intent": "shipment_status"}, history)
    assert reply.tracking_number == ship.tracking_number


@pytest.mark.parametrize("intent", ["change_request", "complaint", "human_request"])
def test_these_intents_always_go_to_a_person(monkeypatch, db, intent):
    reply, fake = run(monkeypatch, db, "ابغا اغير العنوان", {"intent": intent, "handoff": False})
    assert reply.handoff
    assert "تم تحويل المحادثة لموظف خدمة العملاء فعلًا" in fake.calls[-1][0]["content"]


def test_without_handoff_the_reply_may_not_claim_one(monkeypatch, db):
    _, fake = run(monkeypatch, db, "كم السعر", {"intent": "policy_question", "policy_query": "سعر الشحن"})
    prompt = fake.calls[-1][0]["content"]
    assert "لا تقل إنك حوّلته" in prompt and "25 ريال" in prompt


def test_english_question_gets_an_english_reply_rule(monkeypatch, db):
    _, fake = run(monkeypatch, db, "How much is shipping?", {"intent": "policy_question", "policy_query": "سعر"})
    assert "in English" in fake.calls[-1][0]["content"]
    _, fake = run(monkeypatch, db, "كم السعر WS12345678", {"intent": "policy_question"})
    assert "in English" not in fake.calls[-1][0]["content"]


def test_model_down_hands_the_chat_to_a_person(monkeypatch, db):
    monkeypatch.setattr(llm, "chat", FakeLLM(fail=True))
    reply = support.answer(db, [{"role": "user", "content": "hello there"}])
    assert reply.handoff and "support team" in reply.text


def test_bad_triage_values_are_cleaned(monkeypatch, db):
    reply, _ = run(monkeypatch, db, "مرحبا", {"intent": "hack", "handoff": "yes", "tracking_number": "x" * 50})
    assert reply.intent == "other" and len(reply.tracking_number) <= 12


def test_policy_search_finds_the_right_section():
    knowledge.index.cache_clear()
    cases = {"سعر الشحن بين المدن": "الأسعار", "تغيير العنوان": "تغيير الموعد أو العنوان",
             "شحنة تالفة": "شحنة وصلت تالفة", "يوم الجمعة توصيل": "أيام وأوقات التوصيل",
             "ما كنت موجود وقت التسليم": "إذا ما كنت موجود", "ممنوع شحنه": "الممنوع شحنه"}
    for query, title in cases.items():
        assert knowledge.search(query, 1)[0]["title"].endswith(title), query


# ---------- conversations ----------

def fake_answer(handoff=""):
    return lambda db, history, hint, **kw: support.Reply(text="رد", handoff=handoff)


def test_chat_moves_from_agent_to_person_and_back(db):
    conv = chat.start(db, "ws-12345678", "واصل")
    assert conv.tracking_number == "WS12345678"
    chat.customer_says(db, conv, "سؤال", answer=fake_answer())
    assert conv.status == "ai"
    new = chat.customer_says(db, conv, "ابغا موظف", answer=fake_answer("طلب موظف"))
    assert conv.status == "waiting" and [m.role for m in new] == ["customer", "ai", "system"]
    called = []
    chat.customer_says(db, conv, "هلا؟", answer=lambda *a, **k: called.append(1))
    assert not called, "the agent must stay quiet once a person is asked for"
    chat.staff_says(db, conv, "هلا، معك سارة")
    assert conv.status == "human"
    chat.close(db, conv)
    chat.customer_says(db, conv, "سؤال جديد", answer=fake_answer())
    assert conv.status == "ai"


def test_chat_api_and_staff_inbox(client, staff, db, monkeypatch):
    monkeypatch.setattr(support, "answer", fake_answer("طلب موظف"))
    monkeypatch.setattr(chat.support, "answer", fake_answer("طلب موظف"))
    d = client.post("/api/chat", json={"tracking_number": ""}).json()
    token = d["token"]
    r = client.post(f"/api/chat/{token}/messages", json={"text": "ابغا موظف"}).json()
    assert r["status"] == "waiting"
    assert staff.get("/admin/api/badges").json()["inbox"] == 1
    page = staff.get("/admin/inbox").text
    assert "ينتظر موظف" in page
    from wasel.models import Conversation
    conv_id = db.query(Conversation).one().id
    staff.post(f"/admin/api/inbox/{conv_id}/messages", json={"text": "أهلًا، كيف أخدمك؟"})
    seen = client.get(f"/api/chat/{token}?after=0").json()
    assert seen["status"] == "human" and seen["messages"][-1]["role"] == "staff"
    assert client.post(f"/api/chat/{token}/messages", json={"text": ""}).status_code == 422
    assert client.get("/api/chat/not-a-token").status_code == 404


def test_customers_cannot_use_staff_chat(client):
    assert client.post("/admin/api/inbox/1/messages", json={"text": "x"}, follow_redirects=False).status_code == 303


def test_one_address_cannot_flood_the_model(client, monkeypatch):
    from wasel import web
    monkeypatch.setattr(chat.support, "answer", fake_answer())
    monkeypatch.setitem(web.RATE, "per_minute", 3)
    web._recent.clear()
    token = client.post("/api/chat", json={}).json()["token"]
    codes = [client.post(f"/api/chat/{token}/messages", json={"text": "سؤال"}).status_code for _ in range(5)]
    assert codes == [200, 200, 200, 429, 429]
    web._recent.clear()
