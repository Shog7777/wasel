"""The website: public tracking pages and the staff dashboard."""
from collections import Counter
from pathlib import Path
from urllib.parse import quote

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session
from starlette.middleware.sessions import SessionMiddleware

from . import auth, shipments, statuses
from .config import settings
from .db import get_db, init_db
from .models import AgentAction, Customer, Shipment, now
from .ui import fmt_date, fmt_time, templates

HERE = Path(__file__).parent
from contextlib import asynccontextmanager


@asynccontextmanager
async def lifespan(app):
    import asyncio
    init_db()
    task = None
    if settings.auto_scan_minutes > 0 and settings.llm_api_key:
        async def loop():
            while True:
                await asyncio.sleep(settings.auto_scan_minutes * 60)
                await asyncio.to_thread(run_scan)
        task = asyncio.create_task(loop())
    yield
    if task:
        task.cancel()


app = FastAPI(title="Wasel", docs_url=None, redoc_url=None, lifespan=lifespan)
app.add_middleware(SessionMiddleware, secret_key=settings.secret_key, same_site="lax", max_age=60 * 60 * 12)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
routers = []  # later modules add their routes here


def page(request: Request, name: str, **ctx):
    return templates.TemplateResponse(request, name, ctx)


def go(url: str, flash: str = "") -> RedirectResponse:
    if flash:
        url += ("&" if "?" in url else "?") + "msg=" + quote(flash)
    return RedirectResponse(url, status_code=303)


class LoginNeeded(Exception):
    pass


@app.exception_handler(LoginNeeded)
def to_login(request: Request, exc: LoginNeeded):
    return go("/admin/login?next=" + quote(str(request.url.path)))


def staff_only(request: Request, db: Session = Depends(get_db)):
    staff = auth.current_staff(request, db)
    if staff is None:
        raise LoginNeeded()
    request.state.staff = staff
    return staff


# ---------- public ----------

@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    return page(request, "home.html")


@app.get("/track")
def track_form(number: str = ""):
    return go(f"/track/{shipments.normalize_tracking(number)}") if number.strip() else go("/")


@app.get("/track/{number}", response_class=HTMLResponse)
def track(request: Request, number: str, db: Session = Depends(get_db)):
    shipment = shipments.find(db, number)
    if shipment is None:
        return page(request, "track_missing.html", number=shipments.normalize_tracking(number))
    return page(request, "track.html", s=shipment, late=shipments.is_late(shipment),
                events=list(reversed(shipment.events)))


# ---------- staff ----------

