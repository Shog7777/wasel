"""Delivery options, the requests agent (with a stand-in for the model), prices, proof of delivery and bookings."""
import json
from datetime import date, timedelta

import pytest

from wasel import chat, emails, options, pricing, shipments  # noqa: F401  (emails registers the listeners)
from wasel.agents import requests
from wasel.models import Conversation, DeliveryChange, EmailLog, PickupPoint


@pytest.fixture(autouse=True)
def clear_tries():
    options._tries.clear()


@pytest.fixture
def ship(db):
    c = shipments.get_or_create_customer(db, "ريم العتيبي", "reem@example.com", "0551112233", "جدة")
    s = shipments.create(db, c, "الرياض", "جدة", "كتب", 2, days=2)
    shipments.update_status(db, s, "picked_up", "الرياض", notify=False)
    db.add_all([PickupPoint(city="جدة", name="خزانة الروضة", area="حي الروضة"),
                PickupPoint(city="الرياض", name="خزانة النرجس", area="حي النرجس")])
    db.commit()
    return s


def first_weekday(s, weekday):
    return next(d for d in options.open_days(s) if d.weekday() == weekday)


# ---------- rules ----------

def test_open_days_skip_friday_and_start_after_today(ship):
    days = options.open_days(ship)
    assert days and all(d.weekday() != 4 for d in days)
    assert days[0] > date.today() - timedelta(days=1)
    assert len(days) <= options.WINDOW_DAYS + 1


def test_saturday_has_no_morning(ship):
    sat = first_weekday(ship, 5)
    with pytest.raises(options.OptionError):
        options.check(None, ship, "reschedule", sat.isoformat(), "morning")
    assert options.check(None, ship, "reschedule", sat.isoformat(), "evening")["slot"] == "evening"


def test_friday_and_far_days_are_refused(ship):
    friday = next(d for d in (date.today() + timedelta(days=i) for i in range(1, 9)) if d.weekday() == 4)
    with pytest.raises(options.OptionError, match="الجمعة"):
        options.check(None, ship, "reschedule", friday.isoformat(), "evening")
    with pytest.raises(options.OptionError):
        options.check(None, ship, "reschedule", (date.today() + timedelta(days=30)).isoformat(), "evening")


def test_no_changes_once_with_the_courier(db, ship):
    for st in ("in_transit", "out_for_delivery"):
        shipments.update_status(db, ship, st, notify=False)
    assert options.why_not(ship)
    with pytest.raises(options.OptionError):
        options.check(db, ship, "address", address="حي الروضة شارع صاري مبنى 8")


def test_pickup_point_must_be_in_the_destination_city(db, ship):
    riyadh = db.query(PickupPoint).filter_by(city="الرياض").one()
    with pytest.raises(options.OptionError):
        options.check(db, ship, "pickup_point", point_id=riyadh.id)


def test_apply_changes_the_shipment_logs_it_and_emails(db, ship):
    day = options.open_days(ship)[0]
    slot = next(iter(options.slots_for(day)))
    row = options.apply(db, ship, {"kind": "reschedule", "day": day.isoformat(), "slot": slot}, "page")
    assert ship.delivery_day == day.isoformat() and ship.delivery_slot == slot
    assert "طلب العميل" in ship.events[-1].note and row.source == "page"
    assert db.query(EmailLog).filter(EmailLog.subject.contains("تم تحديث التوصيل")).count() == 1
    assert not shipments.is_late(ship)


def test_verify_uses_the_last_4_digits_and_locks_after_5_wrong(ship):
    assert options.verify(ship, "2233")
    for _ in range(options.MAX_TRIES):
        assert not options.verify(ship, "0000")
    assert not options.verify(ship, "2233")  # locked for an hour


# ---------- the requests agent ----------

def form(**kw):
    base = {"about_change": True, "action": "", "day": "", "slot": "", "address": "", "point_id": None,
            "phone_last4": "", "confirm": "", "wants_human": False}
    return lambda *a, **k: base | kw


def say(db, conv, text, f):
    conv.messages.append(__import__("wasel.models", fromlist=["Message"]).Message(role="customer", text=text))
    return requests.handle(db, conv, chat.history(conv), understand=f)


