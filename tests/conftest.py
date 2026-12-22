import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from sqlalchemy import create_engine

from wasel.db import Base, get_db
from wasel import models  # noqa: F401


@pytest.fixture
def engine():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return engine


@pytest.fixture
def db(engine):
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    yield session
    session.close()


@pytest.fixture
def client(engine, db, monkeypatch):
    from wasel import web
    from wasel.auth import hash_password
    from wasel.models import Staff
    monkeypatch.setattr(web, "init_db", lambda: None)
    monkeypatch.setattr(web, "prepare_database", lambda: None)
    Maker = sessionmaker(bind=engine, expire_on_commit=False)

    def override():
        s = Maker()
        try:
            yield s
        finally:
            s.close()
    web.app.dependency_overrides[get_db] = override
    db.add(Staff(name="موظف", email="staff@example.com", password_hash=hash_password("pw-123")))
    db.commit()
    with TestClient(web.app) as c:
        yield c
    web.app.dependency_overrides.clear()


@pytest.fixture
def staff(client):
    r = client.post("/admin/login", data={"email": "staff@example.com", "password": "pw-123"}, follow_redirects=False)
    assert r.status_code == 303
    return client
