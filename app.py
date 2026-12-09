import csv
import io
import os
import uuid
from datetime import datetime, date
from typing import Optional
from fastapi import FastAPI, HTTPException, Depends, Header, UploadFile, File, Form, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from pathlib import Path

from data_manager import (
    get_senders, add_sender, update_sender, delete_sender, update_sender_limit,
    get_sessions, get_session, create_session, delete_session,
    load_daily_counts, load_contacts_csv, get_saved_draft, save_draft,
    get_groups, get_group, create_group, update_group, delete_group,
    remove_emails_from_group, is_email_bounced, get_bounced_emails,
    get_invalid_emails, record_invalid_emails, get_validated_emails,
    record_validated_emails, upsert_validated_group, delete_master_email,
    get_scheduled_jobs, create_scheduled_job, cancel_scheduled_job,
    get_users, add_user, update_user, delete_user, authenticate_user,
    now_text, today_text
)
from validator_engine import validate_emails_batch, validate_single_email
from email_engine import (
    ACTIVE_TASKS, start_sending_background, test_smtp_connection,
    personalize_text, make_email_message
)
import ngrok_manager
import mongo_store
from scheduler_engine import start_scheduler, get_all_timezones_list, parse_target_timestamp

BASE_DIR = Path(__file__).resolve().parent

def _load_env_file():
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

_load_env_file()

TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"
TEMPLATES_DIR.mkdir(exist_ok=True)
STATIC_DIR.mkdir(exist_ok=True)

app = FastAPI(title="Profilent Mass Mail Sender", version="2.0.0")
app.add_middleware(GZipMiddleware, minimum_size=500)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

# Simple Admin session tokens (persisted across server reloads/restarts)
TOKENS_FILE = BASE_DIR / "data" / "active_tokens.json"

