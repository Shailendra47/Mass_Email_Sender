import base64
import csv
import hashlib
import hmac
import json
import os
import re
import threading
import uuid
from datetime import datetime, date
from pathlib import Path
from typing import Any

import mongo_store

_DATA_LOCK = threading.RLock()
_JSON_CACHE: dict[Path, tuple[int, object]] = {}
_DAILY_COUNTS_CACHE: tuple[str, dict[str, int]] | None = None
_CONTACTS_CACHE: tuple[int, list[dict]] | None = None


def _get_encryption_key() -> bytes:
    raw = (
        os.environ.get("SENDER_ENCRYPTION_KEY")
        or os.environ.get("UNSUB_SECRET")
        or os.environ.get("ADMIN_PASSWORD")
        or "profilent-default-secret-key"
    ).strip()
    return hashlib.sha256(raw.encode("utf-8")).digest()


def encrypt_secret(plain: str) -> str:
    """Encrypt a sensitive string (e.g. SMTP password) at rest using authenticated stream cipher."""
    text = (plain or "").strip()
    if not text or text.startswith("enc2::"):
        return text
    key = _get_encryption_key()
    nonce = os.urandom(16)
    pt = text.encode("utf-8")
    stream = bytearray()
    counter = 0
    while len(stream) < len(pt):
        block = hmac.new(key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        stream.extend(block)
        counter += 1
    ct = bytes(a ^ b for a, b in zip(pt, stream[: len(pt)]))
    tag = hmac.new(key, nonce + ct, hashlib.sha256).digest()[:16]
    payload = base64.urlsafe_b64encode(nonce + tag + ct).decode("ascii").rstrip("=")
    return f"enc2::{payload}"


def decrypt_secret(val: str) -> str:
    """Decrypt an enc2:: secret string; returns plaintext inputs unchanged for backward compatibility."""
    text = (val or "").strip()
    if not text.startswith("enc2::"):
        return text
    try:
        b64 = text[6:]
        pad = "=" * (-len(b64) % 4)
        raw = base64.urlsafe_b64decode((b64 + pad).encode("ascii"))
        if len(raw) < 32:
            return ""
        nonce, tag, ct = raw[:16], raw[16:32], raw[32:]
        key = _get_encryption_key()
        expected = hmac.new(key, nonce + ct, hashlib.sha256).digest()[:16]
        if not hmac.compare_digest(tag, expected):
            return ""
        stream = bytearray()
        counter = 0
        while len(stream) < len(ct):
            block = hmac.new(key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
            stream.extend(block)
            counter += 1
        return bytes(a ^ b for a, b in zip(ct, stream[: len(ct)])).decode("utf-8")
    except Exception:
        return ""

def _read_json_cached(path: Path, default: Any) -> Any:
    with _DATA_LOCK:
        if not path.exists():
            return default() if callable(default) else default
        try:
            mtime = path.stat().st_mtime_ns
            cached = _JSON_CACHE.get(path)
            if cached and cached[0] == mtime:
                return json.loads(json.dumps(cached[1]))
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            _JSON_CACHE[path] = (mtime, data)
            return json.loads(json.dumps(data))
        except Exception:
            return default() if callable(default) else default

def _write_json_cached(path: Path, data):
    with _DATA_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        try:
            mtime = path.stat().st_mtime_ns
            _JSON_CACHE[path] = (mtime, json.loads(json.dumps(data)))
        except Exception:
            _JSON_CACHE.pop(path, None)

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"

SENDERS_JSON = DATA_DIR / "senders.json"
SESSIONS_JSON = DATA_DIR / "sessions.json"
DRAFTS_JSON = DATA_DIR / "drafts.json"
GROUPS_JSON = DATA_DIR / "groups.json"
USERS_JSON = DATA_DIR / "users.json"
SCHEDULES_JSON = DATA_DIR / "scheduled_jobs.json"
BOUNCED_JSON = DATA_DIR / "bounced_emails.json"
INVALID_JSON = DATA_DIR / "invalid_emails.json"
VALIDATED_JSON = DATA_DIR / "validated_emails.json"
CSV_DIR = BASE_DIR / "csv_files"
CSV_DIR.mkdir(exist_ok=True)
CONTACTS_CSV = CSV_DIR / "contacts.csv"
SENDERS_CSV = CSV_DIR / "senders.csv"
SENT_LOG_CSV = CSV_DIR / "sent_log.csv"
COUNTS_FILE = Path(__file__).resolve().parent / "daily_counts.json"

LOG_FIELDS = ["date", "recipient", "sender", "status", "logged_at", "details"]

def today_text():
    return date.today().isoformat()

def now_text():
    return datetime.now().astimezone().isoformat(timespec="seconds")

# ==========================================
# DAILY COUNTS
# ==========================================
def load_daily_counts() -> dict[str, int]:
    global _DAILY_COUNTS_CACHE
    today = today_text()
    with _DATA_LOCK:
        if _DAILY_COUNTS_CACHE is not None and _DAILY_COUNTS_CACHE[0] == today:
            return dict(_DAILY_COUNTS_CACHE[1])

        counts = {}
        loaded_from_json = False
        mongo_doc = mongo_store.load_singleton("daily_counts", today)
        if mongo_doc and isinstance(mongo_doc.get("counts"), dict):
            counts = {k.lower(): int(v) for k, v in mongo_doc["counts"].items()}
            loaded_from_json = True
        elif COUNTS_FILE.exists():
            try:
                with open(COUNTS_FILE, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                if saved.get("date") == today:
                    counts = {k.lower(): int(v) for k, v in saved.get("counts", {}).items()}
                    loaded_from_json = True
                    mongo_store.save_singleton("daily_counts", today, {"date": today, "counts": counts})
            except Exception:
                counts = {}

        # Only scan sent_log.csv for recovery if today's JSON wasn't present
        if not loaded_from_json and SENT_LOG_CSV.exists():
            try:
                with open(SENT_LOG_CSV, "r", encoding="utf-8-sig") as f:
                    for row in csv.DictReader(f):
                        if row.get("date") == today and (row.get("status") or "").lower() == "sent":
                            snd = (row.get("sender") or "").strip().lower()
                            if snd:
                                counts[snd] = counts.get(snd, 0) + 1
                save_daily_counts(counts)
            except Exception:
                pass

        _DAILY_COUNTS_CACHE = (today, dict(counts))
        return counts

def save_daily_counts(counts: dict[str, int]):
    global _DAILY_COUNTS_CACHE
    today = today_text()
    with _DATA_LOCK:
        data = {"date": today, "counts": counts}
        if not mongo_store.save_singleton("daily_counts", today, data):
            with open(COUNTS_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        _DAILY_COUNTS_CACHE = (today, dict(counts))

def increment_daily_count(sender_email: str):
    email = sender_email.strip().lower()
    with _DATA_LOCK:
        counts = load_daily_counts()
        counts[email] = counts.get(email, 0) + 1
        save_daily_counts(counts)
        return counts[email]

# ==========================================
# SENDERS MANAGEMENT
# ==========================================
def _init_senders_from_csv():
    senders = []
    if SENDERS_CSV.exists():
        encodings = ("utf-8-sig", "utf-8", "cp1252", "latin1")
        for enc in encodings:
            try:
                with open(SENDERS_CSV, "r", encoding=enc) as f:
                    reader = csv.DictReader(f)
                    for row in reader:
                        email = (row.get("email") or "").strip()
                        if not email:
                            continue
                        senders.append({
                            "id": str(uuid.uuid4())[:8],
                            "email": email,
                            "display_name": email.split("@")[0].capitalize(),
                            "smtp_server": row.get("smtp_server") or "smtp.hostinger.com",
                            "smtp_port": int(row.get("smtp_port") or 465),
                            "imap_server": row.get("imap_server") or "imap.hostinger.com",
                            "imap_port": int(row.get("imap_port") or 993),
                            "sent_folder": row.get("sent_folder") or "INBOX.Sent",
                            "max_emails": int(row.get("max_emails") or 200),
                            "password": "", # To be configured by user or entered
                            "is_active": True,
                            "created_at": now_text()
                        })
                if senders:
                    break
            except (UnicodeDecodeError, Exception):
                continue

    if not senders:
        senders.append({
            "id": "s-default",
            "email": "harshit@profilent.digital",
            "display_name": "Harshit",
            "smtp_server": "smtp.hostinger.com",
            "smtp_port": 465,
            "imap_server": "imap.hostinger.com",
            "imap_port": 993,
            "sent_folder": "INBOX.Sent",
            "max_emails": 200,
            "password": "",
            "is_active": True,
            "created_at": now_text()
        })
    SENDERS_JSON.parent.mkdir(parents=True, exist_ok=True)
    with open(SENDERS_JSON, "w", encoding="utf-8") as f:
        json.dump(senders, f, indent=2)
    return senders

def get_senders() -> list[dict]:
    local_senders = _read_json_cached(SENDERS_JSON, list) if SENDERS_JSON.exists() else []
    mongo_senders = mongo_store.load_collection_list("senders", key_field="id", local_fallback=local_senders)
    if mongo_senders is not None:
        senders = mongo_senders
        if senders:
            _write_json_cached(SENDERS_JSON, senders)
    else:
        senders = local_senders

    if not senders:
        senders = _init_senders_from_csv()
        mongo_store.sync_collection_list("senders", senders, key_field="id")

    counts = load_daily_counts()
    today_dt = date.today()
    for s in senders:
        if s.get("password"):
            s["password"] = decrypt_secret(s["password"])
        email = s.get("email", "").lower()
        s["sent_today"] = counts.get(email, 0)
        raw_max = s.get("max_emails")
        base_max = max(0, int(raw_max)) if raw_max is not None and str(raw_max).strip() != "" else 200
        if base_max == 0:
            effective_max = 0
        elif s.get("warmup_enabled"):
            inc = max(1, int(s.get("warmup_daily_increment") or 10))
            try:
                created_dt = date.fromisoformat(str(s.get("created_at", ""))[:10])
                days_active = max(0, (today_dt - created_dt).days)
            except Exception:
                days_active = 0
            effective_max = min(base_max, inc * (days_active + 1))
        else:
            effective_max = base_max
        s["max_emails"] = base_max
        s["effective_max_emails"] = effective_max
        s["remaining_today"] = None if effective_max == 0 else max(0, effective_max - s["sent_today"])
        s.setdefault("min_delay_sec", 2)
        s.setdefault("max_delay_sec", 5)
        s.setdefault("warmup_enabled", False)
        s.setdefault("warmup_daily_increment", 10)
    return senders

def save_senders(senders: list[dict]):
    encrypted_senders = []
    for s in senders:
        copy_s = dict(s)
        if copy_s.get("password"):
            copy_s["password"] = encrypt_secret(copy_s["password"])
        encrypted_senders.append(copy_s)
    if not mongo_store.sync_collection_list("senders", encrypted_senders, key_field="id"):
        _write_json_cached(SENDERS_JSON, encrypted_senders)
        try:
            with _DATA_LOCK:
                with open(SENDERS_CSV, "w", newline="", encoding="utf-8") as f:
                    fieldnames = ["email", "smtp_server", "smtp_port", "imap_server", "imap_port", "sent_folder", "max_emails"]
                    writer = csv.DictWriter(f, fieldnames=fieldnames)
                    writer.writeheader()
                    for s in senders:
                        writer.writerow({k: s.get(k, "") for k in fieldnames})
        except Exception:
            pass

def _recompute_sender_quota(s: dict) -> dict:
    daily_counts = load_daily_counts()
    sent_today = daily_counts.get((s.get("email") or "").lower(), 0)
    raw_max = s.get("max_emails")
    max_emails = 200 if raw_max is None else max(0, int(raw_max))
    s["sent_today"] = sent_today
    s["max_emails"] = max_emails
    s["effective_max_emails"] = max_emails
    s["remaining_today"] = None if max_emails == 0 else max(0, max_emails - sent_today)
    return s


def get_senders_for_user(username: str, is_admin: bool = False) -> list[dict]:
    """Return senders visible to the given user, applying per-user overrides on Admin senders."""
    senders = get_senders()
    if is_admin:
        return senders
    uname_l = (username or "").strip().lower()
    visible: list[dict] = []
    for s in senders:
        owner = (s.get("created_by") or "admin").strip().lower()
        if owner not in ("admin", "", uname_l):
            continue
        hidden_for = [str(x).strip().lower() for x in (s.get("hidden_for") or [])]
        if uname_l and uname_l in hidden_for:
            continue
        copy_s = dict(s)
        overrides = (s.get("user_overrides") or {}).get(uname_l)
        if isinstance(overrides, dict) and overrides:
            copy_s.update(overrides)
            _recompute_sender_quota(copy_s)
        visible.append(copy_s)
    return visible


def add_sender(data: dict) -> dict:
    senders = get_senders()
    email = data.get("email", "").strip().lower()
    owner = (data.get("created_by") or "Admin").strip()
    owner_l = owner.lower()
    for s in senders:
        s_owner_l = (s.get("created_by") or "admin").strip().lower()
        if s["email"].lower() == email and (owner_l == "admin" or s_owner_l in ("admin", "", owner_l)):
            raise ValueError(f"Sender {email} already exists.")

    raw_max_emails = data.get("max_emails")
    raw_min_delay = data.get("min_delay_sec")
    raw_max_delay = data.get("max_delay_sec")
    new_sender = {
        "id": f"s-{str(uuid.uuid4())[:8]}",
        "email": email,
        "display_name": data.get("display_name") or email.split("@")[0].capitalize(),
        "smtp_server": data.get("smtp_server", "smtp.hostinger.com").strip(),
        "smtp_port": int(data.get("smtp_port") or 465),
        "imap_server": data.get("imap_server", "imap.hostinger.com").strip(),
        "imap_port": int(data.get("imap_port") or 993),
        "sent_folder": data.get("sent_folder", "INBOX.Sent").strip(),
        "max_emails": max(0, int(raw_max_emails)) if raw_max_emails is not None and str(raw_max_emails).strip() != "" else 200,
        "password": data.get("password", "").strip(),
        "signature": (data.get("signature") or "").strip(),
        "is_active": data.get("is_active", True),
        "min_delay_sec": max(0.0, float(raw_min_delay) if raw_min_delay is not None else 2.0),
        "max_delay_sec": max(0.0, float(raw_max_delay) if raw_max_delay is not None else 5.0),
        "warmup_enabled": bool(data.get("warmup_enabled", False)),
        "warmup_daily_increment": max(1, int(data.get("warmup_daily_increment") or 10)),
        "created_by": owner,
        "created_at": now_text()
    }
    senders.append(new_sender)
    save_senders(senders)
    return new_sender

def _apply_sender_fields(target: dict, data: dict) -> None:
    if "email" in data and str(data["email"]).strip():
        target["email"] = str(data["email"]).strip().lower()
    if "display_name" in data:
        target["display_name"] = str(data["display_name"]).strip()
    if "smtp_server" in data:
        target["smtp_server"] = str(data["smtp_server"]).strip()
    if "smtp_port" in data:
        target["smtp_port"] = int(data["smtp_port"])
    if "imap_server" in data:
        target["imap_server"] = str(data["imap_server"]).strip()
    if "imap_port" in data:
        target["imap_port"] = int(data["imap_port"])
    if "sent_folder" in data:
        target["sent_folder"] = str(data["sent_folder"]).strip()
    if "max_emails" in data:
        target["max_emails"] = max(0, int(data["max_emails"]))
    if "password" in data and data["password"]:
        target["password"] = str(data["password"]).strip()
    if "signature" in data and data["signature"] is not None:
        target["signature"] = str(data["signature"]).strip()
    if "min_delay_sec" in data and data["min_delay_sec"] is not None:
        target["min_delay_sec"] = max(0.0, float(data["min_delay_sec"]))
    if "max_delay_sec" in data and data["max_delay_sec"] is not None:
        target["max_delay_sec"] = max(0.0, float(data["max_delay_sec"]))
    if "warmup_enabled" in data and data["warmup_enabled"] is not None:
        target["warmup_enabled"] = bool(data["warmup_enabled"])
    if "warmup_daily_increment" in data and data["warmup_daily_increment"] is not None:
        target["warmup_daily_increment"] = max(1, int(data["warmup_daily_increment"]))
    if "is_active" in data:
        target["is_active"] = bool(data["is_active"])


def update_sender(sender_id: str, data: dict) -> dict:
    senders = get_senders()
    target = None
    for s in senders:
        if s["id"] == sender_id:
            target = s
            break
    if not target:
        raise ValueError(f"Sender with id {sender_id} not found.")

    _apply_sender_fields(target, data)
    # When Admin updates base fields, propagate to all users by clearing stale per-user overrides for those keys
    overrides_map = target.get("user_overrides")
    if isinstance(overrides_map, dict):
        for ov in overrides_map.values():
            if isinstance(ov, dict):
                for k in data.keys():
                    ov.pop(k, None)

    save_senders(senders)
    return target


def update_sender_for_user(sender_id: str, data: dict, username: str, is_admin: bool = False) -> dict:
    """Admin edits apply globally; regular user edits apply only to their own view."""
    if is_admin:
        return update_sender(sender_id, data)
    uname_l = (username or "").strip().lower()
    senders = get_senders()
    target = next((s for s in senders if s["id"] == sender_id), None)
    if not target:
        raise ValueError(f"Sender with id {sender_id} not found.")
    owner = (target.get("created_by") or "admin").strip().lower()
    if owner == uname_l:
        _apply_sender_fields(target, data)
        save_senders(senders)
        return _recompute_sender_quota(dict(target))
    if owner in ("admin", ""):
        overrides_map = target.setdefault("user_overrides", {})
        user_ov = overrides_map.setdefault(uname_l, {})
        _apply_sender_fields(user_ov, data)
        save_senders(senders)
        merged = dict(target)
        merged.update(user_ov)
        return _recompute_sender_quota(merged)
    raise PermissionError("You do not have permission to edit another user's sender.")


def delete_sender(sender_id: str) -> bool:
    senders = get_senders()
    filtered = [s for s in senders if s["id"] != sender_id]
    if len(filtered) == len(senders):
        return False
    save_senders(filtered)
    return True


def delete_sender_for_user(sender_id: str, username: str, is_admin: bool = False) -> bool:
    """Admin deletes globally; regular user deletes own sender or hides Admin sender only for themselves."""
    if is_admin:
        return delete_sender(sender_id)
    uname_l = (username or "").strip().lower()
    senders = get_senders()
    target = next((s for s in senders if s["id"] == sender_id), None)
    if not target:
        return False
    owner = (target.get("created_by") or "admin").strip().lower()
    if owner == uname_l:
        return delete_sender(sender_id)
    if owner in ("admin", ""):
        hidden = target.setdefault("hidden_for", [])
        if uname_l not in [str(x).strip().lower() for x in hidden]:
            hidden.append(uname_l)
            save_senders(senders)
        return True
    raise PermissionError("You do not have permission to delete another user's sender.")

def update_sender_limit(sender_id: str, max_emails: int) -> dict:
    """Manually update the daily sending limit for a specific sender."""
    senders = get_senders()
    for s in senders:
        if s["id"] == sender_id:
            new_max = max(0, int(max_emails))
            s["max_emails"] = new_max
            if new_max == 0:
                s["effective_max_emails"] = 0
                s["remaining_today"] = None
            else:
                s["effective_max_emails"] = new_max
                s["remaining_today"] = max(0, new_max - int(s.get("sent_today") or 0))
            save_senders(senders)
            return s
    raise ValueError(f"Sender with id {sender_id} not found.")

# ==========================================
# SESSIONS MANAGEMENT (Dashboard Mailmerge)
# ==========================================
def get_sessions() -> list[dict]:
    local_sessions = _read_json_cached(SESSIONS_JSON, list)
    mongo_sessions = mongo_store.load_collection_list("sessions", key_field="id", local_fallback=local_sessions, sort_desc="created_at")
    if mongo_sessions is not None:
        return mongo_sessions
    return local_sessions

def save_sessions(sessions: list[dict]):
    if not mongo_store.sync_collection_list("sessions", sessions, key_field="id"):
        _write_json_cached(SESSIONS_JSON, sessions)

def create_session(session_data: dict) -> dict:
    sessions = get_sessions()
    session_id = session_data.get("id") or f"SES-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    new_session = {
        "id": session_id,
        "name": session_data.get("name") or f"Mailmerge Session #{len(sessions)+1}",
        "type": session_data.get("type", "direct"), # 'direct' or 'validated'
        "created_at": now_text(),
        "sender_email": session_data.get("sender_email", ""),
        "subject": session_data.get("subject", ""),
        "group_id": session_data.get("group_id", None),
        "group_name": session_data.get("group_name", None),
        "pause_seconds": session_data.get("pause_seconds", 2.0),
        "is_follow_up": session_data.get("is_follow_up", False),
        "follow_up_to": session_data.get("follow_up_to", None),
        "total_recipients": session_data.get("total_recipients", 0),
        "valid_count": session_data.get("valid_count", 0),
        "invalid_count": session_data.get("invalid_count", 0),
        "sent_count": session_data.get("sent_count", 0),
        "failed_count": session_data.get("failed_count", 0),
        "status": session_data.get("status", "in_progress"), # 'in_progress', 'completed', 'partial', 'failed'
        "details": session_data.get("details", []), # list of per-recipient results
    }
    sessions.insert(0, new_session) # latest first
    if not mongo_store.upsert_collection_item("sessions", new_session, key_field="id"):
        _write_json_cached(SESSIONS_JSON, sessions)

    # If associated with a group, update group's last_sent_at
    if new_session.get("group_id"):
        mark_group_sent(new_session["group_id"], session_id)

    return new_session

def update_session(session_id: str, updates: dict) -> dict:
    sessions = get_sessions()
    for s in sessions:
        if s["id"] == session_id:
            s.update(updates)
            if not mongo_store.upsert_collection_item("sessions", s, key_field="id"):
                _write_json_cached(SESSIONS_JSON, sessions)
            return s
    raise ValueError(f"Session {session_id} not found.")

def get_session(session_id: str) -> dict | None:
    sessions = get_sessions()
    for s in sessions:
        if s["id"] == session_id:
            return s
    return None

def delete_session(session_id: str) -> bool:
    sessions = get_sessions()
    filtered = [s for s in sessions if s["id"] != session_id]
    if len(filtered) == len(sessions):
        return False
    save_sessions(filtered)
    return True

# ==========================================
# LOG APPENDER (to sent_log.csv)
# ==========================================
def append_log_csv(recipient: str, sender: str, status: str, details: str = ""):
    entry = {
        "date": today_text(),
        "recipient": recipient.strip().lower(),
        "sender": sender,
        "status": status,
        "logged_at": now_text(),
        "details": str(details).replace("\n", " ")[:500],
    }
    if mongo_store.append_sent_log(entry):
        return
    with _DATA_LOCK:
        new_file = not SENT_LOG_CSV.exists()
        try:
            with open(SENT_LOG_CSV, "a", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=LOG_FIELDS)
                if new_file or SENT_LOG_CSV.stat().st_size == 0:
                    writer.writeheader()
                writer.writerow(entry)
        except Exception as e:
            print(f"Error logging to sent_log.csv: {e}")

# ==========================================
# CONTACTS LOADER
# ==========================================
def load_contacts_csv() -> list[dict]:
    global _CONTACTS_CACHE
    if not CONTACTS_CSV.exists():
        return []
    with _DATA_LOCK:
        try:
            mtime = CONTACTS_CSV.stat().st_mtime_ns
            if _CONTACTS_CACHE is not None and _CONTACTS_CACHE[0] == mtime:
                return list(_CONTACTS_CACHE[1])
        except Exception:
            mtime = 0

        contacts = []
        seen = set()
        encodings = ("utf-8-sig", "utf-8", "cp1252", "latin1")
        for enc in encodings:
            try:
                with open(CONTACTS_CSV, "r", newline="", encoding=enc) as f:
                    reader = csv.DictReader(f)
                    for row in reader:
                        clean_row = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
                        email = clean_row.get("email", "").strip()
                        if email and "@" in email:
                            key = email.lower()
                            if key not in seen:
                                seen.add(key)
                                clean_row["email"] = key
                                contacts.append(clean_row)
                _CONTACTS_CACHE = (mtime, contacts)
                return list(contacts)
            except UnicodeDecodeError:
                continue
            except Exception:
                break
        return contacts

def prune_contacts_csv_to_validated(valid_set: set[str], invalid_set: set[str]) -> int:
    """Update CONTACTS_CSV so only validated emails remain and non-validated/invalid emails are removed."""
    global _CONTACTS_CACHE
    if not CONTACTS_CSV.exists():
        return 0
    with _DATA_LOCK:
        rows = []
        fieldnames = None
        for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
            try:
                with open(CONTACTS_CSV, "r", newline="", encoding=enc) as f:
                    reader = csv.DictReader(f)
                    fieldnames = reader.fieldnames
                    rows = list(reader)
                break
            except UnicodeDecodeError:
                continue
            except Exception:
                return 0
        if not fieldnames:
            return 0

        email_col = next((c for c in fieldnames if c and c.strip().lower() in ("email", "email_address", "e-mail")), None)
        if not email_col:
            return 0

        tested_set = valid_set | invalid_set
        kept = []
        removed = 0
        for r in rows:
            em = (r.get(email_col) or "").strip().lower()
            if not em or em in invalid_set or (tested_set and em in tested_set and em not in valid_set):
                removed += 1
                continue
            kept.append(r)

        if removed > 0:
            with open(CONTACTS_CSV, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(kept)
            _CONTACTS_CACHE = None
        return removed

# ==========================================
# DRAFT MANAGEMENT
# ==========================================
def get_saved_draft() -> dict:
    local_draft = _read_json_cached(DRAFTS_JSON, dict) if DRAFTS_JSON.exists() else None
    mongo_draft = mongo_store.load_singleton("drafts", "default_draft", local_fallback=local_draft)
    if mongo_draft:
        return mongo_draft
    if local_draft:
        return local_draft
    return {
        "subject": "Hi {first_name}, can we connect?",
        "body": "Hi {first_name},\n\nI came across {company_name} and wanted to reach out.\n\nWe help cleaning businesses automate their sales process — from capturing enquiries and sending instant quotes to following up with potential customers.\n\nOur system reduces manual work, saves time, and helps ensure no enquiry gets missed.\n\nWould you be available for a quick 10-minute demo, or would you prefer I send over some more information?",
        "signature": "Best Regards,\n\nHarshit\nTechnical Consultant\nProfilent"
    }

def save_draft(data: dict):
    if not mongo_store.save_singleton("drafts", "default_draft", data):
        _write_json_cached(DRAFTS_JSON, data)

# ==========================================
# CONTACT GROUPS MANAGEMENT
# ==========================================
def get_groups() -> list[dict]:
    """Retrieve all contact groups."""
    local_groups = _read_json_cached(GROUPS_JSON, list) if GROUPS_JSON.exists() else []
    mongo_groups = mongo_store.load_collection_list("groups", key_field="id", local_fallback=local_groups)
    if mongo_groups is not None:
        if mongo_groups:
            return mongo_groups
    elif local_groups:
        return local_groups

    if not GROUPS_JSON.exists():
        # Initialize default group with contacts from contacts.csv if available
        initial_contacts = load_contacts_csv()
        if initial_contacts:
            initial_group = [{
                "id": "grp-default",
                "name": "Group 1",
                "contact_count": len(initial_contacts),
                "created_at": now_text(),
                "last_sent_at": None,
                "last_session_id": None,
                "contacts": initial_contacts
            }]
            save_groups(initial_group)
            return initial_group
    return local_groups

def save_groups(groups: list[dict]):
    if not mongo_store.sync_collection_list("groups", groups, key_field="id"):
        _write_json_cached(GROUPS_JSON, groups)

def get_group(group_id: str) -> dict | None:
    groups = get_groups()
    for g in groups:
        if g["id"] == group_id:
            return g
    return None

def get_suppressed_email_set(include_invalid: bool = True) -> set[str]:
    """Return normalized set of bounced, unsubscribed, and optionally invalid emails."""
    suppressed = {k.strip().lower() for k in get_bounced_emails().keys() if k}
    suppressed.update(k.strip().lower() for k in get_unsubscribed_emails().keys() if k)
    if include_invalid:
        suppressed.update(k.strip().lower() for k in get_invalid_emails().keys() if k)
    return suppressed


def filter_and_dedupe_rows(
    rows: list[dict],
    email_getter,
    owner: str = "Admin",
    is_admin: bool = False,
    filter_suppressed: bool = True,
) -> dict:
    """
    Single hygiene pipeline for CSV/group imports:
    1. Deduplicate within the incoming list.
    2. Filter out emails already present in existing Contact Groups for this owner.
    3. Filter out previously bounced, invalid, or unsubscribed emails.
    """
    owner_l = (owner or "Admin").strip().lower()
    existing_emails: set[str] = set()
    for g in get_groups():
        if is_admin or (g.get("created_by") or "admin").strip().lower() == owner_l:
            for c in (g.get("contacts") or []):
                em = (c.get("email") or "").strip().lower()
                if em:
                    existing_emails.add(em)

    suppressed_set = get_suppressed_email_set(include_invalid=True) if filter_suppressed else set()
    kept: list[dict] = []
    seen_in_file: set[str] = set()
    in_file_duplicates = 0
    existing_duplicates = 0
    suppressed_filtered = 0

    for item in rows:
        em = (email_getter(item) or "").strip().lower()
        if em:
            if em in seen_in_file:
                in_file_duplicates += 1
                continue
            seen_in_file.add(em)
            if em in existing_emails:
                existing_duplicates += 1
                continue
            if em in suppressed_set:
                suppressed_filtered += 1
                continue
        kept.append(item)

    return {
        "rows": kept,
        "in_file_duplicates": in_file_duplicates,
        "existing_duplicates": existing_duplicates,
        "suppressed_filtered": suppressed_filtered,
    }


def create_group(name: str, contacts: list[dict], created_by: str = "Admin", assigned_users: list[str] | None = None) -> dict:
    groups = get_groups()
    # Normalize contact dictionary keys
    clean_contacts = []
    seen = set()
    for c in contacts:
        email = (c.get("email") or "").strip().lower()
        if not email or "@" not in email:
            continue
        if email in seen:
            continue
        seen.add(email)
        clean_c = {
            "email": email,
            "first_name": (c.get("first_name") or c.get("First_Name") or "").strip(),
            "last_name": (c.get("last_name") or c.get("Last_Name") or "").strip(),
            "company_name": (c.get("company_name") or c.get("Company_Name") or "").strip(),
            "job_title": (c.get("job_title") or c.get("Job_Title") or "").strip(),
            "website": (c.get("website") or c.get("Website") or "").strip()
        }
        # Keep any additional custom attributes
        for k, v in c.items():
            k_lower = k.lower()
            if k_lower not in clean_c and isinstance(v, (str, int, float)):
                clean_c[k_lower] = str(v).strip()
        clean_contacts.append(clean_c)

    owner = (created_by or "Admin").strip()
    owner_l = owner.lower()
    target_name = (name or f"Group {len(groups)+1}").strip()
    target_name_l = target_name.lower()
    for g in groups:
        g_owner_l = (g.get("created_by") or "Admin").strip().lower()
        if g_owner_l == owner_l and (g.get("name") or "").strip().lower() == target_name_l:
            raise ValueError(f"A contact group named '{target_name}' already exists. Please choose a unique name.")

    new_group = {
        "id": f"grp-{uuid.uuid4().hex[:8]}",
        "name": target_name,
        "created_by": owner,
        "assigned_users": [str(u).strip() for u in (assigned_users or []) if str(u).strip()],
        "contact_count": len(clean_contacts),
        "created_at": now_text(),
        "last_sent_at": None,
        "last_session_id": None,
        "contacts": clean_contacts
    }
    groups.append(new_group)
    if not mongo_store.upsert_collection_item("groups", new_group, key_field="id"):
        _write_json_cached(GROUPS_JSON, groups)
    return new_group

def update_group(group_id: str, updates: dict) -> dict:
    groups = get_groups()
    for g in groups:
        if g["id"] == group_id:
            if "name" in updates and updates["name"]:
                new_name = updates["name"].strip()
                new_name_l = new_name.lower()
                g_owner_l = (g.get("created_by") or "Admin").strip().lower()
                for other in groups:
                    if other["id"] != group_id and (other.get("created_by") or "Admin").strip().lower() == g_owner_l:
                        if (other.get("name") or "").strip().lower() == new_name_l:
                            raise ValueError(f"A contact group named '{new_name}' already exists. Please choose a unique name.")
                g["name"] = new_name
            if "contacts" in updates:
                g["contacts"] = updates["contacts"]
                g["contact_count"] = len(updates["contacts"])
            if "assigned_users" in updates and updates["assigned_users"] is not None:
                g["assigned_users"] = [str(u).strip() for u in updates["assigned_users"] if str(u).strip()]
            if not mongo_store.upsert_collection_item("groups", g, key_field="id"):
                _write_json_cached(GROUPS_JSON, groups)
            return g
    raise ValueError(f"Group {group_id} not found.")

def delete_group(group_id: str) -> bool:
    mongo_res = mongo_store.delete_collection_item("groups", group_id, key_field="id")
    if mongo_res is not None:
        return mongo_res
    groups = get_groups()
    filtered = [g for g in groups if g["id"] != group_id]
    if len(filtered) == len(groups):
        return False
    _write_json_cached(GROUPS_JSON, filtered)
    return True

def mark_group_sent(group_id: str, session_id: str):
    groups = get_groups()
    for g in groups:
        if g["id"] == group_id:
            g["last_sent_at"] = now_text()
            g["last_session_id"] = session_id
            if not mongo_store.upsert_collection_item("groups", g, key_field="id"):
                _write_json_cached(GROUPS_JSON, groups)
            break

def remove_emails_from_group(group_id: str, emails_to_remove: set[str]) -> dict | None:
    """Remove invalid or bounced emails from a group so only validated emails remain."""
    if not group_id or not emails_to_remove:
        return None
    normalized = {e.strip().lower() for e in emails_to_remove if e}
    with _DATA_LOCK:
        groups = get_groups()
        for g in groups:
            if g["id"] == group_id:
                orig = g.get("contacts", [])
                kept = [c for c in orig if (c.get("email") or "").strip().lower() not in normalized]
                if len(kept) != len(orig):
                    g["contacts"] = kept
                    g["contact_count"] = len(kept)
                    if not mongo_store.upsert_collection_item("groups", g, key_field="id"):
                        _write_json_cached(GROUPS_JSON, groups)
                return g
    return None

def remove_emails_from_all_groups(emails_to_remove: set[str]) -> int:
    """Remove bounced emails from all saved contact groups."""
    if not emails_to_remove:
        return 0
    normalized = {e.strip().lower() for e in emails_to_remove if e}
    removed_total = 0
    with _DATA_LOCK:
        groups = get_groups()
        changed = False
        for g in groups:
            orig = g.get("contacts", [])
            kept = [c for c in orig if (c.get("email") or "").strip().lower() not in normalized]
            if len(kept) != len(orig):
                removed_total += (len(orig) - len(kept))
                g["contacts"] = kept
                g["contact_count"] = len(kept)
                changed = True
        if changed:
            save_groups(groups)
    return removed_total

# ==========================================
# BOUNCED EMAILS SUPPRESSION LIST
# ==========================================
def get_bounced_emails() -> dict[str, dict]:
    """Return mapping of bounced email -> {reason, bounced_at}."""
    local_bounced = _read_json_cached(BOUNCED_JSON, dict)
    mongo_bounced = mongo_store.load_email_map("bounced_emails", "suppressed_list", local_fallback=local_bounced)
    if mongo_bounced is not None:
        return mongo_bounced
    return local_bounced

def is_email_bounced(email: str) -> bool:
    clean = (email or "").strip().lower()
    if not clean:
        return False
    return clean in get_bounced_emails()

def add_bounced_email(email: str, reason: str = "", created_by: str = "Admin"):
    """Persistently record a bounced email and remove it from all saved groups."""
    clean = (email or "").strip().lower()
    if not clean or "@" not in clean:
        return
    with _DATA_LOCK:
        bounced = get_bounced_emails()
        if clean not in bounced:
            rec = {
                "email": clean,
                "reason": str(reason)[:300],
                "created_by": (created_by or "Admin").strip(),
                "bounced_at": now_text()
            }
            bounced[clean] = rec
            _write_json_cached(BOUNCED_JSON, bounced)
            mongo_store.upsert_email_records("bounced_emails", [rec])
    remove_emails_from_all_groups({clean})

# ==========================================
# INVALID & VALIDATED EMAILS (Master Dashboard & DB)
# ==========================================
def get_invalid_emails() -> dict[str, dict]:
    """Return mapping of invalid email -> {email, reason, source, recorded_at}."""
    local_inv = _read_json_cached(INVALID_JSON, dict)
    mongo_inv = mongo_store.load_email_map("invalid_emails", "invalid_list", local_fallback=local_inv)
    if mongo_inv is not None:
        return mongo_inv
    return local_inv

def record_invalid_emails(items: list[dict], source: str = "Email Validator"):
    """Persistently record invalid emails in DB & local store for Master Dashboard."""
    if not items:
        return
    with _DATA_LOCK:
        inv = get_invalid_emails()
        new_recs = []
        for item in items:
            clean = (item.get("email") or "").strip().lower()
            if not clean:
                continue
            rec = {
                "email": clean,
                "reason": str(item.get("reason") or "Invalid email")[:300],
                "source": source or "Email Validator",
                "recorded_at": now_text()
            }
            inv[clean] = rec
            new_recs.append(rec)
        if new_recs:
            _write_json_cached(INVALID_JSON, inv)
            mongo_store.upsert_email_records("invalid_emails", new_recs)

def get_validated_emails() -> dict[str, dict]:
    """Return mapping of validated email -> {email, mx_records, source, validated_at}."""
    local_val = _read_json_cached(VALIDATED_JSON, dict)
    mongo_val = mongo_store.load_email_map("validated_emails", "validated_list", local_fallback=local_val)
    if mongo_val is not None:
        return mongo_val
    return local_val

def record_validated_emails(items: list[dict], source: str = "Email Validator", created_by: str = "Admin"):
    """Persistently record validated emails in DB & local store."""
    if not items:
        return
    with _DATA_LOCK:
        val = get_validated_emails()
        new_recs = []
        for item in items:
            clean = (item.get("email") or "").strip().lower()
            if not clean:
                continue
            rec = {
                "email": clean,
                "mx_records": item.get("mx_records", [])[:3],
                "source": source or "Email Validator",
                "created_by": (created_by or "Admin").strip(),
                "validated_at": now_text()
            }
            val[clean] = rec
            new_recs.append(rec)
        if new_recs:
            _write_json_cached(VALIDATED_JSON, val)
            mongo_store.upsert_email_records("validated_emails", new_recs)


def upsert_master_email(category: str, email: str, reason: str = "", source: str = "Manual Entry", owner: str = "Admin", original_email: str | None = None) -> dict:
    """Create or update a single email record in 'validated' or 'invalid'."""
    if category not in ("validated", "invalid"):
        raise ValueError("Category must be 'validated' or 'invalid'.")
    clean = (email or "").strip().lower()
    if not clean or "@" not in clean:
        raise ValueError("Valid email address is required.")
    orig = (original_email or "").strip().lower()
    with _DATA_LOCK:
        if category == "validated":
            data = get_validated_emails()
            if orig and orig != clean:
                data.pop(orig, None)
                mongo_store.delete_email_records("validated_emails", orig)
            existing = data.get(clean, {})
            entry = {
                "email": clean,
                "reason": (reason or existing.get("reason") or "Valid - manually verified").strip()[:300],
                "mx_records": existing.get("mx_records", []),
                "source": (source or existing.get("source") or "Manual Entry").strip()[:120],
                "created_by": existing.get("created_by") or (owner or "Admin").strip(),
                "validated_at": now_text(),
            }
            data[clean] = entry
            _write_json_cached(VALIDATED_JSON, data)
            mongo_store.upsert_email_records("validated_emails", [entry])
            return entry
        else:
            data = get_invalid_emails()
            if orig and orig != clean:
                data.pop(orig, None)
                mongo_store.delete_email_records("invalid_emails", orig)
            existing = data.get(clean, {})
            entry = {
                "email": clean,
                "reason": (reason or existing.get("reason") or "Invalid email").strip()[:300],
                "source": (source or existing.get("source") or "Manual Entry").strip()[:120],
                "created_by": existing.get("created_by") or (owner or "Admin").strip(),
                "recorded_at": now_text(),
            }
            data[clean] = entry
            _write_json_cached(INVALID_JSON, data)
            mongo_store.upsert_email_records("invalid_emails", [entry])
            return entry

def delete_master_email(category: str, email: str | None = None, owner: str | None = None) -> bool:
    """Delete a single email or clear all emails in 'invalid', 'bounced', or 'validated'."""
    config = {
        "invalid": (get_invalid_emails, INVALID_JSON, "invalid_emails", "invalid_list"),
        "bounced": (get_bounced_emails, BOUNCED_JSON, "bounced_emails", "suppressed_list"),
        "validated": (get_validated_emails, VALIDATED_JSON, "validated_emails", "validated_list"),
    }
    if category not in config:
        return False
    getter, json_path, col_name, _doc_id = config[category]
    owner_l = (owner or "").strip().lower()
    with _DATA_LOCK:
        data = getter()
        if email is None:
            if owner_l:
                data = {k: v for k, v in data.items() if (v.get("created_by") or "admin").strip().lower() != owner_l}
            else:
                data = {}
            _write_json_cached(json_path, data)
            mongo_store.delete_email_records(col_name, None, owner=owner)
        else:
            clean = email.strip().lower()
            if clean not in data:
                return False
            if owner_l and (data[clean].get("created_by") or "admin").strip().lower() != owner_l:
                return False
            del data[clean]
            _write_json_cached(json_path, data)
            mongo_store.delete_email_records(col_name, clean, owner=owner)
    return True

def upsert_validated_group(base_name: str, contacts: list[dict], created_by: str = "Admin") -> dict | None:
    """Create or update a separate Contact Group containing only validated emails."""
    if not contacts:
        return None
    target_name = f"Validated - {(base_name or 'Contacts').strip()}"
    owner_l = (created_by or "Admin").strip().lower()
    with _DATA_LOCK:
        groups = get_groups()
        for g in groups:
            if g.get("name", "").lower() == target_name.lower() and (g.get("created_by") or "admin").strip().lower() == owner_l:
                existing = {c.get("email", "").lower(): c for c in g.get("contacts", []) if c.get("email")}
                for c in contacts:
                    em = (c.get("email") or "").strip().lower()
                    if em and "@" in em:
                        existing[em] = {
                            "email": em,
                            "first_name": (c.get("first_name") or "").strip(),
                            "last_name": (c.get("last_name") or "").strip(),
                            "company_name": (c.get("company_name") or "").strip(),
                            "job_title": (c.get("job_title") or "").strip(),
                            "website": (c.get("website") or "").strip(),
                        }
                merged = list(existing.values())
                g["contacts"] = merged
                g["contact_count"] = len(merged)
                g["is_validated_group"] = True
                save_groups(groups)
                return g
    grp = create_group(target_name, contacts, created_by=created_by)
    # Tag as validated group
    groups = get_groups()
    for g in groups:
        if g["id"] == grp["id"]:
            g["is_validated_group"] = True
            save_groups(groups)
            return g
    return grp

# ==========================================
# SCHEDULED JOBS MANAGEMENT
# ==========================================
def get_scheduled_jobs() -> list[dict]:
    local_jobs = _read_json_cached(SCHEDULES_JSON, list)
    mongo_jobs = mongo_store.load_collection_list("scheduled_jobs", key_field="id", local_fallback=local_jobs, sort_desc="created_at")
    if mongo_jobs is not None:
        return mongo_jobs
    return local_jobs

def save_scheduled_jobs(jobs: list[dict]):
    if not mongo_store.sync_collection_list("scheduled_jobs", jobs, key_field="id"):
        _write_json_cached(SCHEDULES_JSON, jobs)

def create_scheduled_job(job_data: dict) -> dict:
    jobs = get_scheduled_jobs()
    job_id = f"job-{uuid.uuid4().hex[:8]}"
    new_job = {
        "id": job_id,
        "session_name": job_data.get("session_name") or f"Scheduled Send #{len(jobs)+1}",
        "type": job_data.get("type", "direct"),
        "group_id": job_data.get("group_id"),
        "group_name": job_data.get("group_name", "Custom Recipients"),
        "sender_ids": job_data.get("sender_ids", []),
        "sender_passwords": job_data.get("sender_passwords", {}),
        "recipients": job_data.get("recipients", []),
        "subject": job_data.get("subject", ""),
        "body": job_data.get("body", ""),
        "signature": job_data.get("signature", ""),
        "pause_seconds": float(job_data.get("pause_seconds", 2.0)),
        "dry_run": bool(job_data.get("dry_run", False)),
        "is_follow_up": bool(job_data.get("is_follow_up", False)),
        "follow_up_to": job_data.get("follow_up_to"),
        "scheduled_time_str": job_data.get("scheduled_time_str"), # e.g. "2026-11-26 10:00"
        "timezone": job_data.get("timezone", "UTC"),
        "target_timestamp": float(job_data.get("target_timestamp", 0.0)),
        "status": "scheduled", # 'scheduled', 'in_progress', 'completed', 'cancelled', 'failed'
        "created_at": now_text(),
        "session_id": None,
        "error": None
    }
    jobs.insert(0, new_job)
    save_scheduled_jobs(jobs)
    return new_job

def update_scheduled_job(job_id: str, updates: dict) -> dict:
    jobs = get_scheduled_jobs()
    for j in jobs:
        if j["id"] == job_id:
            j.update(updates)
            save_scheduled_jobs(jobs)
            return j
    raise ValueError(f"Job {job_id} not found.")

def cancel_scheduled_job(job_id: str) -> bool:
    jobs = get_scheduled_jobs()
    for j in jobs:
        if j["id"] == job_id:
            if j["status"] == "scheduled":
                j["status"] = "cancelled"
                save_scheduled_jobs(jobs)
                return True
    return False

# --------------------------------------------------
# USERS MANAGEMENT (MongoDB Atlas + JSON Fallback)
# --------------------------------------------------
def get_users() -> list[dict]:
    local_users = _read_json_cached(USERS_JSON, list) if USERS_JSON.exists() else []
    mongo_users = mongo_store.load_collection_list("users", key_field="id", local_fallback=local_users)
    if mongo_users is not None:
        users = mongo_users
        if users:
            _write_json_cached(USERS_JSON, users)
    else:
        users = local_users

    if not users:
        users = [{
            "id": "u-admin",
            "username": "Admin",
            "password": "",
            "full_name": "Administrator",
            "email": "",
            "role": "Admin",
            "is_active": True,
            "created_at": now_text(),
        }]
        save_users(users)
    return users

def save_users(users: list[dict]):
    if not mongo_store.sync_collection_list("users", users, key_field="id"):
        _write_json_cached(USERS_JSON, users)

def hash_password(password: str) -> str:
    """Hash a password using PBKDF2-HMAC-SHA256 with a random 16-byte salt."""
    pw = (password or "").strip()
    salt = os.urandom(16).hex()
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), bytes.fromhex(salt), 120000).hex()
    return f"pbkdf2${salt}${dk}"


def verify_password(plain: str, stored: str) -> bool:
    """Verify a password against a PBKDF2 hash or legacy plaintext string."""
    pw = (plain or "").strip()
    st = (stored or "").strip()
    if not st or not pw:
        return False
    if st.startswith("pbkdf2$"):
        parts = st.split("$", 2)
        if len(parts) != 3:
            return False
        _, salt, expected_hex = parts
        try:
            dk = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), bytes.fromhex(salt), 120000).hex()
            return hmac.compare_digest(dk, expected_hex)
        except Exception:
            return False
    return hmac.compare_digest(st, pw)


