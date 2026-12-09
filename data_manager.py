import csv
import json
import os
import re
import threading
import uuid
from datetime import datetime, date
from pathlib import Path

import mongo_store

_DATA_LOCK = threading.RLock()
_JSON_CACHE: dict[Path, tuple[int, object]] = {}
_DAILY_COUNTS_CACHE: tuple[str, dict[str, int]] | None = None
_CONTACTS_CACHE: tuple[int, list[dict]] | None = None

def _read_json_cached(path: Path, default):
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
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        try:
            mtime = path.stat().st_mtime_ns
            _JSON_CACHE[path] = (mtime, json.loads(json.dumps(data)))
        except Exception:
            _JSON_CACHE.pop(path, None)

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

SENDERS_JSON = DATA_DIR / "senders.json"
SESSIONS_JSON = DATA_DIR / "sessions.json"
DRAFTS_JSON = DATA_DIR / "drafts.json"
GROUPS_JSON = DATA_DIR / "groups.json"
USERS_JSON = DATA_DIR / "users.json"
SCHEDULES_JSON = DATA_DIR / "scheduled_jobs.json"
BOUNCED_JSON = DATA_DIR / "bounced_emails.json"
INVALID_JSON = DATA_DIR / "invalid_emails.json"
VALIDATED_JSON = DATA_DIR / "validated_emails.json"
CONTACTS_CSV = BASE_DIR / "contacts.csv"
SENDERS_CSV = BASE_DIR / "senders.csv"
SENT_LOG_CSV = BASE_DIR / "sent_log.csv"
COUNTS_FILE = BASE_DIR / "daily_counts.json"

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
        with open(COUNTS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        mongo_store.save_singleton("daily_counts", today, data)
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
    for s in senders:
        email = s.get("email", "").lower()
        s["sent_today"] = counts.get(email, 0)
        s["remaining_today"] = max(0, s.get("max_emails", 200) - s["sent_today"])
    return senders

def save_senders(senders: list[dict]):
    _write_json_cached(SENDERS_JSON, senders)
    mongo_store.sync_collection_list("senders", senders, key_field="id")

    # Sync back to senders.csv
    try:
        with _DATA_LOCK:
            with open(SENDERS_CSV, "w", newline="", encoding="utf-8") as f:
                fieldnames = ["email", "smtp_server", "smtp_port", "imap_server", "imap_port", "sent_folder", "max_emails"]
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()
                for s in senders:
                    writer.writerow({
                        "email": s.get("email", ""),
                        "smtp_server": s.get("smtp_server", "smtp.hostinger.com"),
                        "smtp_port": s.get("smtp_port", 465),
                        "imap_server": s.get("imap_server", "imap.hostinger.com"),
                        "imap_port": s.get("imap_port", 993),
                        "sent_folder": s.get("sent_folder", "INBOX.Sent"),
                        "max_emails": s.get("max_emails", 200),
                    })
    except Exception as e:
        print(f"Warning: Failed to sync senders.csv: {e}")

def add_sender(data: dict) -> dict:
    senders = get_senders()
    email = data.get("email", "").strip().lower()
    for s in senders:
        if s["email"].lower() == email:
            raise ValueError(f"Sender {email} already exists.")

    new_sender = {
        "id": f"s-{str(uuid.uuid4())[:8]}",
        "email": email,
        "display_name": data.get("display_name") or email.split("@")[0].capitalize(),
        "smtp_server": data.get("smtp_server", "smtp.hostinger.com").strip(),
        "smtp_port": int(data.get("smtp_port") or 465),
        "imap_server": data.get("imap_server", "imap.hostinger.com").strip(),
        "imap_port": int(data.get("imap_port") or 993),
        "sent_folder": data.get("sent_folder", "INBOX.Sent").strip(),
        "max_emails": int(data.get("max_emails") or 200),
        "password": data.get("password", "").strip(),
        "signature": (data.get("signature") or "").strip(),
        "is_active": data.get("is_active", True),
        "created_at": now_text()
    }
    senders.append(new_sender)
    save_senders(senders)
    return new_sender

def update_sender(sender_id: str, data: dict) -> dict:
    senders = get_senders()
    target = None
    for s in senders:
        if s["id"] == sender_id:
            target = s
            break
    if not target:
        raise ValueError(f"Sender with id {sender_id} not found.")

    if "email" in data and data["email"].strip():
        target["email"] = data["email"].strip().lower()
    if "display_name" in data:
        target["display_name"] = data["display_name"].strip()
    if "smtp_server" in data:
        target["smtp_server"] = data["smtp_server"].strip()
    if "smtp_port" in data:
        target["smtp_port"] = int(data["smtp_port"])
    if "imap_server" in data:
        target["imap_server"] = data["imap_server"].strip()
    if "imap_port" in data:
        target["imap_port"] = int(data["imap_port"])
    if "sent_folder" in data:
        target["sent_folder"] = data["sent_folder"].strip()
    if "max_emails" in data:
        target["max_emails"] = int(data["max_emails"])
    if "password" in data and data["password"]:
        target["password"] = data["password"].strip()
    if "signature" in data and data["signature"] is not None:
        target["signature"] = data["signature"].strip()
    if "is_active" in data:
        target["is_active"] = bool(data["is_active"])

    save_senders(senders)
    return target

def delete_sender(sender_id: str) -> bool:
    senders = get_senders()
    filtered = [s for s in senders if s["id"] != sender_id]
    if len(filtered) == len(senders):
        return False
    save_senders(filtered)
    return True

def update_sender_limit(sender_id: str, max_emails: int) -> dict:
    """Manually update the daily sending limit for a specific sender."""
    senders = get_senders()
    for s in senders:
        if s["id"] == sender_id:
            s["max_emails"] = max(1, int(max_emails))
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
    _write_json_cached(SESSIONS_JSON, sessions)
    mongo_store.sync_collection_list("sessions", sessions, key_field="id")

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
    save_sessions(sessions)

    # If associated with a group, update group's last_sent_at
    if new_session.get("group_id"):
        mark_group_sent(new_session["group_id"], session_id)

    return new_session

def update_session(session_id: str, updates: dict) -> dict:
    sessions = get_sessions()
    for i, s in enumerate(sessions):
        if s["id"] == session_id:
            s.update(updates)
            save_sessions(sessions)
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
    mongo_store.append_sent_log(entry)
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
    _write_json_cached(DRAFTS_JSON, data)
    mongo_store.save_singleton("drafts", "default_draft", data)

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
    _write_json_cached(GROUPS_JSON, groups)
    mongo_store.sync_collection_list("groups", groups, key_field="id")

def get_group(group_id: str) -> dict | None:
    groups = get_groups()
    for g in groups:
        if g["id"] == group_id:
            return g
    return None

def create_group(name: str, contacts: list[dict]) -> dict:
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

    new_group = {
        "id": f"grp-{uuid.uuid4().hex[:8]}",
        "name": (name or f"Group {len(groups)+1}").strip(),
        "contact_count": len(clean_contacts),
        "created_at": now_text(),
        "last_sent_at": None,
        "last_session_id": None,
        "contacts": clean_contacts
    }
    groups.append(new_group)
    save_groups(groups)
    return new_group

def update_group(group_id: str, updates: dict) -> dict:
    groups = get_groups()
    for g in groups:
        if g["id"] == group_id:
            if "name" in updates and updates["name"]:
                g["name"] = updates["name"].strip()
            if "contacts" in updates:
                g["contacts"] = updates["contacts"]
                g["contact_count"] = len(updates["contacts"])
            save_groups(groups)
            return g
    raise ValueError(f"Group {group_id} not found.")

def delete_group(group_id: str) -> bool:
    groups = get_groups()
    filtered = [g for g in groups if g["id"] != group_id]
    if len(filtered) == len(groups):
        return False
    save_groups(filtered)
    return True

def mark_group_sent(group_id: str, session_id: str):
    groups = get_groups()
    for g in groups:
        if g["id"] == group_id:
            g["last_sent_at"] = now_text()
            g["last_session_id"] = session_id
            save_groups(groups)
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
                    save_groups(groups)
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
    mongo_bounced = mongo_store.load_singleton("bounced_emails", "suppressed_list", local_fallback=local_bounced)
    if mongo_bounced is not None:
        return mongo_bounced
    return local_bounced

def is_email_bounced(email: str) -> bool:
    clean = (email or "").strip().lower()
    if not clean:
        return False
    return clean in get_bounced_emails()

def add_bounced_email(email: str, reason: str = ""):
    """Persistently record a bounced email and remove it from all saved groups."""
    clean = (email or "").strip().lower()
    if not clean or "@" not in clean:
        return
    with _DATA_LOCK:
        bounced = get_bounced_emails()
        if clean not in bounced:
            bounced[clean] = {
                "email": clean,
                "reason": str(reason)[:300],
                "bounced_at": now_text()
            }
            _write_json_cached(BOUNCED_JSON, bounced)
            mongo_store.save_singleton("bounced_emails", "suppressed_list", bounced)
    remove_emails_from_all_groups({clean})

# ==========================================
# INVALID & VALIDATED EMAILS (Master Dashboard & DB)
# ==========================================
def get_invalid_emails() -> dict[str, dict]:
    """Return mapping of invalid email -> {email, reason, source, recorded_at}."""
    local_inv = _read_json_cached(INVALID_JSON, dict)
    mongo_inv = mongo_store.load_singleton("invalid_emails", "invalid_list", local_fallback=local_inv)
    if mongo_inv is not None:
        return mongo_inv
    return local_inv

def record_invalid_emails(items: list[dict], source: str = "Email Validator"):
    """Persistently record invalid emails in DB & local store for Master Dashboard."""
    if not items:
        return
    with _DATA_LOCK:
        inv = get_invalid_emails()
        changed = False
        for item in items:
            clean = (item.get("email") or "").strip().lower()
            if not clean:
                continue
            inv[clean] = {
                "email": clean,
                "reason": str(item.get("reason") or "Invalid email")[:300],
                "source": source or "Email Validator",
                "recorded_at": now_text()
            }
            changed = True
        if changed:
            _write_json_cached(INVALID_JSON, inv)
            mongo_store.save_singleton("invalid_emails", "invalid_list", inv)

def get_validated_emails() -> dict[str, dict]:
    """Return mapping of validated email -> {email, mx_records, source, validated_at}."""
    local_val = _read_json_cached(VALIDATED_JSON, dict)
    mongo_val = mongo_store.load_singleton("validated_emails", "validated_list", local_fallback=local_val)
    if mongo_val is not None:
        return mongo_val
    return local_val

def record_validated_emails(items: list[dict], source: str = "Email Validator"):
    """Persistently record validated emails in DB & local store."""
    if not items:
        return
    with _DATA_LOCK:
        val = get_validated_emails()
        changed = False
        for item in items:
            clean = (item.get("email") or "").strip().lower()
            if not clean:
                continue
            val[clean] = {
                "email": clean,
                "mx_records": item.get("mx_records", [])[:3],
                "source": source or "Email Validator",
                "validated_at": now_text()
            }
            changed = True
        if changed:
            _write_json_cached(VALIDATED_JSON, val)
            mongo_store.save_singleton("validated_emails", "validated_list", val)

def delete_master_email(category: str, email: str | None = None) -> bool:
    """Delete a single email or clear all emails in 'invalid', 'bounced', or 'validated'."""
    config = {
        "invalid": (get_invalid_emails, INVALID_JSON, "invalid_emails", "invalid_list"),
        "bounced": (get_bounced_emails, BOUNCED_JSON, "bounced_emails", "suppressed_list"),
        "validated": (get_validated_emails, VALIDATED_JSON, "validated_emails", "validated_list"),
    }
    if category not in config:
        return False
    getter, json_path, col_name, doc_id = config[category]
    with _DATA_LOCK:
        data = getter()
        if email is None:
            data = {}
        else:
            clean = email.strip().lower()
            if clean not in data:
                return False
            del data[clean]
        _write_json_cached(json_path, data)
        mongo_store.save_singleton(col_name, doc_id, data)
    return True

def upsert_validated_group(base_name: str, contacts: list[dict]) -> dict | None:
    """Create or update a separate Contact Group containing only validated emails."""
    if not contacts:
        return None
    target_name = f"Validated - {(base_name or 'Contacts').strip()}"
    with _DATA_LOCK:
        groups = get_groups()
        for g in groups:
            if g.get("name", "").lower() == target_name.lower():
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
    grp = create_group(target_name, contacts)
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
    _write_json_cached(SCHEDULES_JSON, jobs)
    mongo_store.sync_collection_list("scheduled_jobs", jobs, key_field="id")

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
    _write_json_cached(USERS_JSON, users)
    mongo_store.sync_collection_list("users", users, key_field="id")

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

    new_user = {
        "id": f"u-{str(uuid.uuid4())[:8]}",
        "username": username,
        "password": password,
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
                u["password"] = updates["password"].strip()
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
    if ident == "admin" and password == "PPL123":
        return {"id": "u-admin", "username": "Admin", "role": "Administrator", "full_name": "Administrator"}
    for u in get_users():
        if not u.get("is_active", True):
            continue
        uname_l = (u.get("username") or "").strip().lower()
        email_l = (u.get("email") or "").strip().lower()
        if (uname_l == ident or (email_l and email_l == ident)) and u.get("password") == password:
            return {
                "id": u["id"],
                "username": u["username"],
                "email": u.get("email", ""),
                "role": u.get("role", "User"),
                "full_name": u.get("full_name", u["username"]),
            }
    return None