def _load_active_tokens() -> set:
    try:
        if TOKENS_FILE.exists():
            import json
            with open(TOKENS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    return set(data)
    except Exception:
        pass
    return set()

TOKEN_USERS_FILE = BASE_DIR / "data" / "token_users.json"

def _load_token_users() -> dict[str, dict]:
    try:
        if TOKEN_USERS_FILE.exists():
            import json
            with open(TOKEN_USERS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
    except Exception:
        pass
    return {}

def _save_active_tokens():
    try:
        import json
        TOKENS_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(TOKENS_FILE, "w", encoding="utf-8") as f:
            json.dump(list(ACTIVE_TOKENS), f)
        with open(TOKEN_USERS_FILE, "w", encoding="utf-8") as f:
            json.dump(TOKEN_USERS, f)
    except Exception:
        pass

ACTIVE_TOKENS = _load_active_tokens()
TOKEN_USERS: dict[str, dict] = _load_token_users()

def _get_username_from_auth(authorization: Optional[str]) -> str:
    if authorization and authorization.startswith("Bearer "):
        tok = authorization.split("Bearer ")[1].strip()
        u = TOKEN_USERS.get(tok)
        if u and u.get("username"):
            return u["username"]
    return "Admin"

# Models
class LoginRequest(BaseModel):
    username: str
    password: str

class RegisterRequest(BaseModel):
    full_name: Optional[str] = ""
    username: str
    email: Optional[str] = ""
    password: str

class SenderCreate(BaseModel):
    email: str
    display_name: Optional[str] = ""
    smtp_server: Optional[str] = "smtp.hostinger.com"
    smtp_port: Optional[int] = 465
    imap_server: Optional[str] = "imap.hostinger.com"
    imap_port: Optional[int] = 993
    sent_folder: Optional[str] = "INBOX.Sent"
    max_emails: Optional[int] = 200
    password: Optional[str] = ""
    signature: Optional[str] = ""
    is_active: Optional[bool] = True

class SenderUpdate(BaseModel):
    email: Optional[str] = None
    display_name: Optional[str] = None
    smtp_server: Optional[str] = None
    smtp_port: Optional[int] = None
    imap_server: Optional[str] = None
    imap_port: Optional[int] = None
    sent_folder: Optional[str] = None
    max_emails: Optional[int] = None
    password: Optional[str] = None
    signature: Optional[str] = None
    is_active: Optional[bool] = None

class TestConnectionRequest(BaseModel):
    password: Optional[str] = ""

class DraftModel(BaseModel):
    subject: str
    body: str
    signature: Optional[str] = ""

class ValidateRequest(BaseModel):
    emails: list[str]
    check_mx: Optional[bool] = True

class SenderLimitUpdate(BaseModel):
    max_emails: int

class BulkSendersRequest(BaseModel):
    senders: list[SenderCreate]

class SendRequest(BaseModel):
    type: str = "direct" # "direct" or "validated"
    sender_ids: list[str] = []
    sender_passwords: dict[str, str] = {}
    sender_batch_limits: dict[str, int] = {}
    recipients: list[dict] # [{"email": "...", "first_name": "...", "company_name": "..."}]
    group_id: Optional[str] = None
    group_name: Optional[str] = None
    subject: str
    body: str
    signature: Optional[str] = ""
    dry_run: bool = False
    session_name: Optional[str] = None
    pause_seconds: Optional[float] = 2.0
    is_follow_up: Optional[bool] = False
    is_follow_up: Optional[bool] = False
    follow_up_to: Optional[str] = None

class GroupCreateRequest(BaseModel):
    name: str
    contacts: list[dict]

class GroupUpdateRequest(BaseModel):
    name: Optional[str] = None
    contacts: Optional[list[dict]] = None

class CsvImportMappedRequest(BaseModel):
    group_name: str
    field_mapping: dict[str, str] # e.g. {"Email Address": "email", "First Name": "first_name"}
    rows: list[dict]

class ScheduleSendRequest(BaseModel):
    type: str = "direct"
    sender_ids: list[str] = []
    sender_passwords: dict[str, str] = {}
    sender_batch_limits: dict[str, int] = {}
    recipients: list[dict]
    group_id: Optional[str] = None
    group_name: Optional[str] = None
    subject: str
    body: str
    signature: Optional[str] = ""
    pause_seconds: Optional[float] = 2.0
    dry_run: bool = False
    session_name: Optional[str] = None
    scheduled_time: str # "YYYY-MM-DDTHH:MM" or "YYYY-MM-DD HH:MM"
    timezone: str = "UTC"
    is_follow_up: Optional[bool] = False
    follow_up_to: Optional[str] = None

class FollowUpRequest(BaseModel):
    parent_session_id: str
    subject: str
    body: str
    signature: Optional[str] = ""
    sender_ids: list[str] = []
    sender_passwords: dict[str, str] = {}
    pause_seconds: Optional[float] = 2.0
    dry_run: bool = False
    send_to: str = "all" # "all" or "sent_only"
    schedule: bool = False
    scheduled_time: Optional[str] = None
    timezone: Optional[str] = "UTC"

class NgrokStartRequest(BaseModel):
    port: Optional[int] = 8080
    authtoken: Optional[str] = None
    domain: Optional[str] = None

class NgrokConfigRequest(BaseModel):
    authtoken: Optional[str] = None
    auto_start: Optional[bool] = None
    custom_domain: Optional[str] = None

class UserCreateRequest(BaseModel):
    username: str
    password: str
    full_name: Optional[str] = ""
    email: Optional[str] = ""
    role: Optional[str] = "User"
    is_active: Optional[bool] = True

class UserUpdateRequest(BaseModel):
    username: Optional[str] = None
    password: Optional[str] = None
    full_name: Optional[str] = None
    email: Optional[str] = None
    role: Optional[str] = None
    is_active: Optional[bool] = None

# Auth dependency (Master Dashboard requires Admin Bearer token; Campaign section is open)
def verify_master_admin(authorization: Optional[str] = Header(None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Unauthorized: Please log in as Admin.")
    token = authorization.split("Bearer ")[1].strip()
    if token not in ACTIVE_TOKENS:
        raise HTTPException(status_code=401, detail="Session expired or invalid. Please log in again.")
    return True

def verify_admin():
    return True

# --------------------------------------------------
# FRONTEND ROOT ROUTE
# --------------------------------------------------
@app.get("/", response_class=HTMLResponse)
def index_page(request: Request):
    return templates.TemplateResponse(
        "index.html",
        {"request": request},
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"}
    )

# --------------------------------------------------
# AUTH ENDPOINTS
# --------------------------------------------------
@app.post("/api/register")
def register_user(req: RegisterRequest):
    """Allow a new user to self-register, save to Users DB, and open their own campaign workspace."""
    username = (req.username or "").strip()
    email = (req.email or "").strip().lower()
    password = (req.password or "").strip()
    if not username and email:
        username = email.split("@")[0]
    if not username:
        raise HTTPException(status_code=400, detail="Username is required.")
    if len(password) < 4:
        raise HTTPException(status_code=400, detail="Password must be at least 4 characters.")
    if email and any((u.get("email") or "").strip().lower() == email for u in get_users()):
        raise HTTPException(status_code=400, detail=f"Email '{email}' is already registered.")
    try:
        u = add_user({
            "username": username,
            "password": password,
            "full_name": (req.full_name or username).strip(),
            "email": email,
            "role": "User",
            "is_active": True,
        })
        user_info = {
            "id": u["id"],
            "username": u["username"],
            "email": u.get("email", ""),
            "role": u.get("role", "User"),
            "full_name": u.get("full_name", u["username"]),
        }
        token = str(uuid.uuid4())
        ACTIVE_TOKENS.add(token)
        TOKEN_USERS[token] = user_info
        _save_active_tokens()
        return {"success": True, "token": token, "user": user_info}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.post("/api/login")
def login(req: LoginRequest):
    user = authenticate_user(req.username, req.password)
    if user:
        token = str(uuid.uuid4())
        ACTIVE_TOKENS.add(token)
        TOKEN_USERS[token] = user
        _save_active_tokens()
        return {
            "success": True,
            "token": token,
            "user": user
        }
    raise HTTPException(status_code=401, detail="Invalid username or password.")

@app.post("/api/logout")
def logout(authorization: Optional[str] = Header(None)):
    if authorization and authorization.startswith("Bearer "):
        token = authorization.split("Bearer ")[1].strip()
        ACTIVE_TOKENS.discard(token)
        TOKEN_USERS.pop(token, None)
        _save_active_tokens()
    return {"success": True, "message": "Logged out successfully."}

@app.get("/api/me")
def check_me(authorization: Optional[str] = Header(None), auth: bool = Depends(verify_master_admin)):
    tok = authorization.split("Bearer ")[1].strip() if authorization and authorization.startswith("Bearer ") else ""
    user = TOKEN_USERS.get(tok) or {"username": "Admin", "role": "Administrator"}
    return {"authenticated": True, "user": user}

# --------------------------------------------------
# SENDER (FROM) IDS ENDPOINTS
# --------------------------------------------------
@app.get("/api/senders")
def list_senders(auth: bool = Depends(verify_admin)):
    senders = get_senders()
    # Mask passwords before sending to client
    safe_senders = []
    for s in senders:
        copy_s = dict(s)
        copy_s["has_password"] = bool(copy_s.get("password"))
        if "password" in copy_s:
            copy_s["password"] = "******" if copy_s["has_password"] else ""
        safe_senders.append(copy_s)
    return safe_senders

@app.post("/api/senders")
def create_new_sender(req: SenderCreate, auth: bool = Depends(verify_admin)):
    try:
        new_sender = add_sender(req.dict())
        safe = dict(new_sender)
        safe["has_password"] = bool(safe.get("password"))
        safe["password"] = "******" if safe["has_password"] else ""
        return {"success": True, "sender": safe}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.post("/api/senders/bulk")
def create_bulk_senders(req: BulkSendersRequest, auth: bool = Depends(verify_admin)):
    """Add multiple sender accounts at once, each with its own daily mail limit."""
    added = []
    skipped = []
    for item in req.senders:
        if not (item.email or "").strip():
            continue
        try:
            new_sender = add_sender(item.dict())
            safe = dict(new_sender)
            safe["has_password"] = bool(safe.get("password"))
            safe["password"] = "******" if safe["has_password"] else ""
            added.append(safe)
        except Exception as e:
            skipped.append({"email": item.email, "reason": str(e)})
    if not added and skipped:
        raise HTTPException(status_code=400, detail=skipped[0]["reason"])
    return {"success": True, "added_count": len(added), "added": added, "skipped": skipped}

@app.put("/api/senders/{sender_id}")
def edit_sender(sender_id: str, req: SenderUpdate, auth: bool = Depends(verify_admin)):
    try:
        data = {k: v for k, v in req.dict().items() if v is not None}
        updated = update_sender(sender_id, data)
        safe = dict(updated)
        safe["has_password"] = bool(safe.get("password"))
        safe["password"] = "******" if safe["has_password"] else ""
        return {"success": True, "sender": safe}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.put("/api/senders/{sender_id}/limit")
def set_sender_limit(sender_id: str, req: SenderLimitUpdate, auth: bool = Depends(verify_admin)):
    try:
        updated = update_sender_limit(sender_id, req.max_emails)
        safe = dict(updated)
        safe["has_password"] = bool(safe.get("password"))
        safe["password"] = "******" if safe["has_password"] else ""
        return {"success": True, "sender": safe}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.delete("/api/senders/{sender_id}")
def remove_sender(sender_id: str, auth: bool = Depends(verify_admin)):
    success = delete_sender(sender_id)
    if not success:
        raise HTTPException(status_code=404, detail="Sender not found.")
    return {"success": True, "message": "Sender deleted successfully."}

@app.post("/api/senders/{sender_id}/test")
def test_sender(sender_id: str, req: TestConnectionRequest, auth: bool = Depends(verify_admin)):
    senders = {s["id"]: s for s in get_senders()}
    if sender_id not in senders:
        raise HTTPException(status_code=404, detail="Sender not found.")
    sender = senders[sender_id]
    pwd = req.password or sender.get("password", "")
    if not pwd:
        raise HTTPException(status_code=400, detail="Password is required to test SMTP connection.")
    ok, msg = test_smtp_connection(sender, pwd)
    return {"success": ok, "message": msg}

# --------------------------------------------------
# DRAFT & MERGE PREVIEW
# --------------------------------------------------
@app.get("/api/draft")
def get_draft(auth: bool = Depends(verify_admin)):
    return get_saved_draft()

@app.post("/api/draft")
def update_draft(req: DraftModel, auth: bool = Depends(verify_admin)):
    save_draft(req.dict())
    return {"success": True, "message": "Draft saved."}

@app.post("/api/draft/preview")
def preview_email_render(req: dict, auth: bool = Depends(verify_admin)):
    subject_tpl = req.get("subject", "")
    body_tpl = req.get("body", "")
    signature = req.get("signature", "")
    contact = req.get("contact", {
        "email": "sample@business.com",
        "first_name": "Alex",
        "last_name": "Smith",
        "company_name": "Acme Services",
        "job_title": "Managing Director",
        "website": "acmeservices.com"
    })
    rendered_subject = personalize_text(subject_tpl, contact)
    rendered_body = personalize_text(body_tpl, contact)
    return {
        "subject": rendered_subject,
        "body": rendered_body,
        "signature": signature,
        "preview_html": f"{rendered_body}\n\n{signature}".replace("\n", "<br/>")
    }

# --------------------------------------------------
# CONTACTS & GROUPS MANAGEMENT
# --------------------------------------------------
@app.get("/api/contacts")
def list_contacts(auth: bool = Depends(verify_admin)):
    contacts = load_contacts_csv()
    return {"total": len(contacts), "contacts": contacts}

@app.get("/api/groups")
def list_groups(auth: bool = Depends(verify_admin)):
    return get_groups()

@app.get("/api/groups/{group_id}")
def view_group(group_id: str, auth: bool = Depends(verify_admin)):
    grp = get_group(group_id)
    if not grp:
        raise HTTPException(status_code=404, detail="Group not found.")
    return grp

@app.post("/api/groups")
def create_new_group(req: GroupCreateRequest, auth: bool = Depends(verify_admin)):
    if not req.name.strip():
        raise HTTPException(status_code=400, detail="Group name is required.")
    new_grp = create_group(req.name, req.contacts)
    return {"success": True, "group": new_grp}

@app.put("/api/groups/{group_id}")
def edit_group(group_id: str, req: GroupUpdateRequest, auth: bool = Depends(verify_admin)):
    try:
        updated = update_group(group_id, req.dict(exclude_unset=True))
        return {"success": True, "group": updated}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.delete("/api/groups/{group_id}")
def remove_group(group_id: str, auth: bool = Depends(verify_admin)):
    ok = delete_group(group_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Group not found.")
    return {"success": True, "message": "Group deleted."}

class CleanGroupRequest(BaseModel):
    invalid_emails: list[str] = []

@app.post("/api/groups/{group_id}/clean")
def clean_group_contacts(group_id: str, req: CleanGroupRequest, auth: bool = Depends(verify_admin)):
    """Remove invalid and bounced emails from a group so only validated emails remain."""
    grp = get_group(group_id)
    if not grp:
        raise HTTPException(status_code=404, detail="Group not found.")
    contacts = grp.get("contacts", [])
    before_count = len(contacts)

    to_remove = {e.strip().lower() for e in req.invalid_emails if e}
    # Also remove any bounced emails
    for c in contacts:
        em = (c.get("email") or "").strip().lower()
        if em and is_email_bounced(em):
            to_remove.add(em)

    if not req.invalid_emails and contacts:
        val_res = validate_emails_batch([c.get("email", "") for c in contacts], check_mx=True)
        for inv in val_res.get("invalid_emails", []):
            to_remove.add((inv.get("email") or "").strip().lower())

    updated = remove_emails_from_group(group_id, to_remove) or grp
    removed_count = before_count - len(updated.get("contacts", []))
    return {"success": True, "removed_count": removed_count, "group": updated}

@app.post("/api/contacts/csv-preview")
async def preview_csv_for_mapping(file: UploadFile = File(...), auth: bool = Depends(verify_admin)):
    content = await file.read()
    encodings = ("utf-8-sig", "utf-8", "cp1252", "latin1")
    text = None
    for enc in encodings:
        try:
            text = content.decode(enc)
            break
        except Exception:
            continue
    if text is None:
        text = content.decode("latin1", errors="replace")

    reader = csv.DictReader(io.StringIO(text))
    fieldnames = reader.fieldnames or []
    rows = list(reader)

    # Clean empty rows
    clean_rows = []
    for r in rows:
        cleaned = {k.strip(): (v or "").strip() for k, v in r.items() if k}
        if any(cleaned.values()):
            clean_rows.append(cleaned)

    return {
        "total_rows": len(clean_rows),
        "columns": [c.strip() for c in fieldnames if c and c.strip()],
        "preview_rows": clean_rows[:5],
        "all_rows": clean_rows
    }

@app.post("/api/contacts/import-mapped")
def import_mapped_csv_contacts(req: CsvImportMappedRequest, auth: bool = Depends(verify_admin)):
    """
    Imports contacts using custom field mapping and saves them into a named Group.
    Field mapping example: {"Email Address": "email", "First Name": "first_name", "Company": "company_name"}
    """
    if not req.group_name.strip():
        raise HTTPException(status_code=400, detail="Group name is required.")
    if not req.rows:
        raise HTTPException(status_code=400, detail="No rows provided to import.")

    # Invert mapping so we map CSV column -> target tool field
    # target tool fields: email, first_name, last_name, company_name, job_title, website
    mapped_contacts = []
    for row in req.rows:
        contact = {}
        for csv_col, tool_field in req.field_mapping.items():
            if not tool_field or tool_field == "ignore":
                continue
            val = row.get(csv_col, "").strip()
            contact[tool_field.lower()] = val
        if contact.get("email"):
            mapped_contacts.append(contact)

    if not mapped_contacts:
        raise HTTPException(status_code=400, detail="No contacts with valid email addresses found after applying field mapping.")

    new_group = create_group(req.group_name, mapped_contacts)
    return {
        "success": True,
        "message": f"Successfully created group '{new_group['name']}' with {new_group['contact_count']} contacts.",
        "group": new_group
    }

# --------------------------------------------------
# EMAIL VALIDATOR (RFC + DNS MX)
# --------------------------------------------------
def _filter_bounced_recipients(recipients: list[dict]) -> tuple[list[dict], list[str]]:
    """Filter out previously bounced emails in O(N) with a single bounced-set lookup."""
    bounced_set = {k.strip().lower() for k in get_bounced_emails().keys() if k}
    if not bounced_set:
        return recipients, []
    clean = []
    skipped = []
    for r in recipients:
        em = (r.get("email") or "").strip().lower()
        if em and em in bounced_set:
            skipped.append(em)
        else:
            clean.append(r)
    return clean, skipped

@app.get("/api/bounced-set")
def get_bounced_email_set(auth: bool = Depends(verify_admin)):
    """Return normalized list of previously bounced emails for fast client-side pre-filtering."""
    return {"emails": sorted({k.strip().lower() for k in get_bounced_emails().keys() if k})}

@app.post("/api/validate")
def validate_emails(req: ValidateRequest, auth: bool = Depends(verify_admin)):
    bounced_set = {k.strip().lower() for k in get_bounced_emails().keys() if k}
    non_bounced = []
    bounced_rejected = []
    for raw in req.emails:
        em = (raw or "").strip().lower()
        if em and em in bounced_set:
            bounced_rejected.append({
                "email": em,
                "status": "bounced",
                "is_valid": False,
                "reason": "Previously bounced (automatically rejected)",
                "mx_records": []
            })
        else:
            non_bounced.append(raw)

    results = validate_emails_batch(non_bounced, check_mx=req.check_mx) if non_bounced else {
        "valid_emails": [],
        "invalid_emails": [],
        "all_results": []
    }
    if bounced_rejected:
        results["invalid_emails"] = bounced_rejected + results.get("invalid_emails", [])
        results["all_results"] = bounced_rejected + results.get("all_results", [])
    return results

@app.post("/api/validate/export")
def export_validated_csv(req: ValidateRequest, auth: bool = Depends(verify_admin)):
    results = validate_emails_batch(req.emails, check_mx=req.check_mx)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Email", "Status", "Is Valid", "Reason", "MX Records"])
    for item in results["all_results"]:
        writer.writerow([
            item["email"],
            item["status"].upper(),
            "YES" if item["is_valid"] else "NO",
            item["reason"],
            "; ".join(item.get("mx_records", []))
        ])
    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=validated_emails.csv"}
    )

# --------------------------------------------------
# SENDING ENGINE (Direct Sent & Validated Sent)
# --------------------------------------------------
@app.post("/api/send")
def trigger_send(req: SendRequest, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    recipients = req.recipients
    if not recipients:
        raise HTTPException(status_code=400, detail="No recipients provided.")

    # Limit check: user requested 10-50 multiple or single
    if len(recipients) > 200:
        raise HTTPException(status_code=400, detail="Batch size exceeds safe limit (max 200 at a time).")

    # Always filter out previously bounced emails in a single lookup so they are never sent again
    recipients, bounced_skipped_list = _filter_bounced_recipients(recipients)
    bounced_skipped = len(bounced_skipped_list)
    if not recipients:
        raise HTTPException(status_code=400, detail="All selected recipient emails have previously bounced and are suppressed.")

    # If Validated Send, filter or validate
    valid_count = len(recipients)
    invalid_count = bounced_skipped
    if req.type == "validated":
        # Validate all first
        email_list = [r.get("email", "") for r in recipients]
        val_result = validate_emails_batch(email_list, check_mx=True)
        valid_set = {v["email"].strip().lower() for v in val_result["valid_emails"]}
        filtered_recipients = [r for r in recipients if (r.get("email") or "").strip().lower() in valid_set]
        invalid_recipients = [r for r in recipients if (r.get("email") or "").strip().lower() not in valid_set]

        valid_count = len(filtered_recipients)
        invalid_count = len(invalid_recipients) + bounced_skipped

        # Remove invalid/bounced emails from the saved group & record in Master Dashboard
        if invalid_recipients:
            record_invalid_emails(
                [{"email": r.get("email", ""), "reason": "Filtered during validated send"} for r in invalid_recipients],
                source=req.group_name or req.session_name or "Validated Send"
            )
            if req.group_id:
                remove_emails_from_group(req.group_id, {r.get("email", "") for r in invalid_recipients})

        if not filtered_recipients:
            raise HTTPException(status_code=400, detail="None of the provided recipient emails are valid.")
        recipients = filtered_recipients

    session_id = f"SES-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    senders = get_senders()
    primary_sender = senders[0]["email"] if senders else "default"

    session = create_session({
        "id": session_id,
        "name": req.session_name or f"Mailmerge Session ({req.type.title()} - {len(recipients)} To)",
        "type": req.type,
        "created_by": _get_username_from_auth(authorization),
        "sender_email": primary_sender,
        "subject": req.subject,
        "group_id": req.group_id,
        "group_name": req.group_name,
        "pause_seconds": req.pause_seconds or 2.0,
        "is_follow_up": req.is_follow_up or False,
        "follow_up_to": req.follow_up_to,
        "total_recipients": len(recipients) + invalid_count,
        "valid_count": valid_count,
        "invalid_count": invalid_count,
        "status": "in_progress",
        "sent_count": 0,
        "failed_count": 0,
        "details": []
    })

    # Start sending in background thread
    start_sending_background(
        session_id=session_id,
        sender_ids=req.sender_ids,
        recipients=recipients,
        subject_tpl=req.subject,
        body_tpl=req.body,
        signature=req.signature,
        dry_run=req.dry_run,
        pause_seconds=req.pause_seconds or 2.0,
        sender_passwords=req.sender_passwords,
        sender_batch_limits=req.sender_batch_limits
    )

    return {
        "success": True,
        "session_id": session_id,
        "message": f"Sending initiated for {len(recipients)} recipient(s).",
        "total": len(recipients),
        "valid_count": valid_count,
        "invalid_count": invalid_count
    }

@app.get("/api/send/status/{session_id}")
def get_send_status(session_id: str, auth: bool = Depends(verify_admin)):
    if session_id in ACTIVE_TASKS:
        return ACTIVE_TASKS[session_id]
    session = get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found.")
    return {
        "session_id": session["id"],
        "total": session["total_recipients"],
        "processed": session["sent_count"] + session["failed_count"],
        "sent": session["sent_count"],
        "failed": session["failed_count"],
        "status": session["status"],
        "logs": session.get("details", [])
    }

# --------------------------------------------------
# DASHBOARD MAILMERGE (Sessions & Analytics)
# --------------------------------------------------
@app.get("/api/dashboard/stats")
def get_dashboard_stats(scope: Optional[str] = None, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    sessions = get_sessions()
    if scope == "user":
        uname_l = _get_username_from_auth(authorization).strip().lower()
        sessions = [s for s in sessions if (s.get("created_by") or "admin").strip().lower() == uname_l]
    senders = get_senders()
    daily_counts = load_daily_counts()

    total_sent = sum(s.get("sent_count", 0) for s in sessions)
    total_failed = sum(s.get("failed_count", 0) for s in sessions)
    total_recipients = sum(s.get("total_recipients", 0) for s in sessions)
    total_valid = sum(s.get("valid_count", 0) for s in sessions)
    total_invalid = sum(s.get("invalid_count", 0) for s in sessions)

    success_rate = (total_sent / (total_sent + total_failed) * 100) if (total_sent + total_failed) > 0 else 100.0

    today_sent = sum(daily_counts.values())
    total_max_daily = sum(s.get("max_emails", 200) for s in senders)

    return {
        "total_sessions": len(sessions),
        "total_emails_sent": total_sent,
        "total_failed": total_failed,
        "success_rate": round(success_rate, 1),
        "today_sent": today_sent,
        "today_quota": total_max_daily,
        "active_senders_count": len([s for s in senders if s.get("is_active", True)]),
        "total_valid_verified": total_valid,
        "total_invalid_filtered": total_invalid
    }

@app.get("/api/dashboard/sessions")
def list_sessions(scope: Optional[str] = None, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    sessions = get_sessions()
    if scope == "user":
        uname_l = _get_username_from_auth(authorization).strip().lower()
        sessions = [s for s in sessions if (s.get("created_by") or "admin").strip().lower() == uname_l]
    return sessions

@app.get("/api/dashboard/sessions/{session_id}")
def view_session_detail(session_id: str, auth: bool = Depends(verify_admin)):
    session = get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found.")
    return session

@app.delete("/api/dashboard/sessions/{session_id}")
def delete_session_item(session_id: str, auth: bool = Depends(verify_admin)):
    ok = delete_session(session_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Session not found.")
    return {"success": True, "message": "Session deleted."}

@app.get("/api/dashboard/sessions/{session_id}/export")
def export_session_csv(session_id: str, auth: bool = Depends(verify_admin)):
    session = get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found.")

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Recipient", "Name", "Company", "Sender", "Status", "Details", "Timestamp"])
    for item in session.get("details", []):
        writer.writerow([
            item.get("recipient", ""),
            item.get("name", ""),
            item.get("company", ""),
            item.get("sender", session.get("sender_email", "")),
            item.get("status", "").upper(),
            item.get("details", ""),
            item.get("timestamp", "")
        ])
    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=session_{session_id}.csv"}
    )

# --------------------------------------------------
# SCHEDULER & TIMEZONES & FOLLOW-UPS
# --------------------------------------------------
@app.get("/api/timezones")
def list_timezones(auth: bool = Depends(verify_admin)):
    return get_all_timezones_list()

@app.get("/api/scheduled-jobs")
def list_scheduled_jobs(auth: bool = Depends(verify_admin)):
    return get_scheduled_jobs()

@app.post("/api/schedule")
def schedule_send_job(req: ScheduleSendRequest, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    try:
        ts = parse_target_timestamp(req.scheduled_time, req.timezone)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid scheduled time format or timezone: {e}")

    recipients, _bounced_skipped = _filter_bounced_recipients(req.recipients)
    if not recipients:
        raise HTTPException(status_code=400, detail="All selected recipient emails have previously bounced and are suppressed.")

    if req.type == "validated":
        email_list = [r.get("email", "") for r in recipients]
        val_result = validate_emails_batch(email_list, check_mx=True)
        valid_set = {v["email"].strip().lower() for v in val_result["valid_emails"]}
        invalid_emails = {r.get("email", "") for r in recipients if (r.get("email") or "").strip().lower() not in valid_set}
        if req.group_id and invalid_emails:
            remove_emails_from_group(req.group_id, invalid_emails)
        recipients = [r for r in recipients if (r.get("email") or "").strip().lower() in valid_set]
        if not recipients:
            raise HTTPException(status_code=400, detail="None of the provided recipient emails are valid.")

    job = create_scheduled_job({
        "session_name": req.session_name,
        "created_by": _get_username_from_auth(authorization),
        "type": req.type,
        "group_id": req.group_id,
        "group_name": req.group_name or "Custom Group",
        "sender_ids": req.sender_ids,
        "sender_passwords": req.sender_passwords,
        "sender_batch_limits": req.sender_batch_limits,
        "recipients": recipients,
        "subject": req.subject,
        "body": req.body,
        "signature": req.signature,
        "pause_seconds": req.pause_seconds or 2.0,
        "dry_run": req.dry_run,
        "scheduled_time_str": req.scheduled_time,
        "timezone": req.timezone,
        "target_timestamp": ts,
        "is_follow_up": req.is_follow_up or False,
        "follow_up_to": req.follow_up_to
    })
    return {"success": True, "job": job}

@app.delete("/api/scheduled-jobs/{job_id}")
def cancel_job(job_id: str, auth: bool = Depends(verify_admin)):
    ok = cancel_scheduled_job(job_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Job not found or cannot be cancelled.")
    return {"success": True, "message": "Scheduled job cancelled."}

@app.post("/api/follow-up")
def create_follow_up(req: FollowUpRequest, auth: bool = Depends(verify_admin)):
    parent = get_session(req.parent_session_id)
    if not parent:
        raise HTTPException(status_code=404, detail="Parent session not found.")

    details = parent.get("details", [])
    recipients = []
    seen = set()
    for d in details:
        r_email = (d.get("recipient") or "").strip().lower()
        if not r_email or r_email in seen:
            continue
        if req.send_to == "sent_only" and d.get("status") != "sent":
            continue
        seen.add(r_email)
        recipients.append({
            "email": r_email,
            "first_name": (d.get("name") or "").split(" ")[0],
            "last_name": " ".join((d.get("name") or "").split(" ")[1:]),
            "company_name": d.get("company", "")
        })

    # Check active in-memory task logs if details not flushed yet
    if not recipients and req.parent_session_id in ACTIVE_TASKS:
        active = ACTIVE_TASKS[req.parent_session_id]
        for d in active.get("logs", []):
            r_email = (d.get("recipient") or "").strip().lower()
            if not r_email or r_email in seen:
                continue
            if req.send_to == "sent_only" and d.get("status") != "sent":
                continue
            seen.add(r_email)
            recipients.append({
                "email": r_email,
                "first_name": (d.get("name") or "").split(" ")[0],
                "last_name": " ".join((d.get("name") or "").split(" ")[1:]),
                "company_name": d.get("company", "")
            })

    # Fallback to group contacts if group_id is associated
    if not recipients and parent.get("group_id"):
        grp = get_group(parent["group_id"])
        if grp and grp.get("contacts"):
            for c in grp["contacts"]:
                c_email = (c.get("email") or "").strip().lower()
                if c_email and c_email not in seen:
                    seen.add(c_email)
                    recipients.append({
                        "email": c_email,
                        "first_name": c.get("first_name", ""),
                        "last_name": c.get("last_name", ""),
                        "company_name": c.get("company_name", "")
                    })

    # Exclude any previously bounced emails from follow-ups in a single lookup
    recipients, _bounced_skipped = _filter_bounced_recipients(recipients)

    if not recipients:
        raise HTTPException(status_code=400, detail="No recipients match the follow-up criteria.")

    session_name = f"Follow-up: {parent.get('name', parent['id'])}"
    senders = get_senders()
    sender_ids = req.sender_ids if req.sender_ids else ([s["id"] for s in senders] if senders else [])

    if req.schedule and req.scheduled_time:
        ts = parse_target_timestamp(req.scheduled_time, req.timezone or "UTC")
        job = create_scheduled_job({
            "session_name": session_name,
            "type": "direct",
            "group_id": parent.get("group_id"),
            "group_name": parent.get("group_name", "Follow-up Group"),
            "sender_ids": sender_ids,
            "sender_passwords": req.sender_passwords,
            "recipients": recipients,
            "subject": req.subject,
            "body": req.body,
            "signature": req.signature,
            "pause_seconds": req.pause_seconds or 2.0,
            "dry_run": req.dry_run,
            "scheduled_time_str": req.scheduled_time,
            "timezone": req.timezone or "UTC",
            "target_timestamp": ts,
            "is_follow_up": True,
            "follow_up_to": req.parent_session_id
        })
        return {"success": True, "scheduled": True, "job": job}
    else:
        new_session_id = f"SES-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        primary_sender = parent.get("sender_email") or (senders[0]["email"] if senders else "default")
        create_session({
            "id": new_session_id,
            "name": session_name,
            "type": "direct",
            "sender_email": primary_sender,
            "subject": req.subject,
            "group_id": parent.get("group_id"),
            "group_name": parent.get("group_name"),
            "pause_seconds": req.pause_seconds or 2.0,
            "is_follow_up": True,
            "follow_up_to": req.parent_session_id,
            "total_recipients": len(recipients),
            "valid_count": len(recipients),
            "invalid_count": 0,
            "status": "in_progress",
            "sent_count": 0,
            "failed_count": 0,
            "details": []
        })

        start_sending_background(
            session_id=new_session_id,
            sender_ids=sender_ids,
            recipients=recipients,
            subject_tpl=req.subject,
            body_tpl=req.body,
            signature=req.signature,
            dry_run=req.dry_run,
            pause_seconds=req.pause_seconds or 2.0,
            sender_passwords=req.sender_passwords
        )

        return {"success": True, "scheduled": False, "session_id": new_session_id, "recipients_count": len(recipients)}

# --------------------------------------------------
# NGROK TUNNEL CONTROLS
# --------------------------------------------------
@app.on_event("startup")
def startup_event():
    start_scheduler()
    ngrok_manager.auto_start_if_configured(8080)
    st = mongo_store.get_mongo_status()
    if st["connected"]:
        print(f"[MONGO] Connected to MongoDB Atlas database '{st['database']}'.")
    else:
        print(f"[MONGO] Using local JSON fallback (MongoDB Atlas unavailable: {st['error']}).")

@app.get("/api/mongo/status")
def mongo_status(auth: bool = Depends(verify_admin)):
    return mongo_store.get_mongo_status()

class ValidateCommitRequest(BaseModel):
    group_id: Optional[str] = None
    group_name: Optional[str] = None
    campaign_name: Optional[str] = None
    contacts: list[dict] = []
    valid_emails: list[dict] = []
    invalid_emails: list[dict] = []

@app.post("/api/validate/commit")
def commit_validation_results(req: ValidateCommitRequest, auth: bool = Depends(verify_admin)):
    """
    Save validated emails in DB + a separate Validated Contact Group,
    remove invalid emails from source group, and record invalid emails in Master Dashboard.
    """
    source_label = req.campaign_name or req.group_name or "Email Validator"
    valid_set = {(v.get("email") or "").strip().lower() for v in req.valid_emails if v.get("email")}
    invalid_set = {(i.get("email") or "").strip().lower() for i in req.invalid_emails if i.get("email")}

    # 1. Save validated emails in DB
    if req.valid_emails:
        record_validated_emails(req.valid_emails, source=source_label)

    # 2. Save validated contacts into a separate group
    valid_contacts = [
        c for c in req.contacts
        if (c.get("email") or "").strip().lower() in valid_set
    ]
    if not valid_contacts and valid_set:
        valid_contacts = [{"email": em} for em in sorted(valid_set)]
    validated_group = upsert_validated_group(source_label, valid_contacts) if valid_contacts else None

    # 3. Remove invalid & bounced emails from source group
    if req.group_id and invalid_set:
        remove_emails_from_group(req.group_id, invalid_set)

    return {
        "success": True,
        "validated_group": validated_group,
        "valid_recorded": len(req.valid_emails),
        "invalid_removed": len(req.invalid_emails)
    }

@app.get("/api/master/suppression")
def get_master_suppression(auth: bool = Depends(verify_master_admin)):
    """Return all invalid, bounced, and validated emails for the Master Dashboard."""
    invalid_list = list(get_invalid_emails().values())
    bounced_list = list(get_bounced_emails().values())
    validated_list = list(get_validated_emails().values())
    return {
        "invalid_emails": sorted(invalid_list, key=lambda x: x.get("recorded_at", ""), reverse=True),
        "bounced_emails": sorted(bounced_list, key=lambda x: x.get("bounced_at", ""), reverse=True),
        "validated_emails": sorted(validated_list, key=lambda x: x.get("validated_at", ""), reverse=True),
        "validated_count": len(validated_list)
    }

@app.delete("/api/master/emails/{category}")
def clear_master_emails(category: str, auth: bool = Depends(verify_master_admin)):
    """Clear all emails in a Master Dashboard category (invalid, bounced, validated)."""
    if category not in ("invalid", "bounced", "validated"):
        raise HTTPException(status_code=400, detail="Invalid category.")
    delete_master_email(category, None)
    return {"success": True, "category": category}

@app.delete("/api/master/emails/{category}/{email:path}")
def remove_single_master_email(category: str, email: str, auth: bool = Depends(verify_master_admin)):
    """Delete a single email from a Master Dashboard category (invalid, bounced, validated)."""
    if category not in ("invalid", "bounced", "validated"):
        raise HTTPException(status_code=400, detail="Invalid category.")
    removed = delete_master_email(category, email)
    if not removed:
        raise HTTPException(status_code=404, detail="Email not found.")
    return {"success": True, "category": category, "email": email}

@app.get("/api/users")
def list_users(auth: bool = Depends(verify_master_admin)):
    """List all users with per-user campaign counts (working and made)."""
    users = get_users()
    sessions = get_sessions()
    jobs = get_scheduled_jobs()

    enriched = []
    for u in users:
        uname_l = (u.get("username") or "").strip().lower()
        user_sessions = [
            s for s in sessions
            if (s.get("created_by") or "admin").strip().lower() == uname_l
        ]
        user_jobs = [
            j for j in jobs
            if (j.get("created_by") or "admin").strip().lower() == uname_l
        ]
        working_sessions = sum(1 for s in user_sessions if s.get("status") == "in_progress")
        working_jobs = sum(1 for j in user_jobs if j.get("status") in ("scheduled", "in_progress"))
        campaigns_working = working_sessions + working_jobs
        campaigns_made = len(user_sessions) + sum(1 for j in user_jobs if j.get("status") == "scheduled")

        enriched.append({
            "id": u["id"],
            "username": u["username"],
            "full_name": u.get("full_name", u["username"]),
            "email": u.get("email", ""),
            "role": u.get("role", "User"),
            "is_active": u.get("is_active", True),
            "created_at": u.get("created_at", ""),
            "campaigns_working": campaigns_working,
            "campaigns_made": campaigns_made,
        })
    return enriched

@app.post("/api/users")
def create_user_endpoint(req: UserCreateRequest, auth: bool = Depends(verify_master_admin)):
    try:
        u = add_user(req.dict())
        safe_u = {k: v for k, v in u.items() if k != "password"}
        return {"success": True, "user": safe_u}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.get("/api/users/{user_id}/details")
def get_user_details(user_id: str, auth: bool = Depends(verify_master_admin)):
    """Return user details and all campaign sessions & scheduled jobs created by that user."""
    users = get_users()
    target = next((u for u in users if u["id"] == user_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")

    uname_l = (target.get("username") or "").strip().lower()
    sessions = get_sessions()
    jobs = get_scheduled_jobs()

    user_sessions = [
        {
            "id": s.get("id"),
            "name": s.get("name"),
            "type": s.get("type", "direct"),
            "sender_email": s.get("sender_email", ""),
            "group_name": s.get("group_name"),
            "total_recipients": s.get("total_recipients", 0),
            "sent_count": s.get("sent_count", 0),
            "failed_count": s.get("failed_count", 0),
            "status": s.get("status", "completed"),
            "created_at": s.get("created_at", ""),
        }
        for s in sessions
        if (s.get("created_by") or "admin").strip().lower() == uname_l
    ]
    user_jobs = [
        {
            "id": j.get("id"),
            "session_name": j.get("session_name") or j.get("group_name") or "Scheduled Campaign",
            "group_name": j.get("group_name", ""),
            "scheduled_time_str": j.get("scheduled_time_str", ""),
            "timezone": j.get("timezone", "UTC"),
            "recipients_count": len(j.get("recipients") or []),
            "status": j.get("status", "scheduled"),
        }
        for j in jobs
        if (j.get("created_by") or "admin").strip().lower() == uname_l
    ]

    working_count = sum(1 for s in user_sessions if s["status"] == "in_progress") + sum(1 for j in user_jobs if j["status"] in ("scheduled", "in_progress"))
    made_count = len(user_sessions) + sum(1 for j in user_jobs if j["status"] == "scheduled")

    return {
        "user": {
            "id": target["id"],
            "username": target["username"],
            "full_name": target.get("full_name", target["username"]),
            "email": target.get("email", ""),
            "role": target.get("role", "User"),
            "is_active": target.get("is_active", True),
            "created_at": target.get("created_at", ""),
            "campaigns_working": working_count,
            "campaigns_made": made_count,
        },
        "sessions": user_sessions,
        "scheduled_jobs": user_jobs,
    }

@app.put("/api/users/{user_id}")
def update_user_endpoint(user_id: str, req: UserUpdateRequest, auth: bool = Depends(verify_master_admin)):
    try:
        u = update_user(user_id, req.dict(exclude_unset=True))
        safe_u = {k: v for k, v in u.items() if k != "password"}
        return {"success": True, "user": safe_u}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.delete("/api/users/{user_id}")
def delete_user_endpoint(user_id: str, auth: bool = Depends(verify_master_admin)):
    try:
        ok = delete_user(user_id)
        if not ok:
            raise HTTPException(status_code=404, detail="User not found.")
        return {"success": True, "message": "User deleted."}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.get("/api/master/overview")
def get_master_overview(auth: bool = Depends(verify_master_admin)):
    """Return every single piece of project information for the Master Dashboard."""
    sessions = get_sessions()
    senders = get_senders()
    groups = get_groups()
    jobs = get_scheduled_jobs()
    invalid_list = sorted(list(get_invalid_emails().values()), key=lambda x: x.get("recorded_at", ""), reverse=True)
    bounced_list = sorted(list(get_bounced_emails().values()), key=lambda x: x.get("bounced_at", ""), reverse=True)
    validated_list = sorted(list(get_validated_emails().values()), key=lambda x: x.get("validated_at", ""), reverse=True)

    total_sent = sum(s.get("sent_count", 0) for s in sessions)
    total_failed = sum(s.get("failed_count", 0) for s in sessions)
    success_rate = round((total_sent / (total_sent + total_failed) * 100), 1) if (total_sent + total_failed) > 0 else 100.0
    today_sent = sum(s.get("sent_today", 0) for s in senders)
    today_quota = sum(s.get("max_emails", 200) for s in senders)
    total_contacts = sum(g.get("contact_count", len(g.get("contacts", []))) for g in groups)

    safe_senders = []
    for s in senders:
        safe = dict(s)
        safe["has_password"] = bool(safe.get("password"))
        safe.pop("password", None)
        safe_senders.append(safe)

    return {
        "summary": {
            "total_sessions": len(sessions),
            "total_sent": total_sent,
            "total_failed": total_failed,
            "success_rate": success_rate,
            "total_senders": len(senders),
            "today_sent": today_sent,
            "today_quota": today_quota,
            "total_groups": len(groups),
            "total_contacts": total_contacts,
            "scheduled_jobs_count": len([j for j in jobs if j.get("status") == "scheduled"]),
            "validated_count": len(validated_list),
            "invalid_count": len(invalid_list),
            "bounced_count": len(bounced_list)
        },
        "mongo_status": mongo_store.get_mongo_status(),
        "ngrok_status": ngrok_manager.get_status(),
        "senders": safe_senders,
        "groups": [
            {
                "id": g["id"],
                "name": g.get("name", ""),
                "contact_count": g.get("contact_count", len(g.get("contacts", []))),
                "is_validated_group": bool(g.get("is_validated_group", False)),
                "created_at": g.get("created_at"),
                "last_sent_at": g.get("last_sent_at"),
                "last_session_id": g.get("last_session_id")
            }
            for g in groups
        ],
        "sessions": sessions[:50],
        "scheduled_jobs": jobs[:50],
        "invalid_emails": invalid_list,
        "bounced_emails": bounced_list,
        "validated_emails": validated_list
    }

@app.get("/api/ngrok/status")
def get_ngrok_status(auth: bool = Depends(verify_admin)):
    return ngrok_manager.get_status()

@app.post("/api/ngrok/start")
def start_ngrok_tunnel(req: NgrokStartRequest, auth: bool = Depends(verify_admin)):
    result = ngrok_manager.start_tunnel(
        port=req.port or 8080,
        authtoken=req.authtoken,
        domain=req.domain
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "Failed to start ngrok tunnel"))
    return result

@app.post("/api/ngrok/stop")
def stop_ngrok_tunnel(auth: bool = Depends(verify_admin)):
    result = ngrok_manager.stop_tunnel()
    return result

@app.post("/api/ngrok/config")
def update_ngrok_config(req: NgrokConfigRequest, auth: bool = Depends(verify_admin)):
    cfg = ngrok_manager.get_config()
    if req.authtoken is not None:
        cfg["authtoken"] = req.authtoken.strip()
        if req.authtoken.strip():
            ngrok_manager.set_authtoken(req.authtoken.strip())
    if req.auto_start is not None:
        cfg["auto_start"] = bool(req.auto_start)
    if req.custom_domain is not None:
        cfg["custom_domain"] = req.custom_domain.strip()
    ngrok_manager.save_config(cfg)
    return {"success": True, "config": cfg}

if __name__ == "__main__":
    import argparse
    import uvicorn
    default_port = int(os.environ.get("PORT", 8080))
    default_host = os.environ.get("HOST", "0.0.0.0")
    parser = argparse.ArgumentParser(description="Profilent Mass Mail Sender")
    parser.add_argument("--port", type=int, default=default_port, help=f"Server port (default {default_port})")
    parser.add_argument("--ngrok", action="store_true", help="Launch public ngrok tunnel automatically")
    parser.add_argument("--token", type=str, default=None, help="Ngrok authtoken")
    args = parser.parse_args()

    if args.token:
        ngrok_manager.set_authtoken(args.token)

    if args.ngrok:
        print("[NGROK] Starting tunnel on port", args.port)
        tunnel_res = ngrok_manager.start_tunnel(port=args.port)
        if tunnel_res.get("success"):
            print("\n" + "=" * 60)
            print(f"🚀 NGROK PUBLIC URL: {tunnel_res['public_url']}")
            print("=" * 60 + "\n")
        else:
            print(f"[NGROK] Warning: {tunnel_res.get('error')}\n")

    uvicorn.run("app:app", host=default_host, port=args.port, reload=True)