def _get_admin_credentials() -> tuple[str, str]:
    """Read admin credentials from environment or .env without hardcoding secrets in code."""
    if not os.environ.get("ADMIN_PASSWORD"):
        env_path = BASE_DIR / ".env"
        if env_path.exists():
            try:
                for line in env_path.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    k, v = k.strip(), v.strip().strip('"').strip("'")
                    if k and k not in os.environ:
                        os.environ[k] = v
            except Exception:
                pass
    return (
        os.environ.get("ADMIN_USERNAME", "Admin").strip().lower(),
        os.environ.get("ADMIN_PASSWORD", "").strip(),
    )


def validate_user_password_strength(password: str) -> None:
    """Enforce strong password rules for new users (8+ chars, 2+ uppercase, digits, and 1+ special char)."""
    pw = password or ""
    if len(pw) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    if sum(1 for ch in pw if ch.isupper()) < 2:
        raise ValueError("Password must contain at least 2 capital (uppercase) letters.")
    if not any(ch.isdigit() for ch in pw):
        raise ValueError("Password must contain at least 1 digit.")
    if not any(not ch.isalnum() and not ch.isspace() for ch in pw):
        raise ValueError("Password must contain at least 1 special character (e.g. @, #, !, $).")


def add_user(data: dict) -> dict:
    users = get_users()
    username = (data.get("username") or "").strip()
    if not username:
        raise ValueError("Username is required.")
    if any((u.get("username") or "").strip().lower() == username.lower() for u in users):
        raise ValueError(f"User '{username}' already exists.")
    password = (data.get("password") or "").strip()
    if not password:
        raise ValueError("Password is required.")
    validate_user_password_strength(password)

    new_user = {
        "id": f"u-{str(uuid.uuid4())[:8]}",
        "username": username,
        "password": hash_password(password),
        "full_name": (data.get("full_name") or username).strip(),
        "email": (data.get("email") or "").strip(),
        "role": (data.get("role") or "User").strip() or "User",
        "is_active": bool(data.get("is_active", True)),
        "created_at": now_text(),
    }
    users.append(new_user)
    save_users(users)
    return new_user

