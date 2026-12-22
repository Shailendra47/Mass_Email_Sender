import os
import threading
import time
from pathlib import Path
from typing import Any

try:
    import certifi
    _TLS_CA = certifi.where()
except Exception:
    _TLS_CA = None

try:
    from pymongo import MongoClient, ReplaceOne
    from pymongo.errors import PyMongoError
    _PYMONGO_AVAILABLE = True
except Exception:
    MongoClient = None
    ReplaceOne = None
    PyMongoError = Exception
    _PYMONGO_AVAILABLE = False

BASE_DIR = Path(__file__).resolve().parent.parent
_MONGO_LOCK = threading.RLock()
_CLIENT = None
_DB = None
_LAST_ERROR: str | None = None
_LAST_ATTEMPT_TS: float = 0.0
_RETRY_COOLDOWN_SECONDS = 60.0
_MIGRATED_COLLECTIONS: set[str] = set()
_COLL_CACHE: dict[str, tuple[float, list[dict]]] = {}
_SINGLETON_CACHE: dict[str, tuple[float, dict]] = {}
_COLL_TTL_SECONDS = 15.0

DB_NAME = "mass_mail_sender"


def _load_env_if_needed():
    if os.environ.get("MONGODB_URI"):
        return
    env_path = BASE_DIR / ".env"
    if not env_path.exists():
        return
    try:
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
    except Exception:
        pass


def get_db(force_retry: bool = False):
    """Return a connected MongoDB Atlas database handle, or None if unavailable."""
    global _CLIENT, _DB, _LAST_ERROR, _LAST_ATTEMPT_TS
    if not _PYMONGO_AVAILABLE:
        _LAST_ERROR = "pymongo is not installed"
        return None

    with _MONGO_LOCK:
        if _DB is not None:
            return _DB

        now = time.time()
        if not force_retry and _LAST_ATTEMPT_TS > 0 and (now - _LAST_ATTEMPT_TS) < _RETRY_COOLDOWN_SECONDS:
            return None
        _LAST_ATTEMPT_TS = now

        _load_env_if_needed()
        uri = (os.environ.get("MONGODB_URI") or "").strip()
        if not uri:
            _LAST_ERROR = "MONGODB_URI is not configured in .env"
            return None

        try:
            kwargs: dict[str, Any] = {
                "serverSelectionTimeoutMS": 5000,
                "connectTimeoutMS": 5000,
                "socketTimeoutMS": 10000,
            }
            if _TLS_CA:
                kwargs["tlsCAFile"] = _TLS_CA
            client = MongoClient(uri, **kwargs)
            client.admin.command("ping")
            _CLIENT = client
            _DB = client[DB_NAME]
            _LAST_ERROR = None
            return _DB
        except Exception as e:
            _LAST_ERROR = str(e)
            _CLIENT = None
            _DB = None
            return None


def get_mongo_status(force_retry: bool = False) -> dict:
    db = get_db(force_retry=force_retry)
    return {
        "connected": db is not None,
        "database": DB_NAME,
        "error": _LAST_ERROR,
    }


def _strip_id(doc: dict) -> dict:
    if "_id" in doc:
        doc = dict(doc)
        doc.pop("_id", None)
    return doc


def load_collection_list(name: str, key_field: str = "id", local_fallback: list[dict] | None = None, sort_desc: str | None = None) -> list[dict] | None:
    """
    Load all documents from a MongoDB Atlas collection (with short TTL cache).
    If the collection is empty and local_fallback has items, seed Atlas once.
    Returns None if MongoDB Atlas is unreachable so caller can use local JSON.
    """
    now = time.time()
    with _MONGO_LOCK:
        cached = _COLL_CACHE.get(name)
        if cached and (now - cached[0]) < _COLL_TTL_SECONDS:
            return [dict(d) for d in cached[1]]

    db = get_db()
    if db is None:
        return None
    try:
        coll = db[name]
        cursor = coll.find({})
        if sort_desc:
            cursor = cursor.sort(sort_desc, -1)
        docs = [_strip_id(d) for d in cursor]
        if not docs and local_fallback and name not in _MIGRATED_COLLECTIONS:
            _MIGRATED_COLLECTIONS.add(name)
            sync_collection_list(name, local_fallback, key_field=key_field)
            return list(local_fallback)
        _MIGRATED_COLLECTIONS.add(name)
        with _MONGO_LOCK:
            _COLL_CACHE[name] = (time.time(), [dict(d) for d in docs])
        return docs
    except Exception as e:
        print(f"[MONGO] Read error ({name}): {e}")
        return None


