from sqlalchemy import select

from wasel import emails, shipments
from wasel.models import EmailLog


def customer(db, n, opt_in, city="جدة"):
    return shipments.get_or_create_customer(db, f"عميل {n}", f"c{n}@example.com", city=city, marketing_opt_in=opt_in)


def test_each_status_change_saves_one_email_to_the_customer(db):
    s = shipments.create(db, customer(db, 1, False), "الرياض", "جدة")
    shipments.update_status(db, s, "picked_up", "الرياض")
    shipments.update_status(db, s, "in_transit", "بين الرياض وجدة", note="<b>x</b>")
    mails = db.scalars(select(EmailLog).order_by(EmailLog.id)).all()
    assert [m.to for m in mails] == ["c1@example.com"] * 2
    assert all(m.kind == "status" and m.state == "saved" for m in mails)
    assert s.tracking_number in mails[0].subject and f"/track/{s.tracking_number}" in mails[0].html
    assert "<b>x</b>" not in mails[1].html and "&lt;b&gt;x&lt;/b&gt;" in mails[1].html


def test_seed_style_updates_send_nothing(db):
    s = shipments.create(db, customer(db, 1, False), "الرياض", "جدة")
    shipments.update_status(db, s, "picked_up", notify=False)
    assert db.scalar(select(EmailLog)) is None


def test_campaign_goes_only_to_customers_who_agreed(db):
    customer(db, 1, True, "جدة"); customer(db, 2, False, "جدة"); customer(db, 3, True, "الرياض")
    c = emails.send_campaign(db, "عرض", "شحن مجاني هذا الأسبوع", "all")
    assert c.sent_count == 2
    to = {m.to for m in db.scalars(select(EmailLog).where(EmailLog.campaign_id == c.id))}
    assert to == {"c1@example.com", "c3@example.com"}
    assert emails.send_campaign(db, "عرض", "لعملاء جدة فقط", "city:جدة").sent_count == 1


def test_every_campaign_email_has_its_own_unsubscribe_link(db):
    a = customer(db, 1, True)
    emails.send_campaign(db, "عرض", "نص العرض هنا")
    mail = db.scalar(select(EmailLog).where(EmailLog.kind == "campaign"))
    assert f"/unsubscribe/{a.unsubscribe_token}" in mail.html


def test_unsubscribe_stops_campaigns(db):
    a = customer(db, 1, True)
    assert emails.unsubscribe(db, a.unsubscribe_token).id == a.id
    assert emails.send_campaign(db, "عرض", "نص العرض هنا").sent_count == 0
    assert emails.unsubscribe(db, "wrong") is None


def test_smtp_failure_is_kept_not_lost(db, monkeypatch):
    from wasel import config
    monkeypatch.setattr(emails, "settings", config.Settings(email_backend="smtp", smtp_host="127.0.0.1", smtp_port=1))
    log = emails.deliver(db, "x@example.com", "s", "<p>h</p>", "status")
    assert log.state == "failed" and log.error


def test_a_broken_writer_falls_back_to_the_plain_text(db, monkeypatch):
    def broken(*a):
        raise RuntimeError("model down")
    monkeypatch.setattr(emails, "status_writer", broken)
    s = shipments.create(db, customer(db, 1, False), "الرياض", "جدة")
    shipments.update_status(db, s, "picked_up", "الرياض")
    assert "استلمنا شحنتك" in db.scalar(select(EmailLog)).html


def test_campaign_and_outbox_pages(staff, db):
    customer(db, 1, True); db.commit()
    r = staff.post("/admin/campaigns", data={"subject": "عرض الشتاء", "body": "خصم 20% على الشحن", "audience": "all"},
                   follow_redirects=True)
    assert "انرسلت الحملة لـ 1" in r.text
    r = staff.get("/admin/emails?kind=campaign")
    assert "عرض الشتاء" in r.text
    mail_id = db.scalar(select(EmailLog.id))
    assert "srcdoc" in staff.get(f"/admin/emails/{mail_id}").text
    assert "ما فيه عملاء" in staff.post("/admin/campaigns", data={"subject": "عرض", "body": "نص طويل كفاية",
                                                                   "audience": "city:تبوك"}, follow_redirects=True).text


def test_unsubscribe_page(client, db):
    a = customer(db, 1, True); db.commit()
    assert "ألغينا اشتراكك" in client.get(f"/unsubscribe/{a.unsubscribe_token}").text
    assert "الرابط غير صالح" in client.get("/unsubscribe/nope").text