def update_user(user_id: str, updates: dict) -> dict:
    users = get_users()
    new_username = updates.get("username")
    if new_username is not None:
        new_username = new_username.strip()
        if not new_username:
            raise ValueError("Username cannot be empty.")
        if any(u["id"] != user_id and (u.get("username") or "").strip().lower() == new_username.lower() for u in users):
            raise ValueError(f"User '{new_username}' already exists.")

    for u in users:
        if u["id"] == user_id:
            if new_username is not None:
                u["username"] = new_username
            if "full_name" in updates and updates["full_name"] is not None:
                u["full_name"] = updates["full_name"].strip()
            if "email" in updates and updates["email"] is not None:
                u["email"] = updates["email"].strip()
            if "role" in updates and updates["role"] is not None:
                u["role"] = updates["role"].strip() or "User"
            if "is_active" in updates and updates["is_active"] is not None:
                u["is_active"] = bool(updates["is_active"])
            if updates.get("password"):
                new_pw = str(updates["password"]).strip()
                validate_user_password_strength(new_pw)
                u["password"] = hash_password(new_pw)
            save_users(users)
            return u
    raise ValueError(f"User {user_id} not found.")

def delete_user(user_id: str) -> bool:
    if user_id == "u-admin":
        raise ValueError("Default Admin user cannot be deleted.")
    users = get_users()
    filtered = [u for u in users if u["id"] != user_id]
    if len(filtered) == len(users):
        return False
    save_users(filtered)
    return True

