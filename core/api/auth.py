"""Local gateway authentication. Sessions are opaque and expire; legacy hashes upgrade on login."""
import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
import threading
import time

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from core.config.settings import settings

router = APIRouter(prefix="/api/auth", tags=["auth"])
USER_DB_PATH = settings.ARTIFACTS_DIR / "users.json"
_LOCK = threading.RLock()
_BEARER = HTTPBearer(auto_error=False)
_ITERATIONS = 600_000
_SESSION_TTL = 24 * 60 * 60


class User(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=1024)


def _valid_username(name: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9_-]{1,128}", name)) and name.lower() not in {
        "main", "assistant", "system", "tool"
    }


def _load_users():
    if not USER_DB_PATH.exists():
        return {}
    return json.loads(USER_DB_PATH.read_text(encoding="utf-8"))


def _save_users(users):
    USER_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=USER_DB_PATH.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(users, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, USER_DB_PATH)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def _password_hash(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _ITERATIONS)
    return f"pbkdf2_sha256${_ITERATIONS}${salt.hex()}${digest.hex()}"


def _verify_password(password: str, stored: str) -> bool:
    try:
        if stored.startswith("pbkdf2_sha256$"):
            _, rounds, salt, digest = stored.split("$")
            computed = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(rounds))
            return hmac.compare_digest(computed.hex(), digest)
        # One-time migration of the previous unsalted SHA-256 format.
        return hmac.compare_digest(hashlib.sha256(password.encode()).hexdigest(), stored)
    except (ValueError, TypeError, AttributeError):
        return False


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@router.post("/register")
def register(user: User):
    if not _valid_username(user.username) or len(user.password) < 12:
        raise HTTPException(400, "Invalid username or password (minimum 12 characters)")
    with _LOCK:
        users = _load_users()
        if user.username in users:
            raise HTTPException(400, "Username already exists")
        users[user.username] = {"password": _password_hash(user.password)}
        _save_users(users)
    return {"status": "success", "message": "User registered"}


@router.post("/login")
def login(user: User):
    if not _valid_username(user.username):
        raise HTTPException(401, "Invalid credentials")
    with _LOCK:
        users = _load_users()
        entry = users.get(user.username)
        if not entry or not _verify_password(user.password, entry.get("password", "")):
            raise HTTPException(401, "Invalid credentials")
        if not entry["password"].startswith("pbkdf2_sha256$"):
            entry["password"] = _password_hash(user.password)
        token = secrets.token_urlsafe(32)
        entry["session"] = {"hash": _token_hash(token), "expires": time.time() + _SESSION_TTL}
        _save_users(users)
    return {"status": "success", "token": token, "username": user.username}


def require_user(credentials: HTTPAuthorizationCredentials = Depends(_BEARER)) -> str:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(401, "Authentication required")
    digest = _token_hash(credentials.credentials)
    with _LOCK:
        for username, entry in _load_users().items():
            session = entry.get("session", {})
            if (_valid_username(username) and session.get("expires", 0) > time.time()
                    and hmac.compare_digest(session.get("hash", ""), digest)):
                return username
    raise HTTPException(401, "Invalid or expired session")


def require_owner(requested: str, authenticated: str) -> None:
    if requested != authenticated:
        raise HTTPException(403, "Access denied")


@router.post("/logout")
def logout(username: str = Depends(require_user)):
    with _LOCK:
        users = _load_users()
        users[username].pop("session", None)
        _save_users(users)
    return {"status": "success"}