def sync_collection_list(name: str, items: list[dict], key_field: str = "id") -> bool:
    """Replace/sync a list of dicts into a MongoDB Atlas collection."""
    with _MONGO_LOCK:
        _COLL_CACHE.pop(name, None)
    db = get_db()
    if db is None:
        return False
    try:
        coll = db[name]
        keys = [item.get(key_field) for item in items if item.get(key_field)]
        if keys:
            coll.delete_many({key_field: {"$nin": keys}})
            ops = [
                ReplaceOne({key_field: item[key_field]}, _strip_id(item), upsert=True)
                for item in items if item.get(key_field)
            ]
            if ops:
                coll.bulk_write(ops, ordered=False)
        else:
            coll.delete_many({})
        with _MONGO_LOCK:
            _COLL_CACHE[name] = (time.time(), [_strip_id(d) for d in items])
        return True
    except Exception as e:
        print(f"[MONGO] Write error ({name}): {e}")
        return False


def load_singleton(name: str, doc_id: str, local_fallback: dict | None = None) -> dict | None:
    cache_key = f"{name}:{doc_id}"
    now = time.time()
    cached = _SINGLETON_CACHE.get(cache_key)
    if cached and (now - cached[0]) < _COLL_TTL_SECONDS:
        return dict(cached[1])

    db = get_db()
    if db is None:
        return None
    try:
        coll = db[name]
        doc = coll.find_one({"_id": doc_id})
        if doc:
            cleaned = _strip_id(doc)
            _SINGLETON_CACHE[cache_key] = (now, cleaned)
            return dict(cleaned)
        if local_fallback:
            save_singleton(name, doc_id, local_fallback)
            return dict(local_fallback)
        return None
    except Exception as e:
        print(f"[MONGO] Singleton read error ({name}/{doc_id}): {e}")
        return None


def save_singleton(name: str, doc_id: str, data: dict) -> bool:
    cache_key = f"{name}:{doc_id}"
    db = get_db()
    if db is None:
        return False
    try:
        coll = db[name]
        clean = _strip_id(data)
        clean["_id"] = doc_id
        coll.replace_one({"_id": doc_id}, clean, upsert=True)
        _SINGLETON_CACHE[cache_key] = (time.time(), _strip_id(clean))
        return True
    except Exception as e:
        print(f"[MONGO] Singleton write error ({name}/{doc_id}): {e}")
        return False


def append_sent_log(entry: dict) -> bool:
    db = get_db()
    if db is None:
        return False
    try:
        db["sent_logs"].insert_one(dict(entry))
        return True
    except Exception as e:
        print(f"[MONGO] Log insert error: {e}")
        return False


def upsert_collection_item(name: str, item: dict, key_field: str = "id") -> bool:
    """Upsert a single document by key_field and update _COLL_CACHE in O(1) without rewriting the collection."""
    key_val = item.get(key_field)
    if not key_val:
        return False
    db = get_db()
    if db is None:
        return False
    try:
        clean = _strip_id(item)
        db[name].replace_one({key_field: key_val}, clean, upsert=True)
        with _MONGO_LOCK:
            cached = _COLL_CACHE.get(name)
            if cached:
                docs = [d for d in cached[1] if d.get(key_field) != key_val]
                docs.insert(0, dict(clean))
                _COLL_CACHE[name] = (time.time(), docs)
        return True
    except Exception as e:
        print(f"[MONGO] Upsert error ({name}): {e}")
        return False


def delete_collection_item(name: str, key_val: str, key_field: str = "id") -> bool | None:
    """Delete a single document by key_field in O(1) and evict it from _COLL_CACHE without rewriting other docs."""
    if not key_val:
        return False
    db = get_db()
    if db is None:
        return None
    try:
        res = db[name].delete_one({key_field: key_val})
        with _MONGO_LOCK:
            cached = _COLL_CACHE.get(name)
            if cached:
                docs = [d for d in cached[1] if d.get(key_field) != key_val]
                _COLL_CACHE[name] = (time.time(), docs)
        return res.deleted_count > 0
    except Exception as e:
        print(f"[MONGO] Delete error ({name}): {e}")
        return None


def ensure_indexes() -> None:
    """Create MongoDB indexes for fast lookups, sorting, and pagination."""
    db = get_db()
    if db is None:
        return
    try:
        for coll_name in ("groups", "sessions", "campaigns", "users", "senders", "scheduled_jobs", "email_templates"):
            db[coll_name].create_index("id", unique=False)
        for email_coll in ("bounced_emails", "invalid_emails", "validated_emails", "unsubscribed_emails"):
            db[email_coll].create_index("email", unique=True, sparse=True)
        db["groups"].create_index("created_by")
        db["sessions"].create_index([("created_at", -1)])
        db["sessions"].create_index("created_by")
        db["crm_leads"].create_index("email")
        db["auth_tokens"].create_index("token")
    except Exception as e:
        print(f"[MONGO] Index setup warning: {e}")