def authenticate_user(username: str, password: str) -> dict | None:
    ident = (username or "").strip().lower()
    pw = (password or "").strip()
    admin_user, admin_pw = _get_admin_credentials()
    if admin_pw and ident == admin_user and hmac.compare_digest(pw, admin_pw):
        return {"id": "u-admin", "username": "Admin", "role": "Administrator", "full_name": "Administrator"}

    def _match(users_list: list[dict]) -> dict | None:
        for u in users_list:
            if not u.get("is_active", True):
                continue
            uname_l = (u.get("username") or "").strip().lower()
            email_l = (u.get("email") or "").strip().lower()
            stored_pw = (u.get("password") or "").strip()
            if (uname_l == ident or (email_l and email_l == ident)) and verify_password(pw, stored_pw):
                if not stored_pw.startswith("pbkdf2$"):
                    try:
                        u["password"] = hash_password(pw)
                        save_users(users_list)
                    except Exception:
                        pass
                return {
                    "id": u["id"],
                    "username": u["username"],
                    "email": u.get("email", ""),
                    "role": u.get("role", "User"),
                    "full_name": u.get("full_name", u["username"]),
                }
        return None

    found = _match(get_users())
    if found:
        return found

    # Force a fresh MongoDB Atlas lookup (bypass 15s cache / 60s retry cooldown)
    with mongo_store._MONGO_LOCK:
        mongo_store._COLL_CACHE.pop("users", None)
    mongo_store.get_db(force_retry=True)
    return _match(get_users())


