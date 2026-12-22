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
from .models import AgentAction, Customer, PickupPoint, Shipment, now
from .ui import fmt_date, fmt_time, templates

HERE = Path(__file__).parent
from contextlib import asynccontextmanager


def check_settings():
    """Refuse to run on a public address with the example secrets."""
    if not settings.production:
        return
    weak = [name for name, value, bad in (("SECRET_KEY", settings.secret_key, ("dev-secret", "change-me")),
                                          ("ADMIN_PASSWORD", settings.admin_password, ("change-me",)))
            if value in bad or len(value) < 12]
    if weak:
        raise RuntimeError(f"Set a strong {' and '.join(weak)} before running on {settings.site_url}")


def prepare_database():
    """Create the tables, the first staff account, and (for a demo) the sample data."""
    from .auth import hash_password
    from .db import SessionLocal as _S
    from .models import Staff
    init_db()
    if settings.seed_demo:
        with _S() as db:
            empty = db.scalar(select(func.count()).select_from(Staff)) == 0
        if empty:
            from .seed import seed
            seed()
    with _S() as db:
        if not db.scalar(select(Staff.id).where(Staff.email == settings.admin_email.lower())):
            db.add(Staff(name="مدير النظام", email=settings.admin_email.lower(),
                         password_hash=hash_password(settings.admin_password)))
        if settings.demo_mode and not db.scalar(select(Staff.id).where(Staff.email == DEMO_EMAIL)):
            import secrets as _secrets
            db.add(Staff(name="زائر تجريبي", email=DEMO_EMAIL, password_hash=hash_password(_secrets.token_urlsafe(24))))
        db.commit()


DEMO_EMAIL = "demo@wasel.local"


@asynccontextmanager
async def lifespan(app):
    import asyncio
    check_settings()
    prepare_database()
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
app.add_middleware(SessionMiddleware, secret_key=settings.secret_key, same_site="lax", max_age=60 * 60 * 12,
                   https_only=settings.production)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    if settings.production:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    return response


@app.get("/healthz", include_in_schema=False)
def healthz():
    return {"ok": True}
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
                events=list(reversed(shipment.events)), **track_context(request, db, shipment))


# ---------- staff ----------