@app.get("/admin/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "/admin"):
    return page(request, "admin/login.html", next=next, error="")


@app.post("/admin/login", response_class=HTMLResponse)
def login(request: Request, email: str = Form(...), password: str = Form(...), next: str = Form("/admin"),
          db: Session = Depends(get_db)):
    staff = auth.login(db, email, password)
    if staff is None:
        return page(request, "admin/login.html", next=next, error="البريد أو كلمة المرور غير صحيحة.")
    request.session["staff_id"] = staff.id
    return go(next if next.startswith("/admin") else "/admin")


@app.post("/admin/logout")
def logout(request: Request):
    request.session.clear()
    return go("/admin/login")


@app.get("/admin", response_class=HTMLResponse)
def overview(request: Request, db: Session = Depends(get_db), staff=Depends(staff_only)):
    counts = Counter(dict(db.execute(select(Shipment.status, func.count()).group_by(Shipment.status)).all()))
    active = db.scalars(select(Shipment).where(Shipment.status.not_in(statuses.FINAL))).all()
    late = sorted((s for s in active if shipments.is_late(s)), key=lambda s: s.expected_delivery)
    recent = db.scalars(select(Shipment).order_by(Shipment.updated_at.desc()).limit(8)).all()
    stages = ["created", "picked_up", "in_transit", "at_hub", "out_for_delivery", "failed_attempt"]
    pending = db.scalar(select(func.count()).select_from(AgentAction).where(AgentAction.status == "pending")) or 0
    return page(request, "admin/overview.html", nav="overview", counts=counts, pending=pending, stages=stages, late=late,
                recent=recent, active=len(active), total=sum(counts.values()),
                delivered=counts.get("delivered", 0))


@app.get("/admin/shipments", response_class=HTMLResponse)
def shipment_list(request: Request, q: str = "", status: str = "", late: str = "", db: Session = Depends(get_db),
                  staff=Depends(staff_only)):
    query = select(Shipment).join(Customer).order_by(Shipment.updated_at.desc())
    if q.strip():
        like = f"%{q.strip()}%"
        query = query.where(or_(Shipment.tracking_number.ilike(f"%{shipments.normalize_tracking(q)}%"),
                                Customer.name.ilike(like), Customer.email.ilike(like),
                                Shipment.destination_city.ilike(like)))
    if status in statuses.STATUSES:
        query = query.where(Shipment.status == status)
    rows = db.scalars(query).all()
    if late:
        rows = [s for s in rows if shipments.is_late(s)]
    return page(request, "admin/shipments.html", nav="shipments", rows=rows, q=q, status=status, late=late,
                is_late=shipments.is_late)


@app.get("/admin/shipments/new", response_class=HTMLResponse)
def new_shipment_page(request: Request, staff=Depends(staff_only)):
    return page(request, "admin/shipment_new.html", nav="shipments", error="", form={})


@app.post("/admin/shipments/new", response_class=HTMLResponse)
def new_shipment(request: Request, name: str = Form(...), email: str = Form(...), phone: str = Form(""),
                 origin: str = Form(...), destination: str = Form(...), description: str = Form(""),
                 weight: float = Form(1.0), days: int = Form(3), marketing: str = Form(""),
                 db: Session = Depends(get_db), staff=Depends(staff_only)):
    form = dict(name=name, email=email, phone=phone, origin=origin, destination=destination,
                description=description, weight=weight, days=days)
    if "@" not in email or "." not in email.split("@")[-1]:
        return page(request, "admin/shipment_new.html", nav="shipments", form=form,
                    error="اكتب بريدًا صحيحًا للعميل، نرسل عليه تحديثات الشحنة.")
    if not 1 <= days <= 30 or weight <= 0:
        return page(request, "admin/shipment_new.html", nav="shipments", form=form,
                    error="مدة التوصيل بين 1 و30 يومًا، والوزن أكبر من صفر.")
    customer = shipments.get_or_create_customer(db, name, email, phone, destination, bool(marketing))
    s = shipments.create(db, customer, origin, destination, description, weight, days)
    db.commit()
    return go(f"/admin/shipments/{s.tracking_number}", f"أُنشئت الشحنة {s.tracking_number}")


@app.get("/admin/shipments/{number}", response_class=HTMLResponse)
def shipment_detail(request: Request, number: str, db: Session = Depends(get_db), staff=Depends(staff_only)):
    s = shipments.find(db, number)
    if s is None:
        raise HTTPException(404)
    return page(request, "admin/shipment.html", nav="shipments", s=s, late=shipments.is_late(s),
                events=list(reversed(s.events)), next_steps=statuses.NEXT[s.status], extra=detail_extra(db, s))


detail_extra_parts = []  # later modules add panels to the shipment page


def detail_extra(db, s):
    return [part(db, s) for part in detail_extra_parts]


@app.post("/admin/shipments/{number}/status")
def change_status(number: str, status: str = Form(...), location: str = Form(""), note: str = Form(""),
                  db: Session = Depends(get_db), staff=Depends(staff_only)):
    s = shipments.find(db, number)
    if s is None:
        raise HTTPException(404)
    try:
        shipments.update_status(db, s, status, location or s.destination_city, note)
    except shipments.StatusError:
        return go(f"/admin/shipments/{s.tracking_number}", "لا يمكن نقل الشحنة لهذه الحالة من حالتها الحالية.")
    db.commit()
    return go(f"/admin/shipments/{s.tracking_number}", f"صارت الحالة: {statuses.label(status)}")


@app.get("/admin/customers", response_class=HTMLResponse)
def customer_list(request: Request, q: str = "", db: Session = Depends(get_db), staff=Depends(staff_only)):
    query = select(Customer).order_by(Customer.name)
    if q.strip():
        like = f"%{q.strip()}%"
        query = query.where(or_(Customer.name.ilike(like), Customer.email.ilike(like), Customer.city.ilike(like)))
    rows = db.scalars(query).all()
    return page(request, "admin/customers.html", nav="customers", rows=rows, q=q)


# ---------- emails and campaigns ----------
from . import emails  # noqa: E402  (registers the status email)
from .models import Campaign, EmailLog  # noqa: E402


@app.get("/unsubscribe/{token}", response_class=HTMLResponse)
def unsubscribe(request: Request, token: str, db: Session = Depends(get_db)):
    customer = emails.unsubscribe(db, token)
    db.commit()
    return page(request, "unsubscribed.html", ok=customer is not None)


@app.get("/admin/emails", response_class=HTMLResponse)
def email_list(request: Request, kind: str = "", db: Session = Depends(get_db), staff=Depends(staff_only)):
    query = select(EmailLog).order_by(EmailLog.id.desc()).limit(200)
    if kind in ("status", "delay", "campaign"):
        query = query.where(EmailLog.kind == kind)
    return page(request, "admin/emails.html", nav="emails", rows=db.scalars(query).all(), kind=kind,
                backend=settings.email_backend if settings.smtp_host else "outbox")


@app.get("/admin/emails/{email_id}", response_class=HTMLResponse)
def email_view(request: Request, email_id: int, db: Session = Depends(get_db), staff=Depends(staff_only)):
    mail = db.get(EmailLog, email_id)
    if mail is None:
        raise HTTPException(404)
    return page(request, "admin/email.html", nav="emails", m=mail)


@app.get("/admin/campaigns", response_class=HTMLResponse)
def campaign_list(request: Request, db: Session = Depends(get_db), staff=Depends(staff_only)):
    cities = sorted({c for c in db.scalars(select(Customer.city).where(Customer.marketing_opt_in.is_(True))) if c})
    sizes = {"all": len(emails.audience(db, "all"))} | {f"city:{c}": len(emails.audience(db, f"city:{c}")) for c in cities}
    rows = db.scalars(select(Campaign).order_by(Campaign.id.desc())).all()
    return page(request, "admin/campaigns.html", nav="campaigns", rows=rows, cities=cities, sizes=sizes,
                form={}, error="")


@app.post("/admin/campaigns", response_class=HTMLResponse)
def campaign_send(request: Request, subject: str = Form(...), body: str = Form(...), audience: str = Form("all"),
                  db: Session = Depends(get_db), staff=Depends(staff_only)):
    if len(subject.strip()) < 3 or len(body.strip()) < 10:
        return go("/admin/campaigns", "اكتب عنوانًا ونصًا للحملة (10 أحرف على الأقل).")
    if not emails.audience(db, audience):
        return go("/admin/campaigns", "ما فيه عملاء موافقين على العروض في هذه الفئة.")
    c = emails.send_campaign(db, subject, body, audience)
    db.commit()
    return go("/admin/campaigns", f"انرسلت الحملة لـ {c.sent_count} عميل")


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return RedirectResponse("/static/mark.svg")


# ---------- support chat ----------
from . import chat  # noqa: E402
from .models import Conversation, Message  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402


class StartIn(BaseModel):
    tracking_number: str = Field("", max_length=30)


class SayIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)


