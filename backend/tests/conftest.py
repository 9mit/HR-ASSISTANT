import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

# Ensure backend package root is importable
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from talentlens import api as api_module  # noqa: E402
from talentlens.database import Base, get_db  # noqa: E402


@pytest.fixture()
def isolated_env(tmp_path, monkeypatch):
    """Provide an isolated SQLite DB and temporary uploads directory per test."""
    db_path = tmp_path / "test_talentlens.db"
    test_engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    Base.metadata.create_all(bind=test_engine)

    uploads_path = tmp_path / "uploads"
    uploads_path.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(api_module, "uploads_dir", uploads_path)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    api_module.app.dependency_overrides[get_db] = override_get_db
    try:
        yield {
            "engine": test_engine,
            "SessionLocal": TestingSessionLocal,
            "uploads_dir": uploads_path,
        }
    finally:
        api_module.app.dependency_overrides.clear()
        test_engine.dispose()


@pytest.fixture()
def client(isolated_env):
    with TestClient(api_module.app, raise_server_exceptions=True) as test_client:
        yield test_client