@app.get("/admin/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "/admin"):
    return page(request, "admin/login.html", next=next, error="")


_login_tries: dict = {}


def login_blocked(ip: str) -> bool:
    """At most 10 wrong passwords in 10 minutes from one address."""
    import time as _t
    now_s = _t.monotonic()
    tries = [t for t in _login_tries.get(ip, []) if now_s - t < 600]
    _login_tries[ip] = tries
    return len(tries) >= 10


@app.post("/admin/login", response_class=HTMLResponse)
def login(request: Request, email: str = Form(...), password: str = Form(...), next: str = Form("/admin"),
          db: Session = Depends(get_db)):
    import time as _t
    ip = request.client.host if request.client else "?"
    if login_blocked(ip):
        return page(request, "admin/login.html", next=next, error="محاولات كثيرة. جرّب بعد 10 دقائق.")
    staff = auth.login(db, email, password)
    if staff is None:
        _login_tries.setdefault(ip, []).append(_t.monotonic())
    if staff is None:
        return page(request, "admin/login.html", next=next, error="البريد أو كلمة المرور غير صحيحة.")
    request.session["staff_id"] = staff.id
    return go(next if next.startswith("/admin") else "/admin")


@app.post("/admin/demo")
def demo_login(request: Request, db: Session = Depends(get_db)):
    from .models import Staff
    staff = db.scalar(select(Staff).where(Staff.email == DEMO_EMAIL)) if settings.demo_mode else None
    if staff is None:
        raise HTTPException(404)
    request.session["staff_id"] = staff.id
    return go("/admin", "أهلًا! هذي نسخة تجريبية: البيانات وهمية، والبريد ما ينرسل فعلًا، يبقى في صفحة «البريد المرسل».")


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
    from .models import DeliveryChange, PickupPoint
    return page(request, "admin/shipment.html", nav="shipments", s=s, late=shipments.is_late(s),
                events=list(reversed(s.events)), next_steps=statuses.NEXT[s.status], extra=detail_extra(db, s),
                points=db.scalars(select(PickupPoint).where(PickupPoint.city == s.destination_city)).all(),
                current=options_current(s),
                changes=db.scalars(select(DeliveryChange).where(DeliveryChange.shipment_id == s.id)
                                   .order_by(DeliveryChange.id.desc())).all())


def options_current(s):
    from . import options
    return options.current(s)


detail_extra_parts = []  # later modules add panels to the shipment page


def detail_extra(db, s):
    return [part(db, s) for part in detail_extra_parts]


@app.post("/admin/shipments/{number}/status")
def change_status(number: str, status: str = Form(...), location: str = Form(""), note: str = Form(""),
                  pin: str = Form(""), point_id: str = Form(""), db: Session = Depends(get_db), staff=Depends(staff_only)):
    s = shipments.find(db, number)
    if s is None:
        raise HTTPException(404)
    try:
        if status == "delivered":
            shipments.hand_over(db, s, pin, note, location)
        else:
            if status == "at_pickup_point":
                if point_id.isdigit():
                    p = db.get(PickupPoint, int(point_id))
                    if p is None or p.city != s.destination_city:
                        raise shipments.StatusError("اختر نقطة استلام في مدينة الوصول.")
                    s.pickup_point_id = p.id
                    db.flush()
                    db.refresh(s)
                if s.pickup_point is None:
                    raise shipments.StatusError("اختر نقطة الاستلام.")
                location = location or s.pickup_point.name
            shipments.update_status(db, s, status, location or s.destination_city, note)
    except shipments.StatusError as exc:
        msg = str(exc) if not str(exc).startswith("A shipment") and not str(exc).startswith("Unknown") \
            else "لا يمكن نقل الشحنة لهذه الحالة من حالتها الحالية."
        return go(f"/admin/shipments/{s.tracking_number}", msg)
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
    from .models import Booking as _B
    new_bookings = db.scalar(select(func.count()).select_from(_B).where(_B.status == "new")) or 0
    follow = db.scalar(select(func.count()).select_from(Shipment).where(Shipment.rating_follow_up.is_(True))) or 0
    return {"inbox": waiting_count(db), "agents": pending, "bookings": new_bookings, "ratings": follow}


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


# ---------- delivery options, ratings and bookings ----------
from datetime import date as _date  # noqa: E402

from fastapi import BackgroundTasks  # noqa: E402

from . import options, pricing  # noqa: E402
from .agents import feedback  # noqa: E402
from .models import Booking, DeliveryChange, PickupPoint  # noqa: E402


def verified_for(request: Request, number: str) -> bool:
    return number in request.session.get("verified", [])


def track_context(request: Request, db: Session, s: Shipment) -> dict:
    days = options.open_days(s) if not options.why_not(s) else []
    return {
        "verified": verified_for(request, s.tracking_number), "why_not": options.why_not(s),
        "current": options.current(s), "days": [(d.isoformat(), options.day_label(d), options.slots_for(d)) for d in days],
        "points": options.points(db, s.destination_city),
        "changes": db.scalars(select(DeliveryChange).where(DeliveryChange.shipment_id == s.id)
                              .order_by(DeliveryChange.id.desc())).all(),
        "show_pin": s.status in ("out_for_delivery", "at_pickup_point"),
    }


@app.post("/track/{number}/verify")
def track_verify(request: Request, number: str, last4: str = Form(""), db: Session = Depends(get_db)):
    s = shipments.find(db, number)
    if s is None:
        raise HTTPException(404)
    if options.locked(s):
        return go(f"/track/{s.tracking_number}", "حاولت كثير. جرّب بعد ساعة أو كلّم المساعد.") 
    if not options.verify(s, last4):
        return go(f"/track/{s.tracking_number}", "الأرقام ما تطابق جوال المستلم.")
    request.session["verified"] = (request.session.get("verified", []) + [s.tracking_number])[-10:]
    return RedirectResponse(f"/track/{s.tracking_number}#options", status_code=303)


@app.post("/track/{number}/change")
def track_change(request: Request, number: str, kind: str = Form(...), day: str = Form(""), slot: str = Form(""),
                 address: str = Form(""), point_id: str = Form(""), db: Session = Depends(get_db)):
    s = shipments.find(db, number)
    if s is None:
        raise HTTPException(404)
    if not verified_for(request, s.tracking_number):
        return go(f"/track/{s.tracking_number}", "أكّد إن الشحنة لك أول.")
    try:
        row = options.apply(db, s, {"kind": kind, "day": day, "slot": slot, "address": address,
                                    "point_id": int(point_id) if point_id.isdigit() else None}, "page")
    except options.OptionError as exc:
        return go(f"/track/{s.tracking_number}", str(exc))
    db.commit()
    return go(f"/track/{s.tracking_number}", f"تم: {row.summary}")


def review_rating(shipment_id: int, session_factory=None):
    with (session_factory or SessionLocal)() as db:
        s = db.get(Shipment, shipment_id)
        if s is None or s.rating is None or s.rating_tag:
            return
        try:
            r = feedback.review(s.rating, s.rating_comment, {
                "late": bool(s.delivered_at and s.delivered_at > s.expected_delivery),
                "proof": s.proof, "from": s.origin_city, "to": s.destination_city})
        except llm_errors:
            return
        s.rating_tag, s.rating_summary, s.rating_follow_up = r["tag"], r["summary"], r["follow_up"]
        db.commit()


from .agents import llm as _llm  # noqa: E402
llm_errors = (_llm.LLMUnavailable,)


@app.post("/track/{number}/rate")
def track_rate(number: str, background: BackgroundTasks, stars: int = Form(...), comment: str = Form(""),
               db: Session = Depends(get_db)):
    s = shipments.find(db, number)
    if s is None:
        raise HTTPException(404)
    if s.status != "delivered" or s.rating is not None or not 1 <= stars <= 5:
        return go(f"/track/{s.tracking_number}", "التقييم متاح مرة وحدة بعد التسليم.")
    s.rating, s.rating_comment, s.rated_at = stars, comment.strip()[:1000], now()
    db.commit()
    if stars <= 3 or s.rating_comment:
        background.add_task(review_rating, s.id)
    return go(f"/track/{s.tracking_number}", "شكرًا على تقييمك!")


# public: price and booking

@app.get("/ship", response_class=HTMLResponse)
def ship_page(request: Request, origin: str = "", destination: str = "", weight: str = "", cod: str = ""):
    q, error = None, ""
    if origin or destination or weight:
        try:
            q = pricing.quote(origin, destination, float(weight or 0), bool(cod))
        except (pricing.QuoteError, ValueError) as exc:
            error = str(exc) if isinstance(exc, pricing.QuoteError) else "اكتب الوزن بالأرقام."
    return page(request, "ship.html", cities=pricing.CITIES, q=q, error=error, form=dict(
        origin=origin, destination=destination, weight=weight, cod=cod))


class QuoteIn(BaseModel):
    origin: str = Field(..., max_length=80)
    destination: str = Field(..., max_length=80)
    weight_kg: float
    cod: bool = False


@app.post("/api/quote")
def api_quote(body: QuoteIn):
    try:
        q = pricing.quote(body.origin, body.destination, body.weight_kg, body.cod)
    except pricing.QuoteError as exc:
        return JSONResponse({"error": str(exc)}, status_code=422)
    q.pop("days_range")
    return q


def valid_email(e: str) -> bool:
    return "@" in e and "." in e.split("@")[-1] and len(e) <= 200


def valid_phone(p: str) -> bool:
    digits = "".join(ch for ch in p if ch.isdigit())
    return 9 <= len(digits) <= 14


@app.post("/ship", response_class=HTMLResponse)
def ship_book(request: Request, sender_name: str = Form(...), sender_email: str = Form(...), sender_phone: str = Form(...),
              pickup_address: str = Form(...), origin: str = Form(...), receiver_name: str = Form(...),
              receiver_email: str = Form(...), receiver_phone: str = Form(...), receiver_address: str = Form(...),
              destination: str = Form(...), description: str = Form(""), weight: str = Form(...),
              cod_amount: str = Form(""), db: Session = Depends(get_db)):
    form = dict(sender_name=sender_name, sender_email=sender_email, sender_phone=sender_phone,
                pickup_address=pickup_address, origin=origin, receiver_name=receiver_name, receiver_email=receiver_email,
                receiver_phone=receiver_phone, receiver_address=receiver_address, destination=destination,
                description=description, weight=weight, cod_amount=cod_amount)
    error = ""
    try:
        cod_value = float(cod_amount or 0)
        q = pricing.quote(origin, destination, float(weight), cod_value > 0)
    except (pricing.QuoteError, ValueError) as exc:
        q, cod_value = None, 0
        error = str(exc) if isinstance(exc, pricing.QuoteError) else "اكتب الوزن والمبلغ بالأرقام."
    if not error and (origin not in pricing.CITIES or destination not in pricing.CITIES):
        error = "اختر المدن من القائمة."
    if not error and not (valid_email(sender_email) and valid_email(receiver_email)):
        error = "اكتب بريد صحيح للمرسل وللمستلم. نرسل عليه رقم التتبّع والتحديثات."
    if not error and not (valid_phone(sender_phone) and valid_phone(receiver_phone)):
        error = "اكتب رقم جوال صحيح للمرسل وللمستلم."
    if not error and (len(pickup_address.strip()) < 10 or len(receiver_address.strip()) < 10):
        error = "اكتب العناوين كاملة: الحي والشارع ورقم المبنى."
    if not error and not 0 <= cod_value <= 10000:
        error = "مبلغ الدفع عند الاستلام بين 0 و10000 ريال."
    if not error and min(len(sender_name.strip()), len(receiver_name.strip())) < 2:
        error = "اكتب اسم المرسل والمستلم."
    if error:
        return page(request, "ship.html", cities=pricing.CITIES, q=None, error=error, form=form, booking_error=True)
    b = Booking(sender_name=sender_name.strip()[:120], sender_email=sender_email.strip().lower()[:200],
                sender_phone=sender_phone.strip()[:30], pickup_address=pickup_address.strip()[:300], origin_city=origin,
                receiver_name=receiver_name.strip()[:120], receiver_email=receiver_email.strip().lower()[:200],
                receiver_phone=receiver_phone.strip()[:30], receiver_address=receiver_address.strip()[:300],
                destination_city=destination, description=description.strip()[:200], weight_kg=float(weight),
                cod_amount=cod_value, price=q["price"])
    db.add(b)
    db.flush()
    emails.booking_received(db, b)
    db.commit()
    return page(request, "ship_done.html", b=b, q=q)


# staff: bookings, today's deliveries, ratings, labels

@app.get("/admin/bookings", response_class=HTMLResponse)
def booking_list(request: Request, show: str = "new", db: Session = Depends(get_db), staff=Depends(staff_only)):
    query = select(Booking).order_by(Booking.id.desc())
    query = query.where(Booking.status == "new") if show == "new" else query.where(Booking.status != "new").limit(100)
    return page(request, "admin/bookings.html", nav="bookings", rows=db.scalars(query).all(), show=show)


@app.post("/admin/bookings/{booking_id}/accept")
def booking_accept(booking_id: int, db: Session = Depends(get_db), staff=Depends(staff_only)):
    b = db.get(Booking, booking_id)
    if b is None or b.status != "new":
        return go("/admin/bookings", "هذا الطلب انتهى من قبل.")
    customer = shipments.get_or_create_customer(db, b.receiver_name, b.receiver_email, b.receiver_phone,
                                                b.destination_city)
    if not customer.phone:
        customer.phone = b.receiver_phone
    low, high = pricing.days(b.origin_city, b.destination_city)
    s = shipments.create(db, customer, b.origin_city, b.destination_city, b.description, b.weight_kg, days=high)
    s.address, s.cod_amount = b.receiver_address, b.cod_amount
    b.status, b.shipment = "accepted", s
    db.flush()
    emails.on_status_change(db, s, s.events[0])
    emails.booking_accepted(db, b, s)
    db.commit()
    return go("/admin/bookings", f"قبلت الطلب. رقم التتبّع {s.tracking_number}")


@app.post("/admin/bookings/{booking_id}/reject")
def booking_reject(booking_id: int, db: Session = Depends(get_db), staff=Depends(staff_only)):
    b = db.get(Booking, booking_id)
    if b is not None and b.status == "new":
        b.status = "rejected"
        db.commit()
    return go("/admin/bookings", "رفضت الطلب.")


@app.get("/admin/deliveries", response_class=HTMLResponse)
def deliveries(request: Request, city: str = "", db: Session = Depends(get_db), staff=Depends(staff_only)):
    query = select(Shipment).where(Shipment.status.in_(["out_for_delivery", "at_pickup_point"]))
    if city:
        query = query.where(Shipment.destination_city == city)
    rows = sorted(db.scalars(query).all(), key=lambda s: (s.destination_city, s.status, s.delivery_slot or "z"))
    cities = sorted({c for c in db.scalars(select(Shipment.destination_city).where(
        Shipment.status.in_(["out_for_delivery", "at_pickup_point"])))})
    return page(request, "admin/deliveries.html", nav="deliveries", rows=rows, cities=cities, city=city,
                current=options.current)


@app.post("/admin/shipments/{number}/deliver")
def deliver_shipment(number: str, pin: str = Form(""), note: str = Form(""), back: str = Form(""),
                     db: Session = Depends(get_db), staff=Depends(staff_only)):
    s = shipments.find(db, number)
    if s is None:
        raise HTTPException(404)
    target = back if back.startswith("/admin") else f"/admin/shipments/{s.tracking_number}"
    try:
        shipments.hand_over(db, s, pin, note)
    except shipments.StatusError as exc:
        return go(target, f"{s.tracking_number}: {exc}")
    db.commit()
    return go(target, f"تم تسليم {s.tracking_number}")


@app.get("/admin/ratings", response_class=HTMLResponse)
def ratings(request: Request, show: str = "follow", db: Session = Depends(get_db), staff=Depends(staff_only)):
    rated = db.scalars(select(Shipment).where(Shipment.rating.is_not(None)).order_by(Shipment.rated_at.desc())).all()
    rows = [s for s in rated if s.rating_follow_up] if show == "follow" else rated
    unread = sum(1 for s in rated if not s.rating_tag and (s.rating <= 3 or s.rating_comment))
    avg = round(sum(s.rating for s in rated) / len(rated), 1) if rated else None
    tags = Counter(s.rating_tag for s in rated if s.rating_tag)
    return page(request, "admin/ratings.html", nav="ratings", rows=rows, show=show, avg=avg, n=len(rated),
                unread=unread, tags=tags, TAGS=feedback.TAGS)


@app.post("/admin/ratings/review")
def ratings_review(background: BackgroundTasks, db: Session = Depends(get_db), staff=Depends(staff_only)):
    ids = [s.id for s in db.scalars(select(Shipment).where(Shipment.rating.is_not(None), Shipment.rating_tag == ""))
           if s.rating <= 3 or s.rating_comment][:20]
    for i in ids:
        background.add_task(review_rating, i)
    return go("/admin/ratings", f"الوكيل يقرأ {len(ids)} تقييم. حدّث الصفحة بعد دقيقة.")


@app.post("/admin/ratings/{number}/done")
def rating_done(number: str, db: Session = Depends(get_db), staff=Depends(staff_only)):
    s = shipments.find(db, number)
    if s is not None:
        s.rating_follow_up = False
        db.commit()
    return go("/admin/ratings", "تمت المتابعة.")


@app.get("/admin/shipments/{number}/label", response_class=HTMLResponse)
def shipment_label(request: Request, number: str, db: Session = Depends(get_db), staff=Depends(staff_only)):
    s = shipments.find(db, number)
    if s is None:
        raise HTTPException(404)
    return page(request, "admin/label.html", s=s, current=options.current(s))