def msg_json(m: Message) -> dict:
    return {"id": m.id, "role": m.role, "text": m.text, "time": fmt_time(m.created_at)}


def conv_by_token(db: Session, token: str) -> Conversation:
    conv = db.scalar(select(Conversation).where(Conversation.token == token))
    if conv is None:
        raise HTTPException(404, "chat not found")
    return conv


def chat_state(conv: Conversation, after: int = 0) -> dict:
    return {"token": conv.token, "status": conv.status,
            "messages": [msg_json(m) for m in conv.messages if m.id > after]}


@app.post("/api/chat")
def chat_start(body: StartIn, db: Session = Depends(get_db)):
    conv = chat.start(db, body.tracking_number, settings.company_name)
    db.commit()
    return chat_state(conv)


@app.get("/api/chat/{token}")
def chat_poll(token: str, after: int = 0, db: Session = Depends(get_db)):
    return chat_state(conv_by_token(db, token), after)


import time as _time  # noqa: E402
from collections import defaultdict, deque  # noqa: E402

RATE = {"per_minute": 8, "per_chat": 40}
_recent: dict[str, deque] = defaultdict(deque)


def too_fast(key: str) -> bool:
    """At most RATE["per_minute"] messages a minute from one address. Each one costs model calls."""
    q, t = _recent[key], _time.monotonic()
    while q and t - q[0] > 60:
        q.popleft()
    if len(q) >= RATE["per_minute"]:
        return True
    q.append(t)
    return False


