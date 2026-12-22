"""Emails: build them, save every one, and send them when SMTP is set.

Status emails go to every customer, because they are about their own shipment.
Campaigns go only to customers who agreed, and each one has an unsubscribe link.
"""
import html
import smtplib
from email.message import EmailMessage

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import shipments, statuses
from .config import settings
from .models import Campaign, Customer, EmailLog, Shipment, ShipmentEvent

# Called with (db, shipment, event) and returns (subject, intro) or None. The writer agent sets this.
status_writer = None


def esc(text: str) -> str:
    return html.escape(text or "")


def paragraphs(text: str) -> str:
    return "".join(f'<p style="margin:0 0 14px">{esc(p)}</p>' for p in (text or "").split("\n") if p.strip())


def layout(title: str, body_html: str, footer_html: str = "") -> str:
    """One simple, email-safe layout: tables and inline styles, right to left."""
    return f"""<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><title>{esc(title)}</title></head>
<body style="margin:0;background:#E9EDF0;font-family:Tahoma,Arial,sans-serif;color:#0E2A3B">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#E9EDF0"><tr><td align="center" style="padding:28px 12px">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;background:#ffffff;border-radius:10px;overflow:hidden" dir="rtl">
<tr><td style="background:#0E2A3B;padding:18px 24px;color:#ffffff;font-size:18px;font-weight:bold">
<span style="color:#F2601E">&#9679;</span> {esc(settings.company_name)}</td></tr>
<tr><td style="padding:26px 24px 10px;font-size:15px;line-height:1.8;text-align:right">{body_html}</td></tr>
<tr><td style="padding:14px 24px 22px;font-size:12px;line-height:1.7;color:#7B8F9B;text-align:right;border-top:1px solid #E6EBEF">{footer_html or esc(settings.company_name)}</td></tr>
</table></td></tr></table></body></html>"""


def button(text: str, url: str) -> str:
    return (f'<a href="{esc(url)}" style="display:inline-block;background:#0E2A3B;color:#ffffff;text-decoration:none;'
            f'padding:11px 22px;border-radius:6px;font-weight:bold">{esc(text)}</a>')


def track_url(s: Shipment) -> str:
    return f"{settings.site_url}/track/{s.tracking_number}"


def default_status_text(s: Shipment, event: ShipmentEvent) -> tuple[str, str]:
    name = s.customer.name.split()[0]
    where = f" ({event.location})" if event.location else ""
    lines = {
        "picked_up": f"أهلًا {name}، استلمنا شحنتك من المرسل في {s.origin_city}، وبدأت رحلتها لك.",
        "in_transit": f"أهلًا {name}، شحنتك في الطريق إلى {s.destination_city}{where}.",
        "at_hub": f"أهلًا {name}، وصلت شحنتك مركز الفرز{where}، وقريب تخرج لك.",
        "out_for_delivery": f"أهلًا {name}، شحنتك مع المندوب الحين وفي طريقها لك. خلك قريب من جوالك.",
        "delivered": f"أهلًا {name}، تم تسليم شحنتك. نتمنى إنها وصلتك بالسلامة.",
        "failed_attempt": f"أهلًا {name}، حاول المندوب يسلّمك الشحنة وما قدر. بنعيد المحاولة، ولو تبغى وقت ثاني رد على المساعد في صفحة التتبّع.",
        "returned": f"أهلًا {name}، رجعت شحنتك للمرسل بعد تعذّر التسليم. تواصل معنا إذا تبغى نعيد إرسالها.",
    }
    subject = f"{statuses.label(event.status)}: شحنتك {s.tracking_number}"
    return subject, lines.get(event.status, f"أهلًا {name}، تحدثت حالة شحنتك إلى: {statuses.label(event.status)}.")


