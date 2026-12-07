import pytest
from fastapi.testclient import TestClient
from core.api.server import app
from core.api import auth

client = TestClient(app)


@pytest.fixture
def account(tmp_path, monkeypatch):
    monkeypatch.setattr(auth, "USER_DB_PATH", tmp_path / "users.json")
    credentials = {"username": "alice", "password": "test-password-123"}
    assert client.post("/api/auth/register", json=credentials).status_code == 200
    result = client.post("/api/auth/login", json=credentials)
    assert result.status_code == 200
    return {"Authorization": "Bearer " + result.json()["token"]}


def test_health_endpoint():
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "online"


def test_protected_endpoints(account):
    for route in ("/api/memory/stats", "/api/memory/graph", "/api/identity/dna", "/api/evolution/stats"):
        assert client.get(route, params={"userId": "alice"}).status_code == 401
        assert client.get(route, params={"userId": "bob"}, headers=account).status_code == 403
    assert client.post("/api/chat", json={"userId": "bob", "message": "hello"}, headers=account).status_code == 403
    assert client.post("/api/meta/integrate/test", headers=account).status_code == 403
    assert client.get("/media/users.json", headers=account).status_code == 404


def test_random_session_and_logout(account):
    assert client.post("/api/auth/logout", headers=account).status_code == 200
    assert client.get("/api/memory/stats", params={"userId": "alice"}, headers=account).status_code == 401
    stored = auth._load_users()["alice"]["password"]
    assert stored.startswith("pbkdf2_sha256$")