@app.post("/api/chat/{token}/messages")
def chat_say(token: str, body: SayIn, request: Request, db: Session = Depends(get_db)):
    conv = conv_by_token(db, token)
    if too_fast(request.client.host if request.client else "?"):
        return JSONResponse({"error": "too many messages"}, status_code=429)
    if sum(m.role == "customer" for m in conv.messages) >= RATE["per_chat"] and conv.status == "ai":
        chat.hand_off(db, conv, "محادثة طويلة مع المساعد")
        db.commit()
    if not body.text.strip():
        raise HTTPException(422, "empty message")
    new = chat.customer_says(db, conv, body.text)
    db.commit()
    return {"status": conv.status, "messages": [msg_json(m) for m in new]}


@app.post("/api/chat/{token}/human")
def chat_human(token: str, db: Session = Depends(get_db)):
    conv = conv_by_token(db, token)
    if conv.status == "ai":
        chat.hand_off(db, conv, "طلب العميل موظف من زر التحويل")
        db.commit()
    return chat_state(conv)


def waiting_count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(Conversation).where(Conversation.status == "waiting")) or 0


@app.get("/admin/inbox", response_class=HTMLResponse)
def inbox(request: Request, show: str = "open", db: Session = Depends(get_db), staff=Depends(staff_only)):
    query = select(Conversation).order_by(Conversation.updated_at.desc())
    if show == "open":
        query = query.where(Conversation.status.in_(["waiting", "human"]))
    elif show == "ai":
        query = query.where(Conversation.status == "ai")
    elif show == "closed":
        query = query.where(Conversation.status == "closed")
    rows = [c for c in db.scalars(query) if len(c.messages) > 1]
    rows.sort(key=lambda c: c.status != "waiting")
    return page(request, "admin/inbox.html", nav="inbox", rows=rows, show=show)


@app.get("/admin/inbox/{conv_id}", response_class=HTMLResponse)
def inbox_chat(request: Request, conv_id: int, db: Session = Depends(get_db), staff=Depends(staff_only)):
    conv = db.get(Conversation, conv_id)
    if conv is None:
        raise HTTPException(404)
    shipment = shipments.find(db, conv.tracking_number) if conv.tracking_number else None
    return page(request, "admin/chat.html", nav="inbox", c=conv, s=shipment)


@app.get("/admin/api/inbox/{conv_id}")
def inbox_poll(conv_id: int, after: int = 0, db: Session = Depends(get_db), staff=Depends(staff_only)):
    conv = db.get(Conversation, conv_id)
    if conv is None:
        raise HTTPException(404)
    return chat_state(conv, after) | {"waiting": waiting_count(db)}


@app.post("/admin/api/inbox/{conv_id}/messages")
def inbox_say(conv_id: int, body: SayIn, db: Session = Depends(get_db), staff=Depends(staff_only)):
    conv = db.get(Conversation, conv_id)
    if conv is None:
        raise HTTPException(404)
    m = chat.staff_says(db, conv, body.text)
    db.commit()
    return msg_json(m)


@app.post("/admin/inbox/{conv_id}/close")
def inbox_close(conv_id: int, db: Session = Depends(get_db), staff=Depends(staff_only)):
    conv = db.get(Conversation, conv_id)
    if conv is None:
        raise HTTPException(404)
    chat.close(db, conv)
    db.commit()
    return go("/admin/inbox", "أُغلقت المحادثة")


@app.get("/admin/api/badges")
def badges(db: Session = Depends(get_db), staff=Depends(staff_only)):
    from .models import AgentAction as _A
    pending = db.scalar(select(func.count()).select_from(_A).where(_A.status == "pending")) or 0
    return {"inbox": waiting_count(db), "agents": pending}


