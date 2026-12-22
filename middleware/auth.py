"""Authentication, Session Token TTL (MongoDB-backed), Role Guards & Login Rate Limiting."""
import json
import re
import tempfile
import threading
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional

from fastapi import Header, HTTPException, Request

from databases import mongo_store
from databases.data_manager import now_text

TOKEN_TTL_SECONDS = 7 * 24 * 3600
_TEMP_TOKEN_DIR = Path(tempfile.gettempdir()) / "massmailsender_tokens"
TOKENS_FILE = _TEMP_TOKEN_DIR / "active_tokens.json"
TOKEN_USERS_FILE = _TEMP_TOKEN_DIR / "token_users.json"
TOKEN_EXPIRY_FILE = _TEMP_TOKEN_DIR / "token_expiry.json"
_AUTH_TTL_INDEX_READY = False


def _load_json_safe(path: Path, default):
    try:
        if path.exists():
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return default


def _load_active_tokens() -> set:
    data = _load_json_safe(TOKENS_FILE, [])
    return set(data) if isinstance(data, list) else set()


def _load_token_users() -> dict[str, dict]:
    data = _load_json_safe(TOKEN_USERS_FILE, {})
    return data if isinstance(data, dict) else {}


def _load_token_expiry() -> dict[str, float]:
    data = _load_json_safe(TOKEN_EXPIRY_FILE, {})
    return {k: float(v) for k, v in data.items()} if isinstance(data, dict) else {}


def _save_active_tokens():
    try:
        TOKENS_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(TOKENS_FILE, "w", encoding="utf-8") as f:
            json.dump(list(ACTIVE_TOKENS), f)
        with open(TOKEN_USERS_FILE, "w", encoding="utf-8") as f:
            json.dump(TOKEN_USERS, f)
        with open(TOKEN_EXPIRY_FILE, "w", encoding="utf-8") as f:
            json.dump(TOKEN_EXPIRY, f)
    except Exception:
        pass


ACTIVE_TOKENS = _load_active_tokens()
TOKEN_USERS: dict[str, dict] = _load_token_users()
TOKEN_EXPIRY: dict[str, float] = _load_token_expiry()
_TOKEN_LOCK = threading.RLock()
_MISSING_TOKEN_CACHE: dict[str, float] = {}


def _ensure_auth_ttl_index(db):
    global _AUTH_TTL_INDEX_READY
    if _AUTH_TTL_INDEX_READY or db is None:
        return
    try:
        db["auth_tokens"].create_index("expires_at", expireAfterSeconds=0)
        _AUTH_TTL_INDEX_READY = True
    except Exception:
        pass


def _revoke_user_tokens(username: str):
    """Invalidate all existing sessions for a user so credentials cannot stay open on two devices."""
    uname_l = (username or "").strip().lower()
    if not uname_l:
        return
    with _TOKEN_LOCK:
        stale_tokens = [
            tok for tok, u in TOKEN_USERS.items()
            if ((u or {}).get("username") or "").strip().lower() == uname_l
        ]
        for tok in stale_tokens:
            ACTIVE_TOKENS.discard(tok)
            TOKEN_USERS.pop(tok, None)
            TOKEN_EXPIRY.pop(tok, None)
            _MISSING_TOKEN_CACHE[tok] = time.time() + 60
        if stale_tokens:
            _save_active_tokens()
    db = mongo_store.get_db()
    if db is not None:
        try:
            db["auth_tokens"].delete_many({"username_lower": uname_l})
            # Also clean any legacy docs saved before username_lower field was added
            db["auth_tokens"].delete_many({"user.username": {"$regex": f"^{re.escape(uname_l)}$", "$options": "i"}})
        except Exception:
            pass


def _register_token(token: str, user: dict):
    uname_l = ((user or {}).get("username") or "").strip().lower()
    if uname_l:
        _revoke_user_tokens(uname_l)
    exp_ts = time.time() + TOKEN_TTL_SECONDS
    with _TOKEN_LOCK:
        ACTIVE_TOKENS.add(token)
        TOKEN_USERS[token] = user
        TOKEN_EXPIRY[token] = exp_ts
        _MISSING_TOKEN_CACHE.pop(token, None)
        _save_active_tokens()
    db = mongo_store.get_db()
    if db is not None:
        try:
            _ensure_auth_ttl_index(db)
            exp_dt = datetime.now(timezone.utc) + timedelta(seconds=TOKEN_TTL_SECONDS)
            db["auth_tokens"].replace_one(
                {"_id": token},
                {
                    "_id": token,
                    "token": token,
                    "username_lower": uname_l,
                    "user": user,
                    "expires_at": exp_dt,
                    "created_at": now_text(),
                },
                upsert=True,
            )
        except Exception:
            pass