# ==========================================
# CRM PIPELINE LEADS (ADMIN)
# ==========================================
CRM_LEADS_FILE = DATA_DIR / "crm_leads.json"


def get_crm_leads() -> list[dict]:
    local = _read_json_cached(CRM_LEADS_FILE, list)
    remote = mongo_store.load_collection_list("crm_leads", key_field="email", local_fallback=local)
    return remote if remote is not None else local


def save_crm_leads(leads: list[dict]):
    if not mongo_store.sync_collection_list("crm_leads", leads, key_field="email"):
        _write_json_cached(CRM_LEADS_FILE, leads)


def upsert_crm_lead(email: str, updates: dict, created_by: str = "Admin") -> dict:
    clean_email = (email or "").strip().lower()
    if not clean_email or "@" not in clean_email:
        raise ValueError("Valid email address is required.")
    owner = (created_by or "Admin").strip()
    owner_l = owner.lower()
    with _DATA_LOCK:
        leads = get_crm_leads()
        target = next(
            (l for l in leads if (l.get("email") or "").strip().lower() == clean_email and (l.get("created_by") or "admin").strip().lower() == owner_l),
            None
        )
        if not target:
            target = {
                "email": clean_email,
                "created_by": owner,
                "name": "",
                "company": "",
                "job_title": "",
                "phone": "",
                "linkedin": "",
                "tags": "",
                "warmth": "Warm",
                "deal_value": "",
                "next_follow_up": "",
                "stage": "New",
                "notes": "",
                "updated_at": now_text(),
            }
            leads.append(target)
        for field in ("name", "company", "job_title", "phone", "linkedin", "tags", "warmth", "deal_value", "next_follow_up", "stage", "notes"):
            if field in updates and updates[field] is not None:
                target[field] = str(updates[field]).strip()
        target["updated_at"] = now_text()
        save_crm_leads(leads)
        return target