# ---------- operations agent ----------
import json as _json  # noqa: E402
import threading  # noqa: E402

from .agents import operations, writer  # noqa: E402
from .db import SessionLocal  # noqa: E402
from .models import AgentAction  # noqa: E402

scan_state = {"running": False, "made": None, "error": ""}
scan_lock = threading.Lock()


def run_scan(session_factory=None):
    if not scan_lock.acquire(blocking=False):
        return
    scan_state.update(running=True, made=None, error="")
    try:
        with (session_factory or SessionLocal)() as db:
            made = operations.scan(db, limit=10, on_made=lambda a: db.commit())
            db.commit()
            scan_state["made"] = len(made)
    except Exception as exc:  # shown on the page, the next scan tries again
        scan_state["error"] = str(exc)[:200]
    finally:
        scan_state["running"] = False
        scan_lock.release()


def pending_count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(AgentAction).where(AgentAction.status == "pending")) or 0


@app.get("/admin/agents", response_class=HTMLResponse)
def agent_page(request: Request, show: str = "pending", db: Session = Depends(get_db), staff=Depends(staff_only)):
    query = select(AgentAction).order_by(AgentAction.id.desc())
    query = query.where(AgentAction.status == "pending") if show == "pending" else \
        query.where(AgentAction.status != "pending").limit(100)
    rows = []
    for a in db.scalars(query):
        msg = _json.loads(a.customer_message or "{}")
        rows.append((a, msg))
    return page(request, "admin/agents.html", nav="agents", rows=rows, show=show, actions=operations.ACTIONS,
                state=scan_state, candidates=len(operations.candidates(db)))


@app.post("/admin/agents/scan")
def agent_scan(staff=Depends(staff_only)):
    if not scan_state["running"]:
        threading.Thread(target=run_scan, daemon=True).start()
    return go("/admin/agents", "بدأ الفحص. الاقتراحات تظهر هنا خلال دقيقة.")


@app.get("/admin/api/agents/state")
def agent_state(db: Session = Depends(get_db), staff=Depends(staff_only)):
    return scan_state | {"pending": pending_count(db)}


@app.post("/admin/agents/{action_id}/approve")
def agent_approve(action_id: int, subject: str = Form(""), text: str = Form(""), db: Session = Depends(get_db),
                  staff=Depends(staff_only)):
    a = db.get(AgentAction, action_id)
    if a is None or a.status != "pending":
        return go("/admin/agents", "هذا الاقتراح انتهى من قبل.")
    operations.approve(db, a, subject, text)
    db.commit()
    return go("/admin/agents", f"تم: {operations.ACTIONS[a.action]} للشحنة {a.shipment.tracking_number}")


@app.post("/admin/agents/{action_id}/reject")
def agent_reject(action_id: int, db: Session = Depends(get_db), staff=Depends(staff_only)):
    a = db.get(AgentAction, action_id)
    if a is not None and a.status == "pending":
        operations.reject(db, a)
        db.commit()
    return go("/admin/agents", "رفضت الاقتراح، ما انرسل شي للعميل.")


class BriefIn(BaseModel):
    brief: str = Field(..., min_length=5, max_length=600)


@app.post("/admin/api/campaign-draft")
def campaign_draft(body: BriefIn, staff=Depends(staff_only)):
    draft = writer.draft_campaign(body.brief)
    if draft is None:
        return JSONResponse({"error": "ما قدر الكاتب يجهز نص الحين. اكتبه بنفسك أو جرّب بعد شوي."}, status_code=503)
    return draft


def write_status_email(db, s, event):
    first = s.customer.name.split()[0]
    w = writer.write("رسالة تحديث حالة شحنة", {
        "customer_first_name": first, "tracking_number": s.tracking_number, "new_status": statuses.label(event.status),
        "place": event.location, "from": s.origin_city, "to": s.destination_city,
        "expected_delivery": fmt_date(s.expected_delivery, True)})
    return (w["subject"], w["text"]) if w else None


if settings.status_email_writer:
    emails.status_writer = write_status_email
