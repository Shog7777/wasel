"""The new pages, through the website."""
from wasel import options, shipments
from wasel.models import Booking, EmailLog, PickupPoint, Shipment


def make(db, status_path=("picked_up",)):
    c = shipments.get_or_create_customer(db, "فهد الحربي", "fahad@example.com", "0509998877", "جدة")
    s = shipments.create(db, c, "الرياض", "جدة", "عطور", 1)
    for st in status_path:
        shipments.update_status(db, s, st, notify=False)
    db.add(PickupPoint(city="جدة", name="خزانة الروضة", area="حي الروضة"))
    db.commit()
    options._tries.clear()
    return s


def test_tracking_page_change_needs_the_digits(client, db):
    s = make(db)
    r = client.post(f"/track/{s.tracking_number}/change", data={"kind": "address", "address": "حي الروضة شارع صاري مبنى 8"},
                    follow_redirects=True)
    assert "أكّد" in r.text
    r = client.post(f"/track/{s.tracking_number}/verify", data={"last4": "1111"}, follow_redirects=True)
    assert "ما تطابق" in r.text
    r = client.post(f"/track/{s.tracking_number}/verify", data={"last4": "8877"}, follow_redirects=True)
    assert "العنوان الجديد" in r.text
    r = client.post(f"/track/{s.tracking_number}/change", data={"kind": "address", "address": "حي الروضة شارع صاري مبنى 8"},
                    follow_redirects=True)
    assert "تم:" in r.text
    db.expire_all()
    assert db.get(Shipment, s.id).address == "حي الروضة شارع صاري مبنى 8"


def test_pin_shows_only_after_the_digits(client, db):
    s = make(db, ("picked_up", "in_transit", "out_for_delivery"))
    page = client.get(f"/track/{s.tracking_number}").text
    assert 'class="pin"' not in page
    client.post(f"/track/{s.tracking_number}/verify", data={"last4": "8877"})
    page = client.get(f"/track/{s.tracking_number}").text
    assert 'class="pin"' in page and s.pin in page


def test_rating_once_after_delivery(client, db, monkeypatch):
    from wasel import web
    monkeypatch.setattr(web, "review_rating", lambda *a, **k: None)
    s = make(db, ("picked_up", "in_transit", "out_for_delivery"))
    s.proof = "x"
    shipments.update_status(db, s, "delivered", notify=False)
    db.commit()
    r = client.post(f"/track/{s.tracking_number}/rate", data={"stars": "2", "comment": "تأخرت"}, follow_redirects=True)
    assert "شكرًا" in r.text
    r = client.post(f"/track/{s.tracking_number}/rate", data={"stars": "5"}, follow_redirects=True)
    assert "مرة وحدة" in r.text
    db.expire_all()
    assert db.get(Shipment, s.id).rating == 2


def test_booking_to_shipment(client, staff, db):
    r = client.get("/ship")
    assert r.status_code == 200 and "أرسل شحنة" in r.text
    assert client.post("/api/quote", json={"origin": "الرياض", "destination": "الدمام", "weight_kg": 8}).json()["price"] == 34
    data = dict(sender_name="متجر سارة", sender_email="sara@example.com", sender_phone="0551234567",
                pickup_address="حي الملقا شارع 12 مبنى 3", origin="الرياض", receiver_name="هيا الشهري",
                receiver_email="haya@example.com", receiver_phone="0567654321", receiver_address="حي الروضة شارع صاري مبنى 9",
                destination="جدة", description="ملابس", weight="2", cod_amount="150")
    r = client.post("/ship", data=data)
    assert "وصلنا طلبك" in r.text and "35" in r.text  # 25 + 10 cash on delivery
    b = db.query(Booking).one()
    r = staff.post(f"/admin/bookings/{b.id}/accept", follow_redirects=True)
    assert "رقم التتبّع" in r.text
    db.expire_all()
    s = db.query(Shipment).one()
    assert s.cod_amount == 150 and s.address.startswith("حي الروضة") and s.customer.phone == "0567654321"
    to = {e.to for e in db.query(EmailLog)}
    assert {"sara@example.com", "haya@example.com"} <= to


def test_booking_rejects_bad_input(client, db):
    r = client.post("/ship", data=dict(sender_name="س", sender_email="x", sender_phone="1", pickup_address="قصير",
                                       origin="الرياض", receiver_name="ه", receiver_email="y", receiver_phone="2",
                                       receiver_address="قصير", destination="جدة", weight="40"))
    assert r.status_code == 200 and 'role="alert"' in r.text and db.query(Booking).count() == 0


def test_staff_pages_and_delivery_with_pin(staff, db):
    s = make(db, ("picked_up", "in_transit", "out_for_delivery"))
    for url in ("/admin/deliveries", "/admin/ratings", "/admin/bookings", f"/admin/shipments/{s.tracking_number}/label",
                f"/admin/shipments/{s.tracking_number}"):
        assert staff.get(url).status_code == 200, url
    assert s.pin not in staff.get(f"/admin/shipments/{s.tracking_number}").text.split("رمز التسليم")[1][:120]
    r = staff.post(f"/admin/shipments/{s.tracking_number}/deliver", data={"pin": "0000" if s.pin != "0000" else "1111"},
                   follow_redirects=True)
    assert "غير صحيح" in r.text
    r = staff.post(f"/admin/shipments/{s.tracking_number}/deliver", data={"pin": s.pin, "back": "/admin/deliveries"},
                   follow_redirects=True)
    assert "تم تسليم" in r.text


def test_move_to_pickup_point_needs_a_point(staff, db):
    s = make(db, ("picked_up", "in_transit"))
    p = db.query(PickupPoint).one()
    r = staff.post(f"/admin/shipments/{s.tracking_number}/status", data={"status": "at_pickup_point", "point_id": str(p.id)},
                   follow_redirects=True)
    db.expire_all()
    assert db.get(Shipment, s.id).status == "at_pickup_point"


def test_login_is_limited_after_10_wrong_passwords(client):
    from wasel import web
    web._login_tries.clear()
    for _ in range(10):
        client.post("/admin/login", data={"email": "staff@example.com", "password": "wrong"})
    r = client.post("/admin/login", data={"email": "staff@example.com", "password": "pw-123"}, follow_redirects=False)
    assert r.status_code == 200 and "محاولات كثيرة" in r.text
    web._login_tries.clear()


def test_security_headers_and_health(client):
    r = client.get("/healthz")
    assert r.json() == {"ok": True} and r.headers["X-Frame-Options"] == "DENY"


def test_demo_login_is_off_unless_demo_mode(client):
    assert client.post("/admin/demo", follow_redirects=False).status_code == 404


def test_production_refuses_example_secrets(monkeypatch):
    from wasel import web
    from wasel.config import Settings
    monkeypatch.setattr(web, "settings", Settings(site_url="https://wasel.example.com", secret_key="dev-secret"))
    import pytest
    with pytest.raises(RuntimeError):
        web.check_settings()


def test_postgres_url_uses_psycopg():
    from wasel.db import make_engine
    e = make_engine("postgres://u:p@localhost:5432/wasel")
    assert e.url.drivername == "postgresql+psycopg"