def load_email_map(name: str, legacy_doc_id: str, local_fallback: dict | None = None) -> dict[str, dict] | None:
    """
    Load per-email documents from MongoDB Atlas as {email: doc}.
    Automatically migrates legacy singleton dict documents (e.g. suppressed_list)
    into individual indexed per-email documents on first read.
    """
    now = time.time()
    with _MONGO_LOCK:
        cached = _COLL_CACHE.get(name)
        if cached and (now - cached[0]) < _COLL_TTL_SECONDS:
            return {str(d["email"]).strip().lower(): dict(d) for d in cached[1] if d.get("email")}

    db = get_db()
    if db is None:
        return None
    try:
        coll = db[name]
        docs = [_strip_id(d) for d in coll.find({"email": {"$exists": True}})]
        if not docs and name not in _MIGRATED_COLLECTIONS:
            legacy = coll.find_one({"_id": legacy_doc_id})
            seed_map: dict[str, dict] = {}
            if legacy:
                legacy_clean = _strip_id(legacy)
                for k, v in legacy_clean.items():
                    if isinstance(v, dict) and (v.get("email") or "@" in str(k)):
                        em = str(v.get("email") or k).strip().lower()
                        rec = dict(v)
                        rec["email"] = em
                        seed_map[em] = rec
                if seed_map:
                    upsert_email_records(name, list(seed_map.values()))
                coll.delete_one({"_id": legacy_doc_id})
                _MIGRATED_COLLECTIONS.add(name)
                return seed_map
            if local_fallback:
                seed_list = []
                for k, v in local_fallback.items():
                    if isinstance(v, dict) and (v.get("email") or "@" in str(k)):
                        em = str(v.get("email") or k).strip().lower()
                        rec = dict(v)
                        rec["email"] = em
                        seed_list.append(rec)
                        seed_map[em] = rec
                if seed_list:
                    upsert_email_records(name, seed_list)
                _MIGRATED_COLLECTIONS.add(name)
                return seed_map

        _MIGRATED_COLLECTIONS.add(name)
        result = {str(d["email"]).strip().lower(): d for d in docs if d.get("email")}
        with _MONGO_LOCK:
            _COLL_CACHE[name] = (time.time(), [dict(d) for d in result.values()])
        return result
    except Exception as e:
        print(f"[MONGO] Email map read error ({name}): {e}")
        return None


def upsert_email_records(name: str, records: list[dict]) -> bool:
    """Bulk upsert per-email documents in O(K) without rewriting the whole collection."""
    if not records:
        return True
    db = get_db()
    if db is None:
        return False
    try:
        coll = db[name]
        ops = []
        cleaned_list = []
        for rec in records:
            em = str(rec.get("email") or "").strip().lower()
            if not em:
                continue
            clean = _strip_id(rec)
            clean["email"] = em
            cleaned_list.append(clean)
            ops.append(ReplaceOne({"email": em}, clean, upsert=True))
        if ops:
            coll.bulk_write(ops, ordered=False)
        with _MONGO_LOCK:
            cached = _COLL_CACHE.get(name)
            if cached:
                by_email = {str(d.get("email")).strip().lower(): dict(d) for d in cached[1] if d.get("email")}
                for c in cleaned_list:
                    by_email[c["email"]] = dict(c)
                _COLL_CACHE[name] = (time.time(), list(by_email.values()))
        return True
    except Exception as e:
        print(f"[MONGO] Email map upsert error ({name}): {e}")
        return False


def delete_email_records(name: str, email: str | None = None, owner: str | None = None) -> bool:
    """Delete one email record or clear records (optionally scoped by owner)."""
    db = get_db()
    if db is None:
        return False
    try:
        coll = db[name]
        if email is not None:
            clean = email.strip().lower()
            q: dict[str, Any] = {"email": clean}
            if owner:
                q["created_by"] = {"$regex": f"^{owner.strip()}$", "$options": "i"}
            coll.delete_one(q)
        elif owner:
            coll.delete_many({"created_by": {"$regex": f"^{owner.strip()}$", "$options": "i"}})
        else:
            coll.delete_many({"email": {"$exists": True}})
        with _MONGO_LOCK:
            _COLL_CACHE.pop(name, None)
        return True
    except Exception as e:
        print(f"[MONGO] Email map delete error ({name}): {e}")
        return False
