from datetime import timedelta

import pytest

from wasel import shipments, statuses
from wasel.auth import check_password, hash_password
from wasel.models import now


def make(db, days=3):
    customer = shipments.get_or_create_customer(db, "سارة", "Sara@Example.com", "0500000000", "جدة")
    return shipments.create(db, customer, "الرياض", "جدة", "كتب", 2, days=days)


def test_new_shipment_has_a_tracking_number_and_a_first_event(db):
    s = make(db)
    assert s.tracking_number.startswith("WS") and len(s.tracking_number) == 10
    assert s.status == "created" and [e.status for e in s.events] == ["created"]
    assert s.customer.email == "sara@example.com"


def test_same_email_reuses_the_customer(db):
    a = shipments.get_or_create_customer(db, "x", "a@example.com")
    b = shipments.get_or_create_customer(db, "y", " A@example.com ")
    assert a.id == b.id


def test_full_journey_records_each_step(db):
    s = make(db)
    for status in ["picked_up", "in_transit", "at_hub", "out_for_delivery", "delivered"]:
        shipments.update_status(db, s, status, "جدة")
    assert [e.status for e in s.events][-1] == "delivered"
    assert s.delivered_at is not None and len(s.events) == 6


@pytest.mark.parametrize("old,new", [("created", "delivered"), ("created", "in_transit")])
def test_impossible_moves_are_refused(db, old, new):
    s = make(db)
    with pytest.raises(shipments.StatusError):
        shipments.update_status(db, s, new)
    assert s.status == "created" and len(s.events) == 1


def test_nothing_moves_after_delivery(db):
    s = make(db)
    for status in ["picked_up", "in_transit", "out_for_delivery", "delivered"]:
        shipments.update_status(db, s, status)
    with pytest.raises(shipments.StatusError):
        shipments.update_status(db, s, "returned")


def test_listeners_hear_every_change_unless_told_not_to(db):
    heard = []
    shipments.status_listeners.append(lambda db, s, e: heard.append(e.status))
    try:
        s = make(db)
        shipments.update_status(db, s, "picked_up")
        shipments.update_status(db, s, "in_transit", notify=False)
    finally:
        shipments.status_listeners.pop()
    assert heard == ["picked_up"]


def test_late_means_past_the_date_and_not_finished(db):
    s = make(db, days=1)
    assert not shipments.is_late(s)
    assert shipments.is_late(s, now() + timedelta(days=2))
    for status in ["picked_up", "in_transit", "out_for_delivery", "delivered"]:
        shipments.update_status(db, s, status)
    assert not shipments.is_late(s, now() + timedelta(days=2))


def test_tracking_lookup_ignores_case_spaces_and_dashes(db):
    s = make(db)
    messy = " " + s.tracking_number.lower()[:4] + "-" + s.tracking_number[4:] + " "
    assert shipments.find(db, messy).id == s.id
    assert shipments.find(db, "WS00000000") is None


def test_every_status_has_names_and_a_place_on_the_bar():
    for status in statuses.STATUSES:
        assert statuses.label(status, "ar") and statuses.label(status, "en")
        assert 0 <= statuses.journey_step(status) < len(statuses.JOURNEY)
        assert all(n in statuses.STATUSES for n in statuses.NEXT[status])


def test_passwords():
    stored = hash_password("s3cret")
    assert check_password("s3cret", stored) and not check_password("wrong", stored)
    assert hash_password("s3cret") != stored