def delete_crm_leads(emails: list[str], owner: str | None = None) -> int:
    targets = {(e or "").strip().lower() for e in (emails or []) if e}
    if not targets:
        return 0
    owner_l = (owner or "").strip().lower()
    with _DATA_LOCK:
        leads = get_crm_leads()
        kept = [
            l for l in leads
            if not (
                (l.get("email") or "").strip().lower() in targets
                and (not owner_l or (l.get("created_by") or "admin").strip().lower() == owner_l)
            )
        ]
        removed = len(leads) - len(kept)
        if removed > 0:
            save_crm_leads(kept)
        return removed


# ==========================================
# CAMPAIGNS (MongoDB-Synced Drafts & Status)
# ==========================================
CAMPAIGNS_FILE = DATA_DIR / "campaigns.json"


def get_campaigns() -> list[dict]:
    local = _read_json_cached(CAMPAIGNS_FILE, list)
    remote = mongo_store.load_collection_list("campaigns", key_field="id", local_fallback=local, sort_desc="updated_at")
    return remote if remote is not None else local


def save_campaigns(items: list[dict]):
    if not mongo_store.sync_collection_list("campaigns", items, key_field="id"):
        _write_json_cached(CAMPAIGNS_FILE, items)


def upsert_campaign(data: dict, created_by: str = "Admin") -> dict:
    cid = str(data.get("id") or f"camp_{uuid.uuid4().hex[:10]}")
    owner = (created_by or "Admin").strip()
    owner_l = owner.lower()
    norm_group_id = str(data.get("group_id") if data.get("group_id") is not None else (data.get("groupId") or ""))
    norm_group_name = str(data.get("group_name") if data.get("group_name") is not None else (data.get("groupName") or ""))
    raw_sids = data.get("sender_ids") if data.get("sender_ids") is not None else data.get("senderIds")
    norm_sender_ids = list(raw_sids) if isinstance(raw_sids, (list, tuple, set)) else []
    norm_last_sess = str(data.get("last_session_id") if data.get("last_session_id") is not None else (data.get("lastSessionId") or ""))

    with _DATA_LOCK:
        items = get_campaigns()
        existing = next((c for c in items if str(c.get("id")) == cid), None)
        if existing:
            if owner_l != "admin" and (existing.get("created_by") or "admin").strip().lower() != owner_l:
                raise PermissionError("Access denied to this campaign.")
            for k in (
                "name", "subject", "body", "signature", "attachments",
                "isActive", "track_opens", "track_clicks", "followup_steps",
                "ab_enabled", "subject_b", "body_b",
            ):
                if k in data and data[k] is not None:
                    existing[k] = data[k]
            if norm_group_id:
                existing["group_id"] = norm_group_id
                existing["groupId"] = norm_group_id
            if norm_group_name:
                existing["group_name"] = norm_group_name
                existing["groupName"] = norm_group_name
            if "sender_ids" in data or "senderIds" in data:
                existing["sender_ids"] = norm_sender_ids
                existing["senderIds"] = norm_sender_ids
            if norm_last_sess:
                existing["last_session_id"] = norm_last_sess
                existing["lastSessionId"] = norm_last_sess
            existing["updated_at"] = now_text()
            if not mongo_store.upsert_collection_item("campaigns", existing, key_field="id"):
                _write_json_cached(CAMPAIGNS_FILE, items)
            return existing
        item = {
            "id": cid,
            "name": str(data.get("name") or "Untitled Campaign").strip(),
            "subject": str(data.get("subject") or ""),
            "body": str(data.get("body") or ""),
            "signature": str(data.get("signature") or ""),
            "attachments": list(data.get("attachments") or []),
            "group_id": norm_group_id,
            "groupId": norm_group_id,
            "group_name": norm_group_name,
            "groupName": norm_group_name,
            "sender_ids": norm_sender_ids,
            "senderIds": norm_sender_ids,
            "last_session_id": norm_last_sess,
            "lastSessionId": norm_last_sess,
            "isActive": bool(data.get("isActive", True)),
            "track_opens": bool(data.get("track_opens", False)),
            "track_clicks": bool(data.get("track_clicks", False)),
            "ab_enabled": bool(data.get("ab_enabled", False)),
            "subject_b": str(data.get("subject_b") or ""),
            "body_b": str(data.get("body_b") or ""),
            "followup_steps": list(data.get("followup_steps") or []),
            "created_by": owner,
            "created_at": str(data.get("created_at") or now_text()),
            "updated_at": now_text(),
        }
        items.insert(0, item)
        if not mongo_store.upsert_collection_item("campaigns", item, key_field="id"):
            _write_json_cached(CAMPAIGNS_FILE, items)
        return item


