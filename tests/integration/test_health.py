"""Health check used by the Docker health check and uptime monitors."""
from fastapi.testclient import TestClient

from src.core.db import get_db
from src.main import app

client = TestClient(app)


def test_health_reports_database():
    response = client.get("/api/v1/health/health")
    assert response.status_code == 200
    assert response.json()["db"].startswith("connected")


def test_health_is_503_when_database_is_down():
    class BrokenSession:
        def execute(self, *args, **kwargs):
            raise ConnectionError("database unreachable")

    app.dependency_overrides[get_db] = lambda: BrokenSession()
    try:
        response = client.get("/api/v1/health/health")
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert response.status_code == 503
    assert response.json()["status"] == "error"
