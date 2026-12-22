"""Staff passwords (PBKDF2) and the signed session cookie."""
import hashlib
import hmac
import secrets

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Staff

ROUNDS = 240_000


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), ROUNDS).hex()
    return f"pbkdf2${ROUNDS}${salt}${digest}"


def check_password(password: str, stored: str) -> bool:
    try:
        _, rounds, salt, digest = stored.split("$")
    except ValueError:
        return False
    test = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(rounds)).hex()
    return hmac.compare_digest(test, digest)


def login(db: Session, email: str, password: str) -> Staff | None:
    staff = db.scalar(select(Staff).where(Staff.email == email.strip().lower()))
    return staff if staff and check_password(password, staff.password_hash) else None


def current_staff(request: Request, db: Session) -> Staff | None:
    staff_id = request.session.get("staff_id")
    return db.get(Staff, staff_id) if staff_id else None
