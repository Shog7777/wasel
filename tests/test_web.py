from wasel import shipments


def make(db):
    c = shipments.get_or_create_customer(db, "ريم", "reem@example.com", "0511111111", "جدة")
    s = shipments.create(db, c, "الرياض", "جدة", "كتب", 2)
    db.commit()
    return s


def test_home_and_tracking_page(client, db):
    s = make(db)
    assert "وين وصلت شحنتك" in client.get("/").text
    r = client.get("/track", params={"number": s.tracking_number.lower()}, follow_redirects=True)
    assert r.status_code == 200 and s.tracking_number in r.text and "تم إنشاء الشحنة" in r.text


def test_tracking_page_hides_private_details(client, db):
    s = make(db)
    text = client.get(f"/track/{s.tracking_number}").text
    assert "reem@example.com" not in text and "0511111111" not in text and "ريم" not in text


def test_unknown_number_says_so(client):
    r = client.get("/track/WS99999999")
    assert r.status_code == 200 and "ما لقينا هذا الرقم" in r.text


def test_dashboard_needs_login(client):
    for url in ["/admin", "/admin/shipments", "/admin/customers", "/admin/shipments/new"]:
        r = client.get(url, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/admin/login")


def test_wrong_password_is_refused(client):
    r = client.post("/admin/login", data={"email": "staff@example.com", "password": "nope"})
    assert "غير صحيحة" in r.text and client.get("/admin", follow_redirects=False).status_code == 303


def test_login_does_not_redirect_outside(client):
    r = client.post("/admin/login", data={"email": "staff@example.com", "password": "pw-123",
                                          "next": "https://evil.example"}, follow_redirects=False)
    assert r.headers["location"] == "/admin"


def test_staff_create_and_move_a_shipment(staff, db):
    r = staff.post("/admin/shipments/new", data={"name": "فهد", "email": "fahad@example.com", "origin": "الدمام",
                                                 "destination": "أبها", "weight": "3", "days": "2"},
                   follow_redirects=False)
    assert r.status_code == 303
    number = r.headers["location"].split("/")[-1].split("?")[0]
    r = staff.post(f"/admin/shipments/{number}/status", data={"status": "picked_up"}, follow_redirects=True)
    assert "صارت الحالة" in r.text
    r = staff.post(f"/admin/shipments/{number}/status", data={"status": "delivered"}, follow_redirects=True)
    assert "لا يمكن" in r.text
    db.expire_all()
    assert shipments.find(db, number).status == "picked_up"


def test_bad_new_shipment_input_is_explained(staff):
    r = staff.post("/admin/shipments/new", data={"name": "x", "email": "not-an-email", "origin": "a",
                                                 "destination": "b"})
    assert "بريدًا صحيحًا" in r.text
    r = staff.post("/admin/shipments/new", data={"name": "x", "email": "x@example.com", "origin": "a",
                                                 "destination": "b", "days": "90"})
    assert "بين 1 و30" in r.text


def test_dashboard_pages_render(staff, db):
    s = make(db)
    for url in ["/admin", "/admin/shipments", "/admin/shipments?late=1&q=ريم", f"/admin/shipments/{s.tracking_number}",
                "/admin/customers?q=جدة", "/admin/shipments/new"]:
        assert staff.get(url).status_code == 200, url