def test_agent_asks_for_the_digits_then_the_time_then_confirms_then_applies(db, ship):
    conv = chat.start(db, ship.tracking_number)
    day = first_weekday(ship, 0).isoformat() if any(d.weekday() == 0 for d in options.open_days(ship)) else options.open_days(ship)[0].isoformat()
    t = say(db, conv, "ابي اأجل التوصيل ليوم الاثنين", form(action="reschedule", day=day))
    assert "آخر 4 أرقام" in t.text and not t.done
    t = say(db, conv, "2233", form(action="reschedule"))
    assert "أي وقت" in t.text and conv.verified == ship.tracking_number
    t = say(db, conv, "المساء", form(slot="evening"))
    assert "أأكد" in t.text and not t.done and ship.delivery_day == ""
    t = say(db, conv, "إيه", form(confirm="yes"))
    assert t.done and ship.delivery_day == day and ship.delivery_slot == "evening" and conv.draft == ""
    assert db.query(DeliveryChange).one().source == "chat"


def test_agent_never_applies_without_a_yes(db, ship):
    conv = chat.start(db, ship.tracking_number)
    conv.verified = ship.tracking_number
    t = say(db, conv, "حولها لعنوان حي الروضة شارع صاري مبنى 8", form(action="address", address="حي الروضة شارع صاري مبنى 8", confirm="yes"))
    assert "أأكد" in t.text and not t.done and ship.address == ""
    t = say(db, conv, "لا خلاص", form(confirm="no"))
    assert not t.done and ship.address == "" and conv.draft == ""


def test_changing_the_answer_after_the_summary_asks_again(db, ship):
    conv = chat.start(db, ship.tracking_number)
    conv.verified = ship.tracking_number
    days = options.open_days(ship)
    say(db, conv, "x", form(action="reschedule", day=days[0].isoformat(), slot="evening"))
    t = say(db, conv, "لا خلها اليوم اللي بعده نعم", form(day=days[1].isoformat(), confirm="yes"))
    assert not t.done and "أأكد" in t.text  # the summary changed, so the agent asks again


def test_wrong_digits_never_change_anything(db, ship):
    conv = chat.start(db, ship.tracking_number)
    t = say(db, conv, "ابي استلمها من الخزانة", form(action="pickup_point"))
    t = say(db, conv, "9999", form())
    assert "ما تطابق" in t.text and conv.verified == ""


def test_cancel_goes_to_a_person(db, ship):
    conv = chat.start(db, ship.tracking_number)
    t = say(db, conv, "ابي الغي الشحنة", form(action="cancel"))
    assert t.handoff and "موظف" in t.text


def test_a_different_question_leaves_the_form(db, ship):
    conv = chat.start(db, ship.tracking_number)
    conv.draft = json.dumps({"action": "reschedule", "tracking": ship.tracking_number})
    t = say(db, conv, "كم سعر الشحن؟", form(about_change=False))
    assert t.passed and conv.draft == ""


def test_friday_in_chat_is_explained_and_asked_again(db, ship):
    conv = chat.start(db, ship.tracking_number)
    conv.verified = ship.tracking_number
    friday = next(d for d in (date.today() + timedelta(days=i) for i in range(1, 9)) if d.weekday() == 4)
    t = say(db, conv, "الجمعة", form(action="reschedule", day=friday.isoformat(), slot="evening"))
    assert "الجمعة" in t.text and not t.done


def test_model_failure_hands_off(db, ship):
    from wasel.agents import llm

    def broken(*a, **k):
        raise llm.LLMUnavailable("down")
    conv = chat.start(db, ship.tracking_number)
    t = say(db, conv, "ابي اغير الموعد", broken)
    assert t.handoff


# ---------- prices, proof of delivery ----------

def test_prices_follow_the_policy():
    assert pricing.quote("الرياض", "الرياض", 3)["price"] == 18
    assert pricing.quote("الرياض", "الدمام", 8)["price"] == 34
    assert pricing.quote("جدة", "أبها", 5.2, cod=True)["price"] == 25 + 3 + 10
    assert pricing.quote("الرياض", "جدة", 1)["days"].startswith("2")
    with pytest.raises(pricing.QuoteError):
        pricing.quote("الرياض", "جدة", 31)


def test_delivery_needs_the_pin_or_a_reason(db, ship):
    for st in ("in_transit", "out_for_delivery"):
        shipments.update_status(db, ship, st, notify=False)
    with pytest.raises(shipments.StatusError):
        shipments.hand_over(db, ship, "0000" if ship.pin != "0000" else "1111")
    with pytest.raises(shipments.StatusError):
        shipments.hand_over(db, ship)
    shipments.hand_over(db, ship, ship.pin)
    assert ship.status == "delivered" and ship.proof == "سُلّمت برمز التسليم"