def delete_campaign(campaign_id: str, owner: str | None = None) -> bool:
    owner_l = (owner or "").strip().lower()
    with _DATA_LOCK:
        items = get_campaigns()
        kept = [
            c for c in items
            if not (
                str(c.get("id")) == str(campaign_id)
                and (not owner_l or (c.get("created_by") or "admin").strip().lower() == owner_l)
            )
        ]
        if len(kept) == len(items):
            return False
        save_campaigns(kept)
        return True


# ==========================================
# SAVED EMAIL TEMPLATES LIBRARY
# ==========================================
TEMPLATES_FILE = DATA_DIR / "email_templates.json"


def get_email_templates() -> list[dict]:
    local = _read_json_cached(TEMPLATES_FILE, list)
    remote = mongo_store.load_collection_list("email_templates", key_field="id", local_fallback=local, sort_desc="updated_at")
    return remote if remote is not None else local


def save_email_templates(items: list[dict]):
    if not mongo_store.sync_collection_list("email_templates", items, key_field="id"):
        _write_json_cached(TEMPLATES_FILE, items)


def upsert_email_template(data: dict, created_by: str = "Admin") -> dict:
    tid = str(data.get("id") or f"tpl_{uuid.uuid4().hex[:10]}")
    owner = (created_by or "Admin").strip()
    owner_l = owner.lower()
    with _DATA_LOCK:
        items = get_email_templates()
        existing = next((t for t in items if str(t.get("id")) == tid), None)
        if existing:
            if owner_l != "admin" and (existing.get("created_by") or "admin").strip().lower() != owner_l:
                raise PermissionError("Access denied to this template.")
            for k in ("name", "subject", "body", "category"):
                if k in data and data[k] is not None:
                    existing[k] = str(data[k])
            existing["updated_at"] = now_text()
            if not mongo_store.upsert_collection_item("email_templates", existing, key_field="id"):
                _write_json_cached(TEMPLATES_FILE, items)
            return existing
        item = {
            "id": tid,
            "name": str(data.get("name") or "Untitled Template").strip(),
            "subject": str(data.get("subject") or ""),
            "body": str(data.get("body") or ""),
            "category": str(data.get("category") or "Outreach").strip(),
            "created_by": owner,
            "created_at": now_text(),
            "updated_at": now_text(),
        }
        items.insert(0, item)
        if not mongo_store.upsert_collection_item("email_templates", item, key_field="id"):
            _write_json_cached(TEMPLATES_FILE, items)
        return item


