from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def test_healthz_endpoint():
    res = client.get("/healthz")
    assert res.status_code == 200
    assert res.json()["status"] == "healthy"


def test_list_rooms():
    res = client.get("/api/rooms")
    assert res.status_code == 200
    assert res.json()["total"] >= 3