def _revoke_token(token: str):
    with _TOKEN_LOCK:
        ACTIVE_TOKENS.discard(token)
        TOKEN_USERS.pop(token, None)
        TOKEN_EXPIRY.pop(token, None)
        _MISSING_TOKEN_CACHE.pop(token, None)
        _save_active_tokens()
    db = mongo_store.get_db()
    if db is not None:
        try:
            db["auth_tokens"].delete_one({"_id": token})
        except Exception:
            pass


def _is_token_valid(token: str) -> bool:
    if not token:
        return False
    now_ts = time.time()
    with _TOKEN_LOCK:
        if token in ACTIVE_TOKENS:
            exp_ts = TOKEN_EXPIRY.get(token)
            if exp_ts is not None and exp_ts <= now_ts:
                _revoke_token(token)
                return False
            return True
        miss_until = _MISSING_TOKEN_CACHE.get(token)
        if miss_until and miss_until > now_ts:
            return False
    db = mongo_store.get_db()
    if db is not None:
        try:
            doc = db["auth_tokens"].find_one({"_id": token})
            if doc:
                exp_dt = doc.get("expires_at")
                if isinstance(exp_dt, datetime):
                    if exp_dt.tzinfo is None:
                        exp_dt = exp_dt.replace(tzinfo=timezone.utc)
                    if exp_dt <= datetime.now(timezone.utc):
                        db["auth_tokens"].delete_one({"_id": token})
                        return False
                    exp_ts = exp_dt.timestamp()
                else:
                    exp_ts = now_ts + TOKEN_TTL_SECONDS
                with _TOKEN_LOCK:
                    ACTIVE_TOKENS.add(token)
                    if isinstance(doc.get("user"), dict):
                        TOKEN_USERS[token] = doc["user"]
                    TOKEN_EXPIRY[token] = exp_ts
                return True
            with _TOKEN_LOCK:
                _MISSING_TOKEN_CACHE[token] = now_ts + 30.0
        except Exception:
            pass
    return False


def _get_username_from_auth(authorization: Optional[str]) -> str:
    if authorization and authorization.startswith("Bearer "):
        tok = authorization.split("Bearer ")[1].strip()
        u = TOKEN_USERS.get(tok)
        if u and u.get("username"):
            return u["username"]
    return "Admin"


def _is_admin_user_dict(u: dict | None) -> bool:
    if not u:
        return False
    uname_l = (u.get("username") or "").strip().lower()
    role_l = (u.get("role") or "").strip().lower()
    return uname_l == "admin" or role_l in ("admin", "administrator")


def _is_admin_auth(authorization: Optional[str]) -> bool:
    if authorization and authorization.startswith("Bearer "):
        tok = authorization.split("Bearer ")[1].strip()
        u = TOKEN_USERS.get(tok)
        return _is_admin_user_dict(u)
    return False


def verify_master_admin(authorization: Optional[str] = Header(None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Unauthorized: Please log in as Admin.")
    token = authorization.split("Bearer ")[1].strip()
    if not _is_token_valid(token):
        raise HTTPException(status_code=401, detail="Session expired or invalid. Please log in again.")
    user = TOKEN_USERS.get(token)
    if user and not _is_admin_user_dict(user):
        raise HTTPException(status_code=403, detail="Forbidden: Admin credentials required.")
    return True


def verify_user(authorization: Optional[str] = Header(None)):
    """Verify that the caller has a valid, non-expired Bearer session token."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Unauthorized: Please log in.")
    token = authorization.split("Bearer ", 1)[1].strip()
    if not _is_token_valid(token):
        raise HTTPException(status_code=401, detail="Session expired or invalid. Please log in again.")
    return True


verify_admin = verify_user

# Sliding-window login rate limiter
_LOGIN_RATE_LOCK = threading.Lock()
_LOGIN_FAILURES: dict[str, list[float]] = {}
_LOGIN_MAX_ATTEMPTS = 10
_LOGIN_WINDOW_SECONDS = 300


def _login_rate_key(request: Request, username: str) -> str:
    ip = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip() or (request.client.host if request.client else "unknown")
    return f"{ip}::{(username or '').strip().lower()}"


def _is_login_rate_limited(key: str) -> bool:
    cutoff = time.time() - _LOGIN_WINDOW_SECONDS
    with _LOGIN_RATE_LOCK:
        hits = [t for t in _LOGIN_FAILURES.get(key, []) if t > cutoff]
        if hits:
            _LOGIN_FAILURES[key] = hits
        else:
            _LOGIN_FAILURES.pop(key, None)
        return len(hits) >= _LOGIN_MAX_ATTEMPTS


def _record_login_failure(key: str):
    now = time.time()
    cutoff = now - _LOGIN_WINDOW_SECONDS
    with _LOGIN_RATE_LOCK:
        hits = [t for t in _LOGIN_FAILURES.get(key, []) if t > cutoff]
        hits.append(now)
        _LOGIN_FAILURES[key] = hits


def _clear_login_failures(key: str):
    with _LOGIN_RATE_LOCK:
        _LOGIN_FAILURES.pop(key, None)