def status_email(db: Session, s: Shipment, event: ShipmentEvent) -> tuple[str, str]:
    subject, intro = default_status_text(s, event)
    if status_writer is not None:
        try:
            written = status_writer(db, s, event)
            if written:
                subject, intro = written
        except Exception:  # the email still goes out with the plain text
            pass
    body = (paragraphs(intro) +
            (f'<p style="margin:0 0 14px;color:#47606F">ملاحظة: {esc(event.note)}</p>' if event.note else "") +
            f'<p style="margin:0 0 6px;color:#7B8F9B;font-size:13px">رقم التتبّع</p>'
            f'<p style="margin:0 0 20px;font-size:20px;letter-spacing:2px;font-weight:bold" dir="ltr">{esc(s.tracking_number)}</p>'
            f'<p style="margin:0 0 20px">{button("تتبّع شحنتك", track_url(s))}</p>')
    footer = "وصلك هذا البريد لأن عندك شحنة معنا. عندك سؤال؟ افتح صفحة التتبّع وكلم المساعد."
    return subject, layout(subject, body, esc(footer))


def deliver(db: Session, to: str, subject: str, html_body: str, kind: str, shipment_id=None, campaign_id=None,
            headers: dict | None = None) -> EmailLog:
    log = EmailLog(to=to, subject=subject, html=html_body, kind=kind, shipment_id=shipment_id, campaign_id=campaign_id)
    if settings.email_backend == "smtp" and settings.smtp_host:
        try:
            msg = EmailMessage()
            msg["Subject"] = subject
            msg["From"] = settings.email_from or settings.smtp_user
            msg["To"] = to
            for k, v in (headers or {}).items():
                msg[k] = v
            msg.set_content("افتح هذا البريد في برنامج يعرض HTML.")
            msg.add_alternative(html_body, subtype="html")
            with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20) as server:
                server.starttls()
                if settings.smtp_user:
                    server.login(settings.smtp_user, settings.smtp_password)
                server.send_message(msg)
            log.state = "sent"
        except Exception as exc:  # keep the email so staff can see what failed
            log.state, log.error = "failed", str(exc)[:300]
    db.add(log)
    db.flush()
    return log


def on_status_change(db: Session, s: Shipment, event: ShipmentEvent):
    subject, body = status_email(db, s, event)
    deliver(db, s.customer.email, subject, body, "status", shipment_id=s.id)


shipments.status_listeners.append(on_status_change)


# ---------- campaigns ----------

def audience(db: Session, choice: str) -> list[Customer]:
    query = select(Customer).where(Customer.marketing_opt_in.is_(True)).order_by(Customer.id)
    if choice.startswith("city:"):
        query = query.where(Customer.city == choice.removeprefix("city:"))
    return list(db.scalars(query))


def unsubscribe_url(c: Customer) -> str:
    return f"{settings.site_url}/unsubscribe/{c.unsubscribe_token}"


def campaign_email(c: Customer, subject: str, body: str) -> str:
    name = c.name.split()[0]
    content = paragraphs(f"أهلًا {name}،\n{body}") + f'<p style="margin:6px 0 20px">{button("زر موقعنا", settings.site_url)}</p>'
    footer = (f'وصلك هذا البريد لأنك وافقت على عروض {esc(settings.company_name)}. '
              f'<a href="{esc(unsubscribe_url(c))}" style="color:#47606F">إلغاء الاشتراك</a>')
    return layout(subject, content, footer)


def send_campaign(db: Session, subject: str, body: str, choice: str = "all") -> Campaign:
    campaign = Campaign(subject=subject.strip(), body=body.strip(), audience=choice)
    db.add(campaign)
    db.flush()
    for c in audience(db, choice):
        deliver(db, c.email, campaign.subject, campaign_email(c, campaign.subject, campaign.body), "campaign",
                campaign_id=campaign.id, headers={"List-Unsubscribe": f"<{unsubscribe_url(c)}>"})
        campaign.sent_count += 1
    db.flush()
    return campaign


def unsubscribe(db: Session, token: str) -> Customer | None:
    c = db.scalar(select(Customer).where(Customer.unsubscribe_token == token))
    if c:
        c.marketing_opt_in = False
        db.flush()
    return c