def delete_email_template(tpl_id: str, owner: str | None = None) -> bool:
    owner_l = (owner or "").strip().lower()
    with _DATA_LOCK:
        items = get_email_templates()
        kept = [
            t for t in items
            if not (
                str(t.get("id")) == str(tpl_id)
                and (not owner_l or (t.get("created_by") or "admin").strip().lower() == owner_l)
            )
        ]
        if len(kept) == len(items):
            return False
        save_email_templates(kept)
        return True


# ==========================================
# UNSUBSCRIBED / OPT-OUT SUPPRESSION LIST
# ==========================================
UNSUB_FILE = DATA_DIR / "unsubscribed_emails.json"


def get_unsubscribed_emails() -> dict[str, dict]:
    local = _read_json_cached(UNSUB_FILE, dict)
    remote = mongo_store.load_collection_list("unsubscribed_emails", key_field="email", local_fallback=list(local.values()))
    if remote is not None:
        return {(x.get("email") or "").strip().lower(): x for x in remote if x.get("email")}
    return local


def save_unsubscribed_emails(data: dict[str, dict]):
    if not mongo_store.sync_collection_list("unsubscribed_emails", list(data.values()), key_field="email"):
        _write_json_cached(UNSUB_FILE, data)


def add_unsubscribed_email(email: str, reason: str = "User unsubscribed", campaign_id: str = "") -> dict:
    clean = (email or "").strip().lower()
    if not clean or "@" not in clean:
        raise ValueError("Valid email address is required.")
    with _DATA_LOCK:
        data = get_unsubscribed_emails()
        rec = {
            "email": clean,
            "reason": reason or "User unsubscribed",
            "campaign_id": str(campaign_id or ""),
            "unsubscribed_at": now_text(),
        }
        data[clean] = rec
        if not mongo_store.upsert_collection_item("unsubscribed_emails", rec, key_field="email"):
            _write_json_cached(UNSUB_FILE, data)
        return rec


def is_email_unsubscribed(email: str) -> bool:
    clean = (email or "").strip().lower()
    if not clean:
        return False
    return clean in get_unsubscribed_emails()


# ==========================================
# OPEN & CLICK TRACKING EVENTS
# ==========================================
TRACKING_FILE = DATA_DIR / "tracking_events.json"


def get_tracking_events() -> list[dict]:
    local = _read_json_cached(TRACKING_FILE, list)
    remote = mongo_store.load_collection_list("tracking_events", key_field="id", local_fallback=local, sort_desc="created_at")
    return remote if remote is not None else local


def save_tracking_events(items: list[dict]):
    if not mongo_store.sync_collection_list("tracking_events", items, key_field="id"):
        _write_json_cached(TRACKING_FILE, items)


def record_tracking_event(event_type: str, tracking_id: str, meta: dict | None = None) -> dict:
    m = meta or {}
    with _DATA_LOCK:
        items = get_tracking_events()
        evt = {
            "id": f"trk_{uuid.uuid4().hex[:12]}",
            "tracking_id": str(tracking_id),
            "event_type": str(event_type),  # "open" | "click"
            "email": str(m.get("email") or "").strip().lower(),
            "campaign_id": str(m.get("campaign_id") or ""),
            "variant": str(m.get("variant") or "A"),
            "url": str(m.get("url") or ""),
            "created_by": str(m.get("created_by") or "Admin"),
            "created_at": now_text(),
        }
        items.insert(0, evt)
        if len(items) > 5000:
            items = items[:5000]
        if not mongo_store.upsert_collection_item("tracking_events", evt, key_field="id"):
            _write_json_cached(TRACKING_FILE, items)
        return evt


REPLIES_CACHE_FILE = DATA_DIR / "replies_cache.json"


def get_cached_replies() -> dict | None:
    """Load cached IMAP replies snapshot from MongoDB Atlas (or local JSON fallback)."""
    local = _read_json_cached(REPLIES_CACHE_FILE, dict) if REPLIES_CACHE_FILE.exists() else None
    remote = mongo_store.load_singleton("replies_cache", "inbox_snapshot", local_fallback=local)
    if isinstance(remote, dict) and "replies" in remote:
        return remote
    if isinstance(local, dict) and "replies" in local:
        return local
    return None


def save_cached_replies(payload: dict) -> None:
    """Persist IMAP replies snapshot in MongoDB Atlas + local cache."""
    if not isinstance(payload, dict):
        return
    data = dict(payload)
    data["cached_ts"] = datetime.now().timestamp()
    data["cached_at"] = now_text()
    _write_json_cached(REPLIES_CACHE_FILE, data)
    mongo_store.save_singleton("replies_cache", "inbox_snapshot", data)
