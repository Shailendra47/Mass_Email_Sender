import base64
import csv
import io
import json
import os
import re
import tempfile
import time
import uuid
from datetime import datetime, date, timezone, timedelta
from typing import Optional
from fastapi import FastAPI, HTTPException, Depends, Header, UploadFile, File, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse, Response, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from pathlib import Path

from databases.data_manager import (
    get_senders, get_senders_for_user, add_sender, update_sender, update_sender_for_user,
    delete_sender, delete_sender_for_user, update_sender_limit,
    get_sessions, get_session, create_session, update_session, delete_session,
    load_daily_counts, load_contacts_csv, get_saved_draft, save_draft,
    get_groups, get_group, create_group, update_group, delete_group, save_groups,
    remove_emails_from_group, is_email_bounced, get_bounced_emails,
    get_invalid_emails, record_invalid_emails, get_validated_emails,
    record_validated_emails, upsert_validated_group, delete_master_email, upsert_master_email,
    get_scheduled_jobs, create_scheduled_job, update_scheduled_job, save_scheduled_jobs, cancel_scheduled_job,
    get_users, add_user, update_user, delete_user, authenticate_user,
    get_crm_leads, upsert_crm_lead, delete_crm_leads,
    get_campaigns, upsert_campaign, delete_campaign,
    get_email_templates, upsert_email_template, delete_email_template,
    get_unsubscribed_emails, add_unsubscribed_email, is_email_unsubscribed,
    get_tracking_events, record_tracking_event,
    now_text, today_text, prune_contacts_csv_to_validated, filter_and_dedupe_rows,
    get_cached_replies, save_cached_replies,
)
from validator_engine import (
    validate_emails_batch, validate_single_email,
    VALIDATION_TASKS, start_validation_background,
)
from email_engine import (
    ACTIVE_TASKS, start_sending_background, cancel_sending_task, test_smtp_connection,
    personalize_text, make_email_message, fetch_inbox_replies, send_reply_email,
    verify_unsubscribe_token, build_unsubscribe_url,
)
import ngrok_manager
from databases import mongo_store
from middleware.http_middleware import register_middlewares
from middleware.auth import (
    ACTIVE_TOKENS, TOKEN_USERS, TOKEN_EXPIRY, _LOGIN_FAILURES,
    _register_token, _revoke_token, _is_token_valid,
    _get_username_from_auth, _is_admin_user_dict, _is_admin_auth,
    verify_master_admin, verify_user, verify_admin,
    _login_rate_key, _is_login_rate_limited, _record_login_failure, _clear_login_failures,
)
from scheduler_engine import start_scheduler, get_all_timezones_list, parse_target_timestamp

BASE_DIR = Path(__file__).resolve().parent.parent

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

FRONTEND_DIR = BASE_DIR / "frontend"
TEMPLATES_DIR = FRONTEND_DIR / "templates"
STATIC_DIR = FRONTEND_DIR / "static"
TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
STATIC_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="Profilent Mass Mail Sender", version="2.0.0")
register_middlewares(app)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

# Models
class LoginRequest(BaseModel):
    username: str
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
    min_delay_sec: Optional[float] = 2.0
    max_delay_sec: Optional[float] = 5.0
    warmup_enabled: Optional[bool] = False
    warmup_daily_increment: Optional[int] = 10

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
    min_delay_sec: Optional[float] = None
    max_delay_sec: Optional[float] = None
    warmup_enabled: Optional[bool] = None
    warmup_daily_increment: Optional[int] = None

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
    attachments: list[dict] = []
    is_follow_up: Optional[bool] = False
    follow_up_to: Optional[str] = None
    track_opens: Optional[bool] = False
    track_clicks: Optional[bool] = False
    followup_steps: list[dict] = []
    ab_enabled: Optional[bool] = False
    subject_b: Optional[str] = ""
    body_b: Optional[str] = ""
    business_hours_only: Optional[bool] = False

class GroupCreateRequest(BaseModel):
    name: str
    contacts: list[dict]

class GroupUpdateRequest(BaseModel):
    name: Optional[str] = None
    contacts: Optional[list[dict]] = None
    assigned_users: Optional[list[str]] = None

class AssignUserGroupsRequest(BaseModel):
    group_ids: list[str] = []

class CsvImportMappedRequest(BaseModel):
    group_name: str
    field_mapping: dict[str, str] # e.g. {"Email Address": "email", "First Name": "first_name"}
    rows: list[dict] = []
    upload_id: Optional[str] = None
    manual_contacts: list[dict] = []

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
    attachments: list[dict] = []
    is_follow_up: Optional[bool] = False
    follow_up_to: Optional[str] = None
    track_opens: Optional[bool] = False
    track_clicks: Optional[bool] = False
    followup_steps: list[dict] = []
    ab_enabled: Optional[bool] = False
    subject_b: Optional[str] = ""
    body_b: Optional[str] = ""
    business_hours_only: Optional[bool] = False

class FollowUpRequest(BaseModel):
    parent_session_id: str
    subject: str
    body: str
    signature: Optional[str] = ""
    sender_ids: list[str] = []
    sender_passwords: dict[str, str] = {}
    pause_seconds: Optional[float] = 2.0
    dry_run: bool = False
    send_to: str = "all" # "all", "sent_only", or "unsent_only"
    exclude_replied: Optional[bool] = True
    track_opens: Optional[bool] = False
    track_clicks: Optional[bool] = False
    business_hours_only: Optional[bool] = False
    schedule: bool = False
    scheduled_time: Optional[str] = None
    timezone: Optional[str] = "UTC"

class NgrokStartRequest(BaseModel):
    port: Optional[int] = 5000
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

class UserCampaignRequest(BaseModel):
    name: str
    sender_email: Optional[str] = ""
    group_name: Optional[str] = ""
    subject: Optional[str] = ""
    status: Optional[str] = "in_progress"
    total_recipients: Optional[int] = 0
    scheduled_time_str: Optional[str] = None

class ReplySendRequest(BaseModel):
    sender_id: str
    to_email: str
    subject: str
    body: str
    in_reply_to: Optional[str] = ""
    password: Optional[str] = ""

class CrmLeadUpdateRequest(BaseModel):
    stage: Optional[str] = None
    notes: Optional[str] = None
    name: Optional[str] = None
    company: Optional[str] = None
    job_title: Optional[str] = None
    phone: Optional[str] = None
    linkedin: Optional[str] = None
    tags: Optional[str] = None
    warmth: Optional[str] = None
    deal_value: Optional[str] = None
    next_follow_up: Optional[str] = None

class CrmLeadCreateRequest(BaseModel):
    email: str
    name: Optional[str] = ""
    company: Optional[str] = ""
    job_title: Optional[str] = ""
    phone: Optional[str] = ""
    linkedin: Optional[str] = ""
    tags: Optional[str] = ""
    warmth: Optional[str] = "Warm"
    deal_value: Optional[str] = ""
    next_follow_up: Optional[str] = ""
    stage: Optional[str] = "New"
    notes: Optional[str] = ""

class CrmBulkActionRequest(BaseModel):
    emails: list[str]
    action: str # "stage", "tag", "delete"
    value: Optional[str] = ""

# --------------------------------------------------
# FRONTEND ROOT ROUTE
# --------------------------------------------------
@app.get("/api/dev/version")
def get_dev_asset_version():
    """Return latest mtime signature of frontend assets for automatic browser live-reload."""
    watched = [
        TEMPLATES_DIR / "index.html",
        STATIC_DIR / "js" / "app.js",
        STATIC_DIR / "js" / "modules" / "database_modal.js",
        STATIC_DIR / "js" / "modules" / "outreach_enhancements.js",
        STATIC_DIR / "css" / "outlook.css",
    ]
    mtimes = []
    for p in watched:
        try:
            mtimes.append(str(p.stat().st_mtime_ns))
        except Exception:
            mtimes.append("0")
    return {"version": "-".join(mtimes)}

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
@app.post("/api/login")
def login(req: LoginRequest, request: Request):
    rate_key = _login_rate_key(request, req.username)
    if _is_login_rate_limited(rate_key):
        raise HTTPException(
            status_code=429,
            detail="Too many failed login attempts. Please wait 5 minutes before trying again.",
        )
    user = authenticate_user(req.username, req.password)
    if user:
        _clear_login_failures(rate_key)
        token = str(uuid.uuid4())
        _register_token(token, user)
        return {
            "success": True,
            "token": token,
            "user": user
        }
    _record_login_failure(rate_key)
    if (req.username or "").strip().lower() != "admin" and mongo_store.get_db() is None:
        raise HTTPException(
            status_code=503,
            detail="Cannot connect to MongoDB Atlas to verify user credentials. Please whitelist your current IP in MongoDB Atlas Network Access."
        )
    raise HTTPException(status_code=401, detail="Invalid username or password.")

@app.post("/api/logout")
def logout(authorization: Optional[str] = Header(None)):
    if authorization and authorization.startswith("Bearer "):
        token = authorization.split("Bearer ")[1].strip()
        _revoke_token(token)
    return {"success": True, "message": "Logged out successfully."}

@app.get("/api/me")
def check_me(authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    tok = authorization.split("Bearer ")[1].strip() if authorization and authorization.startswith("Bearer ") else ""
    user = TOKEN_USERS.get(tok) or {"username": "Admin", "role": "Administrator"}
    return {"authenticated": True, "user": user}

# --------------------------------------------------
# SENDER (FROM) IDS ENDPOINTS
# --------------------------------------------------
def _sanitize_sender(s: dict) -> dict:
    copy_s = {k: v for k, v in s.items() if k not in ("user_overrides", "hidden_for")}
    copy_s["has_password"] = bool(copy_s.get("password"))
    if "password" in copy_s:
        copy_s["password"] = "******" if copy_s["has_password"] else ""
    return copy_s


@app.get("/api/senders")
def list_senders(authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    uname = _get_username_from_auth(authorization)
    is_admin = _is_admin_auth(authorization)
    senders = get_senders_for_user(uname, is_admin=is_admin)
    return [_sanitize_sender(s) for s in senders]

@app.post("/api/senders")
def create_new_sender(req: SenderCreate, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    try:
        payload = req.dict()
        payload["created_by"] = "Admin" if _is_admin_auth(authorization) else _get_username_from_auth(authorization)
        new_sender = add_sender(payload)
        return {"success": True, "sender": _sanitize_sender(new_sender)}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.post("/api/senders/bulk")
def create_bulk_senders(req: BulkSendersRequest, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    """Add multiple sender accounts at once, each with its own daily mail limit."""
    added = []
    skipped = []
    owner = "Admin" if _is_admin_auth(authorization) else _get_username_from_auth(authorization)
    for item in req.senders:
        if not (item.email or "").strip():
            continue
        try:
            payload = item.dict()
            payload["created_by"] = owner
            new_sender = add_sender(payload)
            added.append(_sanitize_sender(new_sender))
        except Exception as e:
            skipped.append({"email": item.email, "reason": str(e)})
    if not added and skipped:
        raise HTTPException(status_code=400, detail=skipped[0]["reason"])
    return {"success": True, "added_count": len(added), "added": added, "skipped": skipped}

@app.put("/api/senders/{sender_id}")
def edit_sender(sender_id: str, req: SenderUpdate, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    try:
        data = {k: v for k, v in req.dict().items() if v is not None}
        updated = update_sender_for_user(
            sender_id,
            data,
            username=_get_username_from_auth(authorization),
            is_admin=_is_admin_auth(authorization),
        )
        return {"success": True, "sender": _sanitize_sender(updated)}
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.put("/api/senders/{sender_id}/limit")
def set_sender_limit(sender_id: str, req: SenderLimitUpdate, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    try:
        updated = update_sender_for_user(
            sender_id,
            {"max_emails": max(0, int(req.max_emails))},
            username=_get_username_from_auth(authorization),
            is_admin=_is_admin_auth(authorization),
        )
        return {"success": True, "sender": _sanitize_sender(updated)}
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.delete("/api/senders/{sender_id}")
def remove_sender(sender_id: str, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    try:
        success = delete_sender_for_user(
            sender_id,
            username=_get_username_from_auth(authorization),
            is_admin=_is_admin_auth(authorization),
        )
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    if not success:
        raise HTTPException(status_code=404, detail="Sender not found.")
    return {"success": True, "message": "Sender deleted successfully."}

@app.post("/api/senders/{sender_id}/test")
def test_sender(sender_id: str, req: TestConnectionRequest, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    senders = {s["id"]: s for s in get_senders_for_user(_get_username_from_auth(authorization), is_admin=_is_admin_auth(authorization))}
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

def _user_can_access_group(grp: dict, username: str) -> bool:
    uname_l = (username or "").strip().lower()
    if not uname_l:
        return False
    if (grp.get("created_by") or "admin").strip().lower() == uname_l:
        return True
    assigned = grp.get("assigned_users") or []
    return any(str(u).strip().lower() == uname_l for u in assigned)


@app.get("/api/groups")
def list_groups(
    summary: bool = False,
    q: Optional[str] = None,
    page: Optional[int] = None,
    limit: Optional[int] = None,
    authorization: Optional[str] = Header(None),
    auth: bool = Depends(verify_admin),
):
    groups = get_groups()
    if _is_admin_auth(authorization):
        if not groups:
            groups = [create_group("Default Prospects", [], created_by="Admin")]
    else:
        uname = _get_username_from_auth(authorization).strip()
        groups = [g for g in groups if _user_can_access_group(g, uname)]
        if not groups:
            groups = [create_group("Default Prospects", [], created_by=uname)]

    if q and q.strip():
        ql = q.strip().lower()
        groups = [g for g in groups if ql in (g.get("name") or "").lower()]

    if page is not None and limit is not None and limit > 0:
        start = max(0, (max(1, page) - 1) * limit)
        groups = groups[start:start + limit]

    if summary:
        return [
            {k: v for k, v in g.items() if k != "contacts"}
            for g in groups
        ]
    return groups

@app.get("/api/groups/{group_id}")
def view_group(group_id: str, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    grp = get_group(group_id)
    if not grp:
        raise HTTPException(status_code=404, detail="Group not found.")
    if not _is_admin_auth(authorization) and not _user_can_access_group(grp, _get_username_from_auth(authorization)):
        raise HTTPException(status_code=403, detail="Access denied to this group.")
    return grp

@app.post("/api/groups")
def create_new_group(req: GroupCreateRequest, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    if not req.name.strip():
        raise HTTPException(status_code=400, detail="Group name is required.")
    try:
        new_grp = create_group(req.name, req.contacts, created_by=_get_username_from_auth(authorization))
        return {"success": True, "group": new_grp}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.put("/api/groups/{group_id}")
def edit_group(group_id: str, req: GroupUpdateRequest, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    grp = get_group(group_id)
    if not grp:
        raise HTTPException(status_code=404, detail="Group not found.")
    is_adm = _is_admin_auth(authorization)
    if not is_adm and not _user_can_access_group(grp, _get_username_from_auth(authorization)):
        raise HTTPException(status_code=403, detail="Access denied to this group.")
    payload = req.dict(exclude_unset=True)
    if not is_adm:
        payload.pop("assigned_users", None)
    try:
        updated = update_group(group_id, payload)
        return {"success": True, "group": updated}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.delete("/api/groups/{group_id}")
def remove_group(group_id: str, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    grp = get_group(group_id)
    if not grp:
        raise HTTPException(status_code=404, detail="Group not found.")
    if not _is_admin_auth(authorization) and (grp.get("created_by") or "admin").strip().lower() != _get_username_from_auth(authorization).strip().lower():
        raise HTTPException(status_code=403, detail="Access denied to this group.")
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

def _parse_xlsx_rows(content: bytes) -> tuple[list[str], list[dict]]:
    """Parse the first worksheet of an .xlsx/.xlsm file using Python's stdlib zipfile & XML parser."""
    import zipfile
    import xml.etree.ElementTree as ET

    def _col_index(ref: str) -> int:
        idx = 0
        for ch in ref:
            if ch.isalpha():
                idx = idx * 26 + (ord(ch.upper()) - ord("A") + 1)
            else:
                break
        return max(0, idx - 1)

    with zipfile.ZipFile(io.BytesIO(content)) as zf:
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in root.iter():
                if si.tag.endswith("}si") or si.tag == "si":
                    parts = [t.text or "" for t in si.iter() if t.tag.endswith("}t") or t.tag == "t"]
                    shared_strings.append("".join(parts))

        sheet_names = sorted(n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
        if not sheet_names:
            return [], []

        sheet_root = ET.fromstring(zf.read(sheet_names[0]))
        parsed_rows: list[list[str]] = []
        for row_el in sheet_root.iter():
            if not (row_el.tag.endswith("}row") or row_el.tag == "row"):
                continue
            row_vals: dict[int, str] = {}
            max_col = -1
            for c_el in row_el:
                if not (c_el.tag.endswith("}c") or c_el.tag == "c"):
                    continue
                col_idx = _col_index(c_el.attrib.get("r", "")) if c_el.attrib.get("r") else (max_col + 1)
                max_col = max(max_col, col_idx)
                ctype = c_el.attrib.get("t", "")
                val_text = ""
                if ctype == "inlineStr":
                    val_text = "".join(t.text or "" for t in c_el.iter() if t.tag.endswith("}t") or t.tag == "t")
                else:
                    v_el = next((ch for ch in c_el if ch.tag.endswith("}v") or ch.tag == "v"), None)
                    raw_v = (v_el.text or "") if v_el is not None else ""
                    if ctype == "s" and raw_v.isdigit():
                        s_idx = int(raw_v)
                        val_text = shared_strings[s_idx] if s_idx < len(shared_strings) else ""
                    else:
                        val_text = raw_v
                row_vals[col_idx] = val_text.strip()
            if max_col >= 0:
                parsed_rows.append([row_vals.get(i, "") for i in range(max_col + 1)])

    if not parsed_rows:
        return [], []
    fieldnames = [h.strip() for h in parsed_rows[0]]
    clean_rows = []
    for row in parsed_rows[1:]:
        cleaned = {}
        for idx, col_name in enumerate(fieldnames):
            if not col_name:
                continue
            cleaned[col_name] = row[idx].strip() if idx < len(row) else ""
        if any(cleaned.values()):
            clean_rows.append(cleaned)
    return fieldnames, clean_rows


_CSV_UPLOAD_CACHE: dict[str, list[dict]] = {}


@app.post("/api/contacts/csv-preview")
async def preview_csv_for_mapping(
    file: UploadFile = File(...),
    authorization: Optional[str] = Header(None),
    auth: bool = Depends(verify_admin),
):
    content = await file.read()
    fname = (file.filename or "").lower()
    is_xlsx = fname.endswith((".xlsx", ".xlsm")) or content[:4] == b"PK\x03\x04"

    fieldnames: list[str] = []
    clean_rows: list[dict] = []

    if is_xlsx:
        try:
            fieldnames, clean_rows = _parse_xlsx_rows(content)
            if not fieldnames:
                raise HTTPException(status_code=400, detail="Excel file is empty or has no header row.")
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Failed to read Excel file: {str(e)}")
    else:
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

        try:
            reader = csv.DictReader(io.StringIO(text.replace("\x00", "")))
            fieldnames = reader.fieldnames or []
            for r in reader:
                cleaned = {k.strip(): (v or "").strip() for k, v in r.items() if k}
                if any(cleaned.values()):
                    clean_rows.append(cleaned)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Failed to parse CSV file: {str(e)}")

    # Identify email column to check in-file duplicates and cross-file (existing groups) duplicates
    cols = [c.strip() for c in fieldnames if c and c.strip()]
    email_col = next(
        (c for c in cols if any(k in c.lower() for k in ("email", "e-mail", "mail"))),
        None,
    )
    if not email_col and clean_rows:
        for c in cols:
            if any("@" in str(r.get(c, "")) for r in clean_rows[:10]):
                email_col = c
                break

    owner = _get_username_from_auth(authorization)
    is_adm = _is_admin_auth(authorization)
    hygiene = filter_and_dedupe_rows(
        clean_rows,
        email_getter=(lambda r: str(r.get(email_col, "") if email_col else "")),
        owner=owner,
        is_admin=is_adm,
        filter_suppressed=True,
    )
    filtered_rows = hygiene["rows"]

    upload_id = f"csv-{uuid.uuid4().hex[:10]}"
    if len(_CSV_UPLOAD_CACHE) >= 30:
        _CSV_UPLOAD_CACHE.pop(next(iter(_CSV_UPLOAD_CACHE)), None)
    _CSV_UPLOAD_CACHE[upload_id] = filtered_rows

    return {
        "upload_id": upload_id,
        "raw_total_rows": len(clean_rows),
        "total_rows": len(filtered_rows),
        "in_file_duplicates": hygiene["in_file_duplicates"],
        "existing_duplicates": hygiene["existing_duplicates"],
        "suppressed_filtered": hygiene["suppressed_filtered"],
        "columns": cols,
        "preview_rows": filtered_rows[:5],
        "all_rows": filtered_rows,
    }

@app.post("/api/contacts/import-mapped")
def import_mapped_csv_contacts(req: CsvImportMappedRequest, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    """
    Imports contacts using custom field mapping and saves them into a named Group.
    Supports server-staged upload_id so large CSVs do not need to be re-uploaded.
    """
    if not req.group_name.strip():
        raise HTTPException(status_code=400, detail="Group name is required.")
    source_rows = _CSV_UPLOAD_CACHE.pop(req.upload_id, None) if req.upload_id else None
    if source_rows is None:
        source_rows = req.rows
    if not source_rows and not req.manual_contacts:
        raise HTTPException(status_code=400, detail="No rows provided to import.")

    # Invert mapping so we map CSV column -> target tool field
    # target tool fields: email, first_name, last_name, company_name, job_title, website
    owner = _get_username_from_auth(authorization)
    is_adm = _is_admin_auth(authorization)

    raw_mapped = list(req.manual_contacts or [])
    for row in (source_rows or []):
        contact = {}
        for csv_col, tool_field in req.field_mapping.items():
            if not tool_field or tool_field == "ignore":
                continue
            val = str(row.get(csv_col, "") or "").strip()
            contact[tool_field.lower()] = val
        if (contact.get("email") or "").strip():
            raw_mapped.append(contact)

    hygiene = filter_and_dedupe_rows(
        raw_mapped,
        email_getter=(lambda c: c.get("email") or ""),
        owner=owner,
        is_admin=is_adm,
        filter_suppressed=True,
    )
    mapped_contacts = hygiene["rows"]
    in_file_duplicates = hygiene["in_file_duplicates"]
    existing_duplicates = hygiene["existing_duplicates"]
    suppressed_filtered = hygiene["suppressed_filtered"]

    if not mapped_contacts:
        if existing_duplicates > 0 or in_file_duplicates > 0 or suppressed_filtered > 0:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"All emails were filtered ({in_file_duplicates} in-file duplicates, "
                    f"{existing_duplicates} already in existing groups, {suppressed_filtered} bounced/invalid/unsubscribed)."
                ),
            )
        raise HTTPException(status_code=400, detail="No contacts with valid email addresses found after applying field mapping.")

    try:
        new_group = create_group(req.group_name, mapped_contacts, created_by=owner)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {
        "success": True,
        "message": f"Successfully created group '{new_group['name']}' with {new_group['contact_count']} unique contacts.",
        "in_file_duplicates": in_file_duplicates,
        "existing_duplicates": existing_duplicates,
        "suppressed_filtered": suppressed_filtered,
        "group": new_group
    }

# --------------------------------------------------
# EMAIL VALIDATOR (RFC + DNS MX)
# --------------------------------------------------
def _filter_bounced_recipients(recipients: list[dict], include_unsub: bool = False) -> tuple[list[dict], list[str]]:
    """Filter out previously bounced (and optionally unsubscribed) emails in a single O(N) pass."""
    suppressed = {k.strip().lower() for k in get_bounced_emails().keys() if k}
    if include_unsub:
        suppressed.update(k.strip().lower() for k in get_unsubscribed_emails().keys() if k)
    if not suppressed:
        return recipients, []
    clean = []
    skipped = []
    for r in recipients:
        em = (r.get("email") or "").strip().lower()
        if em and em in suppressed:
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

@app.post("/api/validate/start")
def start_async_validation(req: ValidateRequest, auth: bool = Depends(verify_admin)):
    """Start async chunked email validation for large lists and return a job_id for progress polling."""
    job_id = f"val-{uuid.uuid4().hex[:10]}"
    return start_validation_background(job_id, req.emails, check_mx=req.check_mx, chunk_size=100)


@app.get("/api/validate/status/{job_id}")
def get_async_validation_status(job_id: str, auth: bool = Depends(verify_admin)):
    task = VALIDATION_TASKS.get(job_id)
    if not task:
        raise HTTPException(status_code=404, detail="Validation job not found.")
    return task


@app.post("/api/validate/export")
def export_validated_csv(req: ValidateRequest, auth: bool = Depends(verify_admin)):
    results = validate_emails_batch(req.emails, check_mx=req.check_mx)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Email", "Status", "Is Valid", "Reason", "MX Records"])
    for item in results["all_results"]:
        if not item.get("is_valid"):
            continue
        writer.writerow([
            item["email"],
            item["status"].upper(),
            "YES",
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
def _get_public_base_url(request: Request) -> str:
    """Resolve public HTTPS base URL via PUBLIC_BASE_URL env, proxy headers, or request.base_url."""
    env_url = (os.environ.get("PUBLIC_BASE_URL") or "").strip().rstrip("/")
    if env_url:
        return env_url
    xf_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    xf_host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip()
    if xf_proto and xf_host:
        return f"{xf_proto}://{xf_host}".rstrip("/")
    return str(request.base_url).rstrip("/")


@app.post("/api/send")
def trigger_send(req: SendRequest, request: Request, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    recipients = req.recipients
    if not recipients:
        raise HTTPException(status_code=400, detail="No recipients provided.")

    recipients, bounced_skipped_list = _filter_bounced_recipients(recipients)
    unsub_set = {k.strip().lower() for k in get_unsubscribed_emails().keys() if k}
    if unsub_set:
        recipients = [r for r in recipients if (r.get("email") or "").strip().lower() not in unsub_set]
    bounced_skipped = len(bounced_skipped_list)
    if not recipients:
        raise HTTPException(status_code=400, detail="All selected recipient emails are bounced or unsubscribed.")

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

    tracking_base_url = _get_public_base_url(request)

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
        sender_batch_limits=req.sender_batch_limits,
        attachments=req.attachments,
        tracking_base_url=tracking_base_url,
        track_opens=bool(req.track_opens),
        track_clicks=bool(req.track_clicks),
        ab_enabled=bool(req.ab_enabled),
        subject_b=req.subject_b or "",
        body_b=req.body_b or "",
        business_hours_only=bool(req.business_hours_only),
    )

    if req.followup_steps:
        owner = _get_username_from_auth(authorization)
        for idx, step in enumerate(req.followup_steps):
            delay_days = max(1, int(step.get("delay_days") or 3))
            step_subj = (step.get("subject") or f"Re: {req.subject}").strip()
            step_body = (step.get("body") or "").strip()
            if not step_body:
                continue
            target_dt = datetime.now(timezone.utc) + timedelta(days=delay_days)
            create_scheduled_job({
                "session_name": f"{req.session_name or 'Campaign'} · Follow-Up #{idx + 1} (+{delay_days}d)",
                "type": req.type,
                "created_by": owner,
                "sender_ids": req.sender_ids,
                "sender_passwords": req.sender_passwords,
                "sender_batch_limits": req.sender_batch_limits,
                "recipients": recipients,
                "group_id": req.group_id,
                "group_name": req.group_name,
                "subject": step_subj,
                "body": step_body,
                "signature": req.signature,
                "dry_run": req.dry_run,
                "pause_seconds": req.pause_seconds or 2.0,
                "attachments": req.attachments,
                "scheduled_time_local": target_dt.strftime("%Y-%m-%d %H:%M"),
                "timezone": "UTC",
                "target_timestamp": target_dt.timestamp(),
                "is_follow_up": True,
                "stop_on_reply": True,
                "tracking_base_url": tracking_base_url,
                "track_opens": bool(req.track_opens),
                "track_clicks": bool(req.track_clicks),
                "business_hours_only": bool(req.business_hours_only),
            })

    return {
        "success": True,
        "session_id": session_id,
        "message": f"Sending initiated for {len(recipients)} recipient(s).",
        "total": len(recipients),
        "valid_count": valid_count,
        "invalid_count": invalid_count
    }

@app.post("/api/send/cancel/{session_id}")
def cancel_send_job(session_id: str, auth: bool = Depends(verify_admin)):
    cancelled = cancel_sending_task(session_id)
    if not cancelled:
        session = get_session(session_id)
        if not session:
            raise HTTPException(status_code=404, detail="Session not found.")
        return {"success": True, "status": session.get("status", "completed")}
    return {"success": True, "status": "cancelling"}


@app.post("/api/sessions/{session_id}/resume")
def resume_interrupted_session(
    session_id: str,
    request: Request,
    authorization: Optional[str] = Header(None),
    auth: bool = Depends(verify_admin),
):
    """Resume an interrupted/cancelled/partial dispatch by sending only to recipients not yet marked 'sent'."""
    parent = get_session(session_id)
    if not parent:
        raise HTTPException(status_code=404, detail="Session not found.")

    sent_emails = {
        (d.get("recipient") or "").strip().lower()
        for d in (parent.get("details") or [])
        if d.get("status") == "sent" and d.get("recipient")
    }
    candidates = []
    seen = set()
    if parent.get("group_id"):
        grp = get_group(parent["group_id"])
        if grp and grp.get("contacts"):
            for c in grp["contacts"]:
                em = (c.get("email") or "").strip().lower()
                if em and em not in sent_emails and em not in seen:
                    seen.add(em)
                    candidates.append(dict(c))
    for d in (parent.get("details") or []):
        em = (d.get("recipient") or "").strip().lower()
        if em and em not in sent_emails and em not in seen:
            seen.add(em)
            candidates.append({
                "email": em,
                "first_name": (d.get("name") or "").split(" ")[0],
                "last_name": " ".join((d.get("name") or "").split(" ")[1:]),
                "company_name": d.get("company", ""),
            })

    candidates, _ = _filter_bounced_recipients(candidates, include_unsub=True)
    if not candidates:
        raise HTTPException(status_code=400, detail="No unsent recipients remain to resume.")

    senders = get_senders()
    parent_sender = (parent.get("sender_email") or "").strip().lower()
    matched_senders = [s["id"] for s in senders if (s.get("email") or "").strip().lower() == parent_sender]
    sender_ids = matched_senders or ([s["id"] for s in senders] if senders else [])
    if not sender_ids:
        raise HTTPException(status_code=400, detail="No sender accounts configured.")

    new_session_id = f"SES-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    owner = _get_username_from_auth(authorization)
    create_session({
        "id": new_session_id,
        "name": f"Resume: {parent.get('name', parent['id'])}",
        "type": parent.get("type", "direct"),
        "created_by": owner,
        "sender_email": parent.get("sender_email") or senders[0]["email"],
        "subject": parent.get("subject") or "(Resumed Campaign)",
        "group_id": parent.get("group_id"),
        "group_name": parent.get("group_name"),
        "pause_seconds": parent.get("pause_seconds") or 2.0,
        "resumed_from": session_id,
        "total_recipients": len(candidates),
        "valid_count": len(candidates),
        "invalid_count": 0,
        "status": "in_progress",
        "sent_count": 0,
        "failed_count": 0,
        "details": [],
    })
    start_sending_background(
        session_id=new_session_id,
        sender_ids=sender_ids,
        recipients=candidates,
        subject_tpl=parent.get("subject") or "",
        body_tpl="",
        signature="",
        dry_run=False,
        pause_seconds=float(parent.get("pause_seconds") or 2.0),
        tracking_base_url=_get_public_base_url(request),
    )
    return {"success": True, "session_id": new_session_id, "remaining_recipients": len(candidates)}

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
def _user_identities_from_auth(authorization: Optional[str]) -> tuple[str, str, set[str]]:
    uname_l = _get_username_from_auth(authorization).strip().lower()
    email_l = ""
    if authorization and authorization.startswith("Bearer "):
        tok = authorization.split("Bearer ", 1)[1].strip()
        u = TOKEN_USERS.get(tok) or {}
        email_l = (u.get("email") or "").strip().lower()
    identities = {x for x in (uname_l, email_l) if x}
    return uname_l, email_l, identities


def _filter_sessions_for_user(sessions: list[dict], authorization: Optional[str]) -> list[dict]:
    uname_l, email_l, identities = _user_identities_from_auth(authorization)
    return [
        s for s in sessions
        if ((s.get("created_by") or "admin").strip().lower() in identities)
        or (email_l and (s.get("sender_email") or "").strip().lower() == email_l)
    ]


@app.get("/api/dashboard/stats")
def get_dashboard_stats(scope: Optional[str] = None, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    sessions = get_sessions()
    if scope == "user":
        sessions = _filter_sessions_for_user(sessions, authorization)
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

@app.get("/api/sessions")
@app.get("/api/dashboard/sessions")
def list_sessions(
    scope: Optional[str] = None,
    q: Optional[str] = None,
    page: Optional[int] = None,
    limit: Optional[int] = None,
    authorization: Optional[str] = Header(None),
    auth: bool = Depends(verify_admin),
):
    sessions = get_sessions()
    if scope == "user":
        uname_l, _email_l, identities = _user_identities_from_auth(authorization)
        sessions = _filter_sessions_for_user(sessions, authorization)
        user_scheduled = [
            {
                "id": j.get("id"),
                "name": j.get("session_name") or f"Scheduled ({j.get('group_name', 'Group')})",
                "type": j.get("type", "validated"),
                "created_by": j.get("created_by", uname_l),
                "created_at": j.get("scheduled_time_str", ""),
                "sender_email": (j.get("sender_ids") or ["default"])[0],
                "group_id": j.get("group_id"),
                "group_name": j.get("group_name"),
                "total_recipients": len(j.get("recipients") or []),
                "sent_count": 0,
                "failed_count": 0,
                "status": "scheduled",
            }
            for j in get_scheduled_jobs()
            if j.get("status") == "scheduled" and (j.get("created_by") or "admin").strip().lower() in identities
        ]
        sessions = user_scheduled + sessions
    if q and q.strip():
        ql = q.strip().lower()
        sessions = [
            s for s in sessions
            if ql in (s.get("name") or "").lower()
            or ql in (s.get("group_name") or "").lower()
            or ql in (s.get("subject") or "").lower()
        ]
    if page is not None and limit is not None and limit > 0:
        start = max(0, (max(1, page) - 1) * limit)
        sessions = sessions[start:start + limit]
    summary_rows = []
    for s in sessions:
        row = {k: v for k, v in s.items() if k != "details"}
        rec_emails = []
        seen_e = set()
        for d in (s.get("details") or []):
            em = (d.get("recipient") or "").strip().lower()
            if em and em not in seen_e:
                seen_e.add(em)
                rec_emails.append(em)
        row["recipient_emails"] = rec_emails
        summary_rows.append(row)
    return summary_rows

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
        "attachments": req.attachments,
        "is_follow_up": req.is_follow_up or False,
        "follow_up_to": req.follow_up_to
    })
    return {"success": True, "job": job}


def _cleanup_old_attachments(max_age_days: int = 7):
    att_dir = Path(tempfile.gettempdir()) / "massmailsender_attachments"
    if not att_dir.exists():
        return
    cutoff = datetime.now().timestamp() - (max_age_days * 86400)
    for item in att_dir.iterdir():
        try:
            if item.is_file() and item.stat().st_mtime < cutoff:
                item.unlink()
        except Exception:
            pass


@app.post("/api/attachments/upload")
async def upload_attachments(files: list[UploadFile] = File(...), auth: bool = Depends(verify_admin)):
    _cleanup_old_attachments()
    att_dir = Path(tempfile.gettempdir()) / "massmailsender_attachments"
    att_dir.mkdir(parents=True, exist_ok=True)
    uploaded = []
    for f in files:
        orig_name = Path(f.filename or "attachment").name
        ext = Path(orig_name).suffix
        stored_name = f"{uuid.uuid4().hex}{ext}"
        dest = att_dir / stored_name
        content = await f.read()
        dest.write_bytes(content)
        uploaded.append({
            "filename": orig_name,
            "stored_name": stored_name,
            "content_type": f.content_type or "application/octet-stream",
            "size": len(content),
        })
    return {"success": True, "files": uploaded}


@app.delete("/api/attachments/{stored_name}")
def delete_attachment_file(stored_name: str, auth: bool = Depends(verify_admin)):
    safe_name = Path(stored_name).name
    if not safe_name or safe_name != stored_name:
        raise HTTPException(status_code=400, detail="Invalid attachment name.")
    target = Path(tempfile.gettempdir()) / "massmailsender_attachments" / safe_name
    if target.exists() and target.is_file():
        target.unlink()
    return {"success": True}


@app.get("/api/replies")
def get_email_replies(
    limit: int = 15,
    sender_id: Optional[str] = None,
    email: Optional[str] = None,
    refresh: bool = False,
    force_refresh: bool = False,
    auth: bool = Depends(verify_admin),
):
    should_refresh = bool(refresh or force_refresh)
    if not should_refresh and not sender_id and not email:
        cached = get_cached_replies()
        if cached and (time.time() - float(cached.get("cached_ts") or 0)) < 300:
            return cached
    res = fetch_inbox_replies(
        limit_per_sender=limit,
        sender_id=sender_id,
        email_filter=email,
        force_refresh=should_refresh,
    )
    if not sender_id and not email and isinstance(res, dict):
        save_cached_replies(res)
    return res


@app.post("/api/replies/send")
def send_email_reply(req: ReplySendRequest, auth: bool = Depends(verify_admin)):
    ok, msg = send_reply_email(
        sender_id=req.sender_id,
        to_email=req.to_email,
        subject=req.subject,
        body=req.body,
        in_reply_to=req.in_reply_to or "",
        password_override=req.password or "",
    )
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {"success": True, "message": msg}

@app.delete("/api/scheduled-jobs/{job_id}")
def cancel_job(job_id: str, auth: bool = Depends(verify_admin)):
    ok = cancel_scheduled_job(job_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Job not found or cannot be cancelled.")
    return {"success": True, "message": "Scheduled job cancelled."}

@app.post("/api/follow-up")
def create_follow_up(
    req: FollowUpRequest,
    request: Request,
    authorization: Optional[str] = Header(None),
    auth: bool = Depends(verify_admin),
):
    parent = get_session(req.parent_session_id)
    if not parent:
        raise HTTPException(status_code=404, detail="Parent session not found.")

    details = parent.get("details", [])
    sent_in_parent = {
        (d.get("recipient") or "").strip().lower()
        for d in details
        if d.get("status") == "sent" and d.get("recipient")
    }
    recipients = []
    seen = set()
    for d in details:
        r_email = (d.get("recipient") or "").strip().lower()
        if not r_email or r_email in seen:
            continue
        if req.send_to == "sent_only" and d.get("status") != "sent":
            continue
        if req.send_to == "unsent_only" and d.get("status") == "sent":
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
            if req.send_to == "unsent_only" and d.get("status") == "sent":
                continue
            seen.add(r_email)
            recipients.append({
                "email": r_email,
                "first_name": (d.get("name") or "").split(" ")[0],
                "last_name": " ".join((d.get("name") or "").split(" ")[1:]),
                "company_name": d.get("company", "")
            })

    # Fallback to group contacts if group_id is associated (or for unsent_only on interrupted runs)
    if (not recipients or req.send_to == "unsent_only") and parent.get("group_id") and req.send_to != "sent_only":
        grp = get_group(parent["group_id"])
        if grp and grp.get("contacts"):
            for c in grp["contacts"]:
                c_email = (c.get("email") or "").strip().lower()
                if not c_email or c_email in seen:
                    continue
                if req.send_to == "unsent_only" and c_email in sent_in_parent:
                    continue
                seen.add(c_email)
                recipients.append({
                    "email": c_email,
                    "first_name": c.get("first_name", ""),
                    "last_name": c.get("last_name", ""),
                    "company_name": c.get("company_name", "")
                })

    # Exclude bounced and unsubscribed emails in a single O(N) pass
    recipients, _bounced_skipped = _filter_bounced_recipients(recipients, include_unsub=True)

    # Exclude contacts who already replied if requested
    replied_skipped = 0
    if req.exclude_replied and recipients:
        try:
            inbox = fetch_inbox_replies(limit_per_sender=40)
            replied_set = {
                (m.get("from_email") or "").strip().lower()
                for m in (inbox.get("replies") or [])
                if m.get("from_email")
            }
            if replied_set:
                before_n = len(recipients)
                recipients = [r for r in recipients if (r.get("email") or "").strip().lower() not in replied_set]
                replied_skipped = before_n - len(recipients)
        except Exception:
            pass

    if not recipients:
        raise HTTPException(status_code=400, detail="No recipients match the follow-up criteria.")

    owner = _get_username_from_auth(authorization)
    tracking_base_url = _get_public_base_url(request)
    session_name = f"Follow-up: {parent.get('name', parent['id'])}"
    senders = get_senders()
    sender_ids = req.sender_ids if req.sender_ids else ([s["id"] for s in senders] if senders else [])

    if req.schedule and req.scheduled_time:
        ts = parse_target_timestamp(req.scheduled_time, req.timezone or "UTC")
        job = create_scheduled_job({
            "session_name": session_name,
            "type": "direct",
            "created_by": owner,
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
            "follow_up_to": req.parent_session_id,
            "stop_on_reply": bool(req.exclude_replied),
            "tracking_base_url": tracking_base_url,
            "track_opens": bool(req.track_opens),
            "track_clicks": bool(req.track_clicks),
            "business_hours_only": bool(req.business_hours_only),
        })
        return {"success": True, "scheduled": True, "job": job, "replied_skipped": replied_skipped}
    else:
        new_session_id = f"SES-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        chosen_sender = next((s for s in senders if s["id"] in sender_ids), None)
        primary_sender = (chosen_sender["email"] if chosen_sender else None) or parent.get("sender_email") or (senders[0]["email"] if senders else "default")
        create_session({
            "id": new_session_id,
            "name": session_name,
            "type": "direct",
            "created_by": owner,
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
            sender_passwords=req.sender_passwords,
            tracking_base_url=tracking_base_url,
            track_opens=bool(req.track_opens),
            track_clicks=bool(req.track_clicks),
            business_hours_only=bool(req.business_hours_only),
        )

        return {"success": True, "scheduled": False, "session_id": new_session_id, "recipients_count": len(recipients), "replied_skipped": replied_skipped}

# --------------------------------------------------
# NGROK TUNNEL CONTROLS
# --------------------------------------------------
@app.on_event("startup")
def startup_event():
    try:
        mongo_store.ensure_indexes()
        for ses in get_sessions():
            if ses.get("status") == "in_progress" and ses.get("id") not in ACTIVE_TASKS:
                update_session(ses["id"], {"status": "interrupted"})
    except Exception:
        pass
    start_scheduler()
    ngrok_manager.auto_start_if_configured(int(os.environ.get("PORT", 5000)))
    st = mongo_store.get_mongo_status()
    if st["connected"]:
        print(f"[MONGO] Connected to MongoDB Atlas database '{st['database']}'.")
        import threading
        def _prewarm():
            try:
                get_users()
                get_senders()
                get_groups()
                get_campaigns()
                get_email_templates()
            except Exception:
                pass
        threading.Thread(target=_prewarm, daemon=True).start()
    else:
        err_msg = str(st.get("error") or "")
        if "TLSV1_ALERT_INTERNAL_ERROR" in err_msg:
            print("[MONGO] Using local JSON fallback (MongoDB Atlas rejected TLS handshake — add your current IP to Atlas Network Access).")
        else:
            print(f"[MONGO] Using local JSON fallback (MongoDB Atlas unavailable: {err_msg[:200]}).")

@app.get("/api/mongo/status")
def mongo_status(auth: bool = Depends(verify_admin)):
    return mongo_store.get_mongo_status(force_retry=True)


_KNOWN_MONGO_COLLECTIONS = (
    "auth_tokens", "bounced_emails", "campaigns", "crm_leads", "daily_counts",
    "drafts", "email_templates", "groups", "invalid_emails", "scheduled_jobs",
    "senders", "sent_logs", "sessions", "tracking_events", "unsubscribed_emails",
    "users", "validated_emails",
)
_KNOWN_MONGO_COLLECTION_SET = frozenset(_KNOWN_MONGO_COLLECTIONS)


@app.get("/api/mongo/collections")
def mongo_collections_stats(auth: bool = Depends(verify_admin)):
    """Return per-collection storage, data size, document count, and index stats from MongoDB Atlas."""
    db = mongo_store.get_db()
    if db is None:
        return {"connected": False, "collections": [{"name": n, "storage_size": 0, "data_size": 0, "documents": 0, "avg_obj_size": 0, "indexes": 0, "total_index_size": 0} for n in sorted(_KNOWN_MONGO_COLLECTIONS)]}
    try:
        existing_names = set(db.list_collection_names())
        names = sorted(existing_names | _KNOWN_MONGO_COLLECTION_SET)
        rows = []
        for name in names:
            if name not in existing_names:
                rows.append({
                    "name": name, "storage_size": 0, "data_size": 0,
                    "documents": 0, "avg_obj_size": 0, "indexes": 0, "total_index_size": 0,
                })
                continue
            try:
                stats = db.command("collStats", name)
                rows.append({
                    "name": name,
                    "storage_size": int(stats.get("storageSize", 0) or 0),
                    "data_size": int(stats.get("size", 0) or 0),
                    "documents": int(stats.get("count", 0) or 0),
                    "avg_obj_size": int(stats.get("avgObjSize", 0) or 0),
                    "indexes": int(stats.get("nindexes", 0) or 0),
                    "total_index_size": int(stats.get("totalIndexSize", 0) or 0),
                })
            except Exception:
                cnt = db[name].estimated_document_count()
                rows.append({
                    "name": name, "storage_size": 0, "data_size": 0,
                    "documents": int(cnt or 0), "avg_obj_size": 0, "indexes": 1 if cnt else 0, "total_index_size": 0,
                })
        return {"connected": True, "collections": rows}
    except Exception:
        return {"connected": False, "collections": []}


@app.get("/api/mongo/collections/{collection_name}")
def mongo_collection_documents(collection_name: str, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    """Return documents inside a MongoDB collection (scoped to current user unless Admin), with secrets redacted."""
    db = mongo_store.get_db()
    if db is None:
        raise HTTPException(status_code=503, detail="MongoDB Atlas is not connected.")
    if collection_name.startswith("system.") or (
        collection_name not in _KNOWN_MONGO_COLLECTION_SET and collection_name not in set(db.list_collection_names())
    ):
        raise HTTPException(status_code=404, detail="Collection not found.")

    query = {}
    if not _is_admin_auth(authorization) and collection_name == "users":
        uname_l = _get_username_from_auth(authorization).strip().lower()
        query = {"username": {"$regex": f"^{re.escape(uname_l)}$", "$options": "i"}}

    col = db[collection_name]
    total = col.count_documents(query)
    raw_docs = list(col.find(query).sort("_id", -1).limit(100))
    secret_keys = {"password", "password_hash", "app_password", "smtp_password", "token", "secret"}

    def _redact(obj):
        if isinstance(obj, dict):
            return {k: ("••••••••" if str(k).lower() in secret_keys else _redact(v)) for k, v in obj.items()}
        if isinstance(obj, list):
            return [_redact(x) for x in obj]
        return obj

    clean_docs = json.loads(json.dumps([_redact(d) for d in raw_docs], default=str))
    return {"connected": True, "collection": collection_name, "total": total, "documents": clean_docs}

class ValidateCommitRequest(BaseModel):
    group_id: Optional[str] = None
    group_name: Optional[str] = None
    campaign_name: Optional[str] = None
    contacts: list[dict] = []
    valid_emails: list[dict] = []
    invalid_emails: list[dict] = []

@app.post("/api/validate/commit")
def commit_validation_results(req: ValidateCommitRequest, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    """
    Keep ONLY validated emails in the source Contact Group and CONTACTS_CSV,
    save validated emails in DB, and record invalid emails in Master Dashboard.
    """
    source_label = req.campaign_name or req.group_name or "Email Validator"
    valid_set = {(v.get("email") or "").strip().lower() for v in req.valid_emails if v.get("email")}
    invalid_set = {(i.get("email") or "").strip().lower() for i in req.invalid_emails if i.get("email")}

    # 1. Save validated emails in DB
    owner = _get_username_from_auth(authorization)
    if req.valid_emails:
        record_validated_emails(req.valid_emails, source=source_label, created_by=owner)

    # 2. If validating a Contact Group, keep ONLY validated emails inside that group (remove all others)
    validated_group = None
    removed_from_group = 0
    if req.group_id:
        grp = get_group(req.group_id)
        if grp:
            before_contacts = grp.get("contacts") or []
            kept_contacts = [
                c for c in before_contacts
                if (c.get("email") or "").strip().lower() in valid_set
            ]
            removed_from_group = len(before_contacts) - len(kept_contacts)
            validated_group = update_group(req.group_id, {"contacts": kept_contacts})
    else:
        valid_contacts = [
            c for c in req.contacts
            if (c.get("email") or "").strip().lower() in valid_set
        ]
        if not valid_contacts and valid_set:
            valid_contacts = [{"email": em} for em in sorted(valid_set)]
        validated_group = upsert_validated_group(source_label, valid_contacts, created_by=owner) if valid_contacts else None

    # 3. Update csv_files/contacts.csv so only validated emails remain
    csv_removed = prune_contacts_csv_to_validated(valid_set, invalid_set)

    return {
        "success": True,
        "validated_group": validated_group,
        "valid_recorded": len(req.valid_emails),
        "invalid_removed": max(len(req.invalid_emails), removed_from_group),
        "csv_removed": csv_removed,
    }

def _paginate_items(items: list, page: Optional[int], limit: Optional[int]) -> tuple[list, dict]:
    """Slice a list when page/limit are provided and return pagination metadata."""
    total_filtered = len(items)
    if page is None and limit is None:
        return items, {"page": 1, "limit": total_filtered, "total_pages": 1, "filtered_total": total_filtered}
    safe_limit = max(1, min(int(limit or 50), 500))
    safe_page = max(1, int(page or 1))
    total_pages = max(1, (total_filtered + safe_limit - 1) // safe_limit)
    start = (safe_page - 1) * safe_limit
    return items[start:start + safe_limit], {
        "page": safe_page,
        "limit": safe_limit,
        "total_pages": total_pages,
        "filtered_total": total_filtered,
    }


@app.get("/api/master/suppression")
def get_master_suppression(
    q: Optional[str] = None,
    page: Optional[int] = None,
    limit: Optional[int] = None,
    authorization: Optional[str] = Header(None),
    auth: bool = Depends(verify_admin),
):
    """Return invalid, bounced, and validated emails (all for Admin, own records for regular Users)."""
    invalid_list = list(get_invalid_emails().values())
    bounced_list = list(get_bounced_emails().values())
    validated_list = list(get_validated_emails().values())
    if not _is_admin_auth(authorization):
        uname_l = _get_username_from_auth(authorization).strip().lower()
        invalid_list = [x for x in invalid_list if (x.get("created_by") or "admin").strip().lower() == uname_l]
        bounced_list = [x for x in bounced_list if (x.get("created_by") or "admin").strip().lower() == uname_l]
        validated_list = [x for x in validated_list if (x.get("created_by") or "admin").strip().lower() == uname_l]

    if q and q.strip():
        ql = q.strip().lower()
        invalid_list = [x for x in invalid_list if ql in (x.get("email") or "").lower() or ql in (x.get("reason") or "").lower()]
        bounced_list = [x for x in bounced_list if ql in (x.get("email") or "").lower() or ql in (x.get("reason") or "").lower()]
        validated_list = [x for x in validated_list if ql in (x.get("email") or "").lower() or ql in (x.get("group_name") or "").lower()]

    invalid_sorted = sorted(invalid_list, key=lambda x: x.get("recorded_at", ""), reverse=True)
    bounced_sorted = sorted(bounced_list, key=lambda x: x.get("bounced_at", ""), reverse=True)
    validated_sorted = sorted(validated_list, key=lambda x: x.get("validated_at", ""), reverse=True)

    inv_page, inv_meta = _paginate_items(invalid_sorted, page, limit)
    bnc_page, bnc_meta = _paginate_items(bounced_sorted, page, limit)
    val_page, val_meta = _paginate_items(validated_sorted, page, limit)

    return {
        "invalid_emails": inv_page,
        "bounced_emails": bnc_page,
        "validated_emails": val_page,
        "validated_count": len(validated_sorted),
        "invalid_count": len(invalid_sorted),
        "bounced_count": len(bounced_sorted),
        "pagination": {"invalid": inv_meta, "bounced": bnc_meta, "validated": val_meta},
    }


@app.get("/api/master/emails")
def list_master_emails_paginated(
    category: str = "all",
    q: Optional[str] = None,
    page: int = 1,
    limit: int = 50,
    authorization: Optional[str] = Header(None),
    auth: bool = Depends(verify_admin),
):
    """Paginated & searchable master email list across invalid, bounced, and validated categories."""
    cat = (category or "all").strip().lower()
    if cat not in ("all", "invalid", "bounced", "validated"):
        raise HTTPException(status_code=400, detail="Invalid category. Expected all, invalid, bounced, or validated.")

    is_admin = _is_admin_auth(authorization)
    uname_l = _get_username_from_auth(authorization).strip().lower()
    ql = (q or "").strip().lower()

    def _collect(rows: list[dict], kind: str, ts_field: str) -> list[dict]:
        out = []
        for x in rows:
            if not is_admin and (x.get("created_by") or "admin").strip().lower() != uname_l:
                continue
            em = (x.get("email") or "").lower()
            rsn = (x.get("reason") or x.get("group_name") or "").lower()
            if ql and ql not in em and ql not in rsn:
                continue
            item = dict(x)
            item["category"] = kind
            item["timestamp"] = x.get(ts_field, "")
            out.append(item)
        return out

    items: list[dict] = []
    if cat in ("all", "invalid"):
        items.extend(_collect(list(get_invalid_emails().values()), "invalid", "recorded_at"))
    if cat in ("all", "bounced"):
        items.extend(_collect(list(get_bounced_emails().values()), "bounced", "bounced_at"))
    if cat in ("all", "validated"):
        items.extend(_collect(list(get_validated_emails().values()), "validated", "validated_at"))

    items.sort(key=lambda x: x.get("timestamp", ""), reverse=True)
    paged, meta = _paginate_items(items, page, limit)
    return {"items": paged, "total": len(items), **meta}

@app.delete("/api/master/emails/{category}")
def clear_master_emails(category: str, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    """Clear emails in a category (all for Admin, own records for regular Users)."""
    if category not in ("invalid", "bounced", "validated"):
        raise HTTPException(status_code=400, detail="Invalid category.")
    owner = None if _is_admin_auth(authorization) else _get_username_from_auth(authorization)
    delete_master_email(category, None, owner=owner)
    return {"success": True, "category": category}

@app.delete("/api/master/emails/{category}/{email:path}")
def remove_single_master_email(category: str, email: str, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    """Delete a single email from a category (respecting user ownership for non-Admin)."""
    if category not in ("invalid", "bounced", "validated"):
        raise HTTPException(status_code=400, detail="Invalid category.")
    owner = None if _is_admin_auth(authorization) else _get_username_from_auth(authorization)
    removed = delete_master_email(category, email, owner=owner)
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
            "subject": s.get("subject", ""),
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
            "subject": j.get("subject", ""),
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


@app.post("/api/users/{user_id}/campaigns")
def admin_create_user_campaign(user_id: str, req: UserCampaignRequest, auth: bool = Depends(verify_master_admin)):
    users = get_users()
    target = next((u for u in users if u["id"] == user_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")

    session_id = f"SES-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}"
    session = create_session({
        "id": session_id,
        "name": (req.name or "").strip() or "New Campaign",
        "type": "direct",
        "created_by": target["username"],
        "sender_email": (req.sender_email or "").strip() or "default",
        "group_name": (req.group_name or "").strip() or None,
        "subject": (req.subject or "").strip(),
        "total_recipients": max(0, int(req.total_recipients or 0)),
        "valid_count": max(0, int(req.total_recipients or 0)),
        "invalid_count": 0,
        "status": (req.status or "in_progress").strip().lower(),
        "sent_count": 0,
        "failed_count": 0,
        "details": []
    })
    return {"success": True, "campaign": session}


@app.put("/api/users/{user_id}/campaigns/{kind}/{item_id}")
def admin_update_user_campaign(user_id: str, kind: str, item_id: str, req: UserCampaignRequest, auth: bool = Depends(verify_master_admin)):
    users = get_users()
    target = next((u for u in users if u["id"] == user_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")

    if kind == "session":
        existing = get_session(item_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Campaign session not found.")
        updated = update_session(item_id, {
            "name": (req.name or "").strip() or existing.get("name"),
            "sender_email": (req.sender_email or "").strip(),
            "group_name": (req.group_name or "").strip() or None,
            "subject": (req.subject or "").strip(),
            "status": (req.status or existing.get("status", "completed")).strip().lower(),
            "total_recipients": max(0, int(req.total_recipients if req.total_recipients is not None else existing.get("total_recipients", 0))),
        })
        return {"success": True, "campaign": updated}
    elif kind == "job":
        jobs = get_scheduled_jobs()
        existing = next((j for j in jobs if j.get("id") == item_id), None)
        if not existing:
            raise HTTPException(status_code=404, detail="Scheduled campaign not found.")
        updates = {
            "session_name": (req.name or "").strip() or existing.get("session_name"),
            "group_name": (req.group_name or "").strip(),
            "subject": (req.subject or "").strip(),
            "status": (req.status or existing.get("status", "scheduled")).strip().lower(),
        }
        if req.scheduled_time_str:
            updates["scheduled_time_str"] = req.scheduled_time_str.strip()
        updated = update_scheduled_job(item_id, updates)
        return {"success": True, "campaign": updated}
    else:
        raise HTTPException(status_code=400, detail="Invalid campaign kind.")


@app.delete("/api/users/{user_id}/campaigns/{kind}/{item_id}")
def admin_delete_user_campaign(user_id: str, kind: str, item_id: str, auth: bool = Depends(verify_master_admin)):
    users = get_users()
    target = next((u for u in users if u["id"] == user_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")

    if kind == "session":
        ok = delete_session(item_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Campaign session not found.")
        return {"success": True}
    elif kind == "job":
        jobs = get_scheduled_jobs()
        new_jobs = [j for j in jobs if j.get("id") != item_id]
        if len(new_jobs) == len(jobs):
            raise HTTPException(status_code=404, detail="Scheduled campaign not found.")
        save_scheduled_jobs(new_jobs)
        return {"success": True}
    else:
        raise HTTPException(status_code=400, detail="Invalid campaign kind.")

@app.put("/api/users/{user_id}/groups")
def assign_groups_to_user(user_id: str, req: AssignUserGroupsRequest, auth: bool = Depends(verify_master_admin)):
    """Admin-only: assign or unassign Contact Groups for an individual user."""
    users = get_users()
    target_user = next((u for u in users if u.get("id") == user_id), None)
    if not target_user:
        raise HTTPException(status_code=404, detail="User not found.")
    uname = (target_user.get("username") or "").strip()
    uname_l = uname.lower()
    wanted_ids = set(req.group_ids or [])

    groups = get_groups()
    assigned_names = []
    for g in groups:
        assigned = [str(u).strip() for u in (g.get("assigned_users") or []) if str(u).strip()]
        assigned_without = [u for u in assigned if u.lower() != uname_l]
        if g["id"] in wanted_ids:
            if not any(u.lower() == uname_l for u in assigned):
                assigned_without.append(uname)
            assigned_names.append(g.get("name", g["id"]))
        g["assigned_users"] = assigned_without
    save_groups(groups)
    return {"success": True, "username": uname, "assigned_group_ids": list(wanted_ids), "assigned_group_names": assigned_names}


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
def get_master_overview(authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    """Return project overview metrics (all data for Admin, user-scoped activity for regular Users)."""
    sessions = get_sessions()
    senders = get_senders()
    groups = get_groups()
    jobs = get_scheduled_jobs()
    invalid_list = sorted(list(get_invalid_emails().values()), key=lambda x: x.get("recorded_at", ""), reverse=True)
    bounced_list = sorted(list(get_bounced_emails().values()), key=lambda x: x.get("bounced_at", ""), reverse=True)
    validated_list = sorted(list(get_validated_emails().values()), key=lambda x: x.get("validated_at", ""), reverse=True)

    if not _is_admin_auth(authorization):
        uname_l = _get_username_from_auth(authorization).strip().lower()
        sessions = [s for s in sessions if (s.get("created_by") or "admin").strip().lower() == uname_l]
        groups = [g for g in groups if (g.get("created_by") or "admin").strip().lower() == uname_l]
        jobs = [j for j in jobs if (j.get("created_by") or "admin").strip().lower() == uname_l]
        invalid_list = [x for x in invalid_list if (x.get("created_by") or "admin").strip().lower() == uname_l]
        bounced_list = [x for x in bounced_list if (x.get("created_by") or "admin").strip().lower() == uname_l]
        validated_list = [x for x in validated_list if (x.get("created_by") or "admin").strip().lower() == uname_l]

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
        "sessions": [{k: v for k, v in s.items() if k != "details"} for s in sessions[:50]],
        "scheduled_jobs": jobs[:50],
        "invalid_emails": invalid_list,
        "bounced_emails": bounced_list,
        "validated_emails": validated_list
    }


@app.get("/api/crm/leads")
def get_admin_crm_leads(
    q: Optional[str] = None,
    stage: Optional[str] = None,
    warmth: Optional[str] = None,
    page: Optional[int] = None,
    limit: Optional[int] = None,
    authorization: Optional[str] = Header(None),
    auth: bool = Depends(verify_admin),
):
    """Aggregate all project prospects, dispatch activity, validated & bounced data for the CRM pipeline."""
    groups = get_groups()
    sessions = get_sessions()
    crm_leads = get_crm_leads()
    validated_list = list(get_validated_emails().values())
    bounced_list = list(get_bounced_emails().values())
    senders = get_senders()
    owner = _get_username_from_auth(authorization)
    uname_l = owner.strip().lower()
    if not _is_admin_auth(authorization):
        groups = [g for g in groups if (g.get("created_by") or "admin").strip().lower() == uname_l]
        sessions = [s for s in sessions if (s.get("created_by") or "admin").strip().lower() == uname_l]
        crm_leads = [l for l in crm_leads if (l.get("created_by") or "admin").strip().lower() == uname_l]
        validated_list = [x for x in validated_list if (x.get("created_by") or "admin").strip().lower() == uname_l]
        bounced_list = [x for x in bounced_list if (x.get("created_by") or "admin").strip().lower() == uname_l]
        senders = [s for s in senders if (s.get("created_by") or "admin").strip().lower() in (uname_l, "admin", "")]

    saved_map = {(l.get("email") or "").strip().lower(): l for l in crm_leads if l.get("email")}
    validated_set = {(x.get("email") or "").strip().lower() for x in validated_list if x.get("email")}
    bounced_set = {(x.get("email") or "").strip().lower() for x in bounced_list if x.get("email")}

    sent_stats: dict[str, dict] = {}
    session_recipients: dict[str, dict] = {}
    for s in sessions:
        s_gname = s.get("group_name") or s.get("name") or ""
        for d in (s.get("details") or []):
            em = (d.get("recipient") or "").strip().lower()
            if not em or "@" not in em:
                continue
            session_recipients.setdefault(em, {"group_name": s_gname, "created_at": s.get("created_at", "")})
            if d.get("status") == "sent":
                st = sent_stats.setdefault(em, {"count": 0, "last_at": ""})
                st["count"] += 1
                ts = d.get("timestamp") or s.get("created_at") or ""
                if ts > st["last_at"]:
                    st["last_at"] = ts

    def _build_lead(em: str, name: str, company: str, job_title: str, gname: str, created_at: str, saved: dict, fallback_stage: str = "") -> dict:
        s_info = sent_stats.get(em, {"count": 0, "last_at": ""})
        default_stage = fallback_stage or ("Contacted" if s_info["count"] > 0 else "New")
        is_val = em in validated_set
        is_bnc = em in bounced_set
        return {
            "email": em,
            "name": saved.get("name") or name or "",
            "company": saved.get("company") or company or "",
            "job_title": saved.get("job_title") or job_title or "",
            "phone": saved.get("phone") or "",
            "linkedin": saved.get("linkedin") or "",
            "tags": saved.get("tags") or "",
            "warmth": saved.get("warmth") or ("Hot" if saved.get("stage") in ("Replied", "Qualified", "Won") else ("Cold" if is_bnc else "Warm")),
            "deal_value": saved.get("deal_value") or "",
            "next_follow_up": saved.get("next_follow_up") or "",
            "group_name": gname or saved.get("group_name") or "",
            "stage": saved.get("stage") or default_stage,
            "notes": saved.get("notes") or "",
            "sent_count": s_info["count"],
            "last_sent_at": s_info["last_at"],
            "is_validated": is_val,
            "is_bounced": is_bnc,
            "updated_at": saved.get("updated_at") or created_at or "",
        }

    leads_by_email: dict[str, dict] = {}
    for g in groups:
        gname = g.get("name", "")
        for c in (g.get("contacts") or []):
            em = (c.get("email") or "").strip().lower()
            if not em or "@" not in em or em in leads_by_email:
                continue
            full_name = " ".join(p for p in [c.get("first_name", ""), c.get("last_name", "")] if p).strip()
            leads_by_email[em] = _build_lead(em, full_name, c.get("company_name", ""), c.get("job_title", ""), gname, g.get("created_at", ""), saved_map.get(em, {}))

    for em, info in session_recipients.items():
        if em not in leads_by_email:
            leads_by_email[em] = _build_lead(em, "", "", "", info.get("group_name", ""), info.get("created_at", ""), saved_map.get(em, {}))

    for v in validated_list:
        em = (v.get("email") or "").strip().lower()
        if em and "@" in em and em not in leads_by_email:
            leads_by_email[em] = _build_lead(em, "", "", "", v.get("group_name", "") or "Validated", v.get("validated_at", ""), saved_map.get(em, {}))

    for b in bounced_list:
        em = (b.get("email") or "").strip().lower()
        if em and "@" in em and em not in leads_by_email:
            leads_by_email[em] = _build_lead(em, "", "", "", b.get("group_name", "") or "Bounced", b.get("bounced_at", ""), saved_map.get(em, {}), fallback_stage="Lost")

    for em, saved in saved_map.items():
        if em not in leads_by_email:
            leads_by_email[em] = _build_lead(em, "", "", "", "Manual", "", saved)

    leads_list = list(leads_by_email.values())
    stage_counts = {"New": 0, "Contacted": 0, "Replied": 0, "Qualified": 0, "Won": 0, "Lost": 0, "Validated": len(validated_set), "Bounced": len(bounced_set)}
    for l in leads_list:
        st = l.get("stage") or "New"
        if st in stage_counts:
            stage_counts[st] += 1

    project_info = {
        "campaigns_count": len(sessions),
        "groups_count": len(groups),
        "senders_count": len(senders),
        "total_sent": sum(int(s.get("sent_count", 0) or 0) for s in sessions),
    }

    total_all = len(leads_list)
    filtered_leads = leads_list
    if stage and stage.strip():
        st_f = stage.strip()
        if st_f == "Validated":
            filtered_leads = [l for l in filtered_leads if l.get("is_validated")]
        elif st_f == "Bounced":
            filtered_leads = [l for l in filtered_leads if l.get("is_bounced")]
        else:
            filtered_leads = [l for l in filtered_leads if (l.get("stage") or "New") == st_f]
    if warmth and warmth.strip():
        w_f = warmth.strip()
        filtered_leads = [l for l in filtered_leads if (l.get("warmth") or "Warm") == w_f]
    if q and q.strip():
        ql = q.strip().lower()
        filtered_leads = [
            l for l in filtered_leads
            if ql in (l.get("email") or "").lower()
            or ql in (l.get("name") or "").lower()
            or ql in (l.get("company") or "").lower()
            or ql in (l.get("tags") or "").lower()
            or ql in (l.get("group_name") or "").lower()
        ]

    paged_leads, meta = _paginate_items(filtered_leads, page, limit)
    return {
        "leads": paged_leads,
        "summary": stage_counts,
        "project_info": project_info,
        "total": total_all,
        **meta,
    }


@app.post("/api/crm/leads")
def create_admin_crm_lead(req: CrmLeadCreateRequest, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    try:
        lead = upsert_crm_lead(req.email, req.dict(exclude={"email"}), created_by=_get_username_from_auth(authorization))
        return {"success": True, "lead": lead}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/crm/leads/bulk")
def bulk_admin_crm_leads(req: CrmBulkActionRequest, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    emails = [(e or "").strip().lower() for e in (req.emails or []) if e and "@" in e]
    if not emails:
        raise HTTPException(status_code=400, detail="Select at least one prospect.")
    owner = _get_username_from_auth(authorization)
    if req.action == "delete":
        removed = delete_crm_leads(emails, owner=None if _is_admin_auth(authorization) else owner)
        return {"success": True, "removed": removed}
    elif req.action == "stage":
        for em in emails:
            upsert_crm_lead(em, {"stage": req.value or "New"}, created_by=owner)
        return {"success": True, "updated": len(emails)}
    elif req.action == "tag":
        for em in emails:
            upsert_crm_lead(em, {"tags": req.value or ""}, created_by=owner)
        return {"success": True, "updated": len(emails)}
    raise HTTPException(status_code=400, detail="Invalid bulk action.")


@app.get("/api/crm/leads/{email:path}/timeline")
def get_crm_lead_timeline(email: str, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    target = (email or "").strip().lower()
    sessions = get_sessions()
    if not _is_admin_auth(authorization):
        uname_l = _get_username_from_auth(authorization).strip().lower()
        sessions = [s for s in sessions if (s.get("created_by") or "admin").strip().lower() == uname_l]
    events = []
    for s in sessions:
        for d in (s.get("details") or []):
            if (d.get("recipient") or "").strip().lower() == target:
                events.append({
                    "type": "email",
                    "status": (d.get("status") or "sent").upper(),
                    "title": f"Campaign: {s.get('name') or s.get('id')}",
                    "detail": f"From {d.get('sender') or s.get('sender_email', '-')} — {d.get('details', '')}",
                    "timestamp": d.get("timestamp") or s.get("created_at") or "",
                })
    events.sort(key=lambda x: x.get("timestamp", ""), reverse=True)
    return {"email": target, "events": events}


@app.put("/api/crm/leads/{email:path}")
def update_admin_crm_lead(email: str, req: CrmLeadUpdateRequest, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_admin)):
    try:
        updated = upsert_crm_lead(email, req.dict(exclude_unset=True), created_by=_get_username_from_auth(authorization))
        return {"success": True, "lead": updated}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.get("/api/ngrok/status")
def get_ngrok_status(auth: bool = Depends(verify_admin)):
    return ngrok_manager.get_status()

@app.post("/api/ngrok/start")
def start_ngrok_tunnel(req: NgrokStartRequest, auth: bool = Depends(verify_admin)):
    result = ngrok_manager.start_tunnel(
        port=req.port or int(os.environ.get("PORT", 5000)),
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

# --------------------------------------------------
# CAMPAIGNS SYNC, TEMPLATES, UNSUBSCRIBE, TRACKING, AI, DNS
# --------------------------------------------------
class CampaignUpsertRequest(BaseModel):
    id: Optional[str] = None
    name: Optional[str] = "Untitled Campaign"
    subject: Optional[str] = ""
    body: Optional[str] = ""
    group_id: Optional[str] = ""
    sender_ids: Optional[list[str]] = None
    isActive: Optional[bool] = True
    track_opens: Optional[bool] = False
    track_clicks: Optional[bool] = False
    followup_steps: Optional[list[dict]] = None


@app.get("/api/campaigns")
def list_campaigns(authorization: Optional[str] = Header(None), auth: bool = Depends(verify_user)):
    items = get_campaigns()
    if not _is_admin_auth(authorization):
        uname_l = _get_username_from_auth(authorization).strip().lower()
        items = [c for c in items if (c.get("created_by") or "admin").strip().lower() == uname_l]
    return items


@app.post("/api/campaigns")
def create_or_update_campaign(req: CampaignUpsertRequest, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_user)):
    try:
        item = upsert_campaign(req.dict(exclude_unset=True), created_by=_get_username_from_auth(authorization))
        return {"success": True, "campaign": item}
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))


@app.put("/api/campaigns/{campaign_id}")
def update_existing_campaign(campaign_id: str, req: CampaignUpsertRequest, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_user)):
    payload = req.dict(exclude_unset=True)
    payload["id"] = campaign_id
    try:
        item = upsert_campaign(payload, created_by=_get_username_from_auth(authorization))
        return {"success": True, "campaign": item}
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))


@app.delete("/api/campaigns/{campaign_id}")
def remove_campaign(campaign_id: str, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_user)):
    owner = None if _is_admin_auth(authorization) else _get_username_from_auth(authorization)
    if not delete_campaign(campaign_id, owner=owner):
        raise HTTPException(status_code=404, detail="Campaign not found.")
    return {"success": True}


class TemplateUpsertRequest(BaseModel):
    id: Optional[str] = None
    name: str
    subject: str = ""
    body: str = ""
    category: Optional[str] = "Outreach"


@app.get("/api/templates")
def list_templates(authorization: Optional[str] = Header(None), auth: bool = Depends(verify_user)):
    items = get_email_templates()
    if not _is_admin_auth(authorization):
        uname_l = _get_username_from_auth(authorization).strip().lower()
        items = [t for t in items if (t.get("created_by") or "admin").strip().lower() in (uname_l, "admin")]
    return items


@app.post("/api/templates")
def save_template(req: TemplateUpsertRequest, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_user)):
    if not req.name.strip():
        raise HTTPException(status_code=400, detail="Template name is required.")
    try:
        item = upsert_email_template(req.dict(exclude_unset=True), created_by=_get_username_from_auth(authorization))
        return {"success": True, "template": item}
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))


@app.delete("/api/templates/{tpl_id}")
def remove_template(tpl_id: str, authorization: Optional[str] = Header(None), auth: bool = Depends(verify_user)):
    owner = None if _is_admin_auth(authorization) else _get_username_from_auth(authorization)
    if not delete_email_template(tpl_id, owner=owner):
        raise HTTPException(status_code=404, detail="Template not found.")
    return {"success": True}


@app.get("/unsubscribe", response_class=HTMLResponse)
@app.post("/unsubscribe", response_class=HTMLResponse)
def public_unsubscribe(e: str = "", sig: str = "", cid: str = ""):
    email_addr = verify_unsubscribe_token(e, sig)
    if not email_addr:
        return HTMLResponse(
            "<html><body style='font-family:sans-serif;padding:40px;text-align:center;'>"
            "<h2>Invalid or expired unsubscribe link</h2>"
            "<p>Please contact the sender directly to opt out.</p></body></html>",
            status_code=400,
        )
    add_unsubscribed_email(email_addr, reason="Clicked unsubscribe link", campaign_id=cid)
    return HTMLResponse(
        f"<html><body style='font-family:sans-serif;padding:48px;text-align:center;background:#f8fafc;color:#0f172a;'>"
        f"<div style='max-width:460px;margin:auto;background:#fff;padding:32px;border-radius:16px;border:1px solid #e2e8f0;'>"
        f"<h2 style='margin:0 0 8px;color:#1b82e2;'>You have been unsubscribed</h2>"
        f"<p style='font-size:14px;color:#475569;'><b>{email_addr}</b> will no longer receive campaign emails from us.</p>"
        f"</div></body></html>"
    )


@app.get("/api/unsubscribed")
def list_unsubscribed(auth: bool = Depends(verify_user)):
    items = list(get_unsubscribed_emails().values())
    return sorted(items, key=lambda x: x.get("unsubscribed_at", ""), reverse=True)


_TRANSPARENT_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)


def _decode_tracking_meta(tracking_id: str) -> dict:
    parts = (tracking_id or "").split("__")
    session_id = parts[0] if parts else ""
    email_addr = ""
    if len(parts) >= 3 and parts[2]:
        try:
            pad = "=" * (-len(parts[2]) % 4)
            email_addr = base64.urlsafe_b64decode((parts[2] + pad).encode("ascii")).decode("utf-8").strip().lower()
        except Exception:
            email_addr = ""
    sess = get_session(session_id) if session_id else None
    variant = parts[3] if len(parts) >= 4 and parts[3] in ("A", "B") else "A"
    return {
        "campaign_id": session_id,
        "email": email_addr,
        "variant": variant,
        "created_by": (sess.get("created_by") if sess else "Admin") or "Admin",
    }


@app.get("/api/track/open/{tracking_id}.png")
def track_email_open(tracking_id: str):
    try:
        record_tracking_event("open", tracking_id, _decode_tracking_meta(tracking_id))
    except Exception:
        pass
    return Response(content=_TRANSPARENT_PNG, media_type="image/png", headers={"Cache-Control": "no-store, no-cache"})


@app.get("/api/track/click/{tracking_id}")
def track_email_click(tracking_id: str, url: str = ""):
    try:
        meta = _decode_tracking_meta(tracking_id)
        meta["url"] = url
        record_tracking_event("click", tracking_id, meta)
    except Exception:
        pass
    target = url.strip() if url and url.strip().lower().startswith(("http://", "https://")) else "/"
    return RedirectResponse(url=target, status_code=302)


@app.get("/api/tracking/stats")
def get_tracking_stats(authorization: Optional[str] = Header(None), auth: bool = Depends(verify_user)):
    events = get_tracking_events()
    if not _is_admin_auth(authorization):
        uname_l = _get_username_from_auth(authorization).strip().lower()
        events = [e for e in events if (e.get("created_by") or "admin").strip().lower() == uname_l]
    opens = [e for e in events if e.get("event_type") == "open"]
    clicks = [e for e in events if e.get("event_type") == "click"]
    var_a_opens = sum(1 for e in opens if (e.get("variant") or "A") == "A")
    var_b_opens = sum(1 for e in opens if e.get("variant") == "B")
    var_a_clicks = sum(1 for e in clicks if (e.get("variant") or "A") == "A")
    var_b_clicks = sum(1 for e in clicks if e.get("variant") == "B")
    return {
        "opens": len(opens),
        "clicks": len(clicks),
        "unique_open_emails": len({e.get("email") for e in opens if e.get("email")}),
        "unique_click_emails": len({e.get("email") for e in clicks if e.get("email")}),
        "variant_a": {"opens": var_a_opens, "clicks": var_a_clicks},
        "variant_b": {"opens": var_b_opens, "clicks": var_b_clicks},
        "recent": events[:50],
    }


class AiDraftRequest(BaseModel):
    prompt: Optional[str] = ""
    subject: Optional[str] = ""
    body: Optional[str] = ""
    tone: Optional[str] = "professional"
    mode: str = "generate"


@app.post("/api/ai/draft-email")
def ai_draft_email(req: AiDraftRequest, auth: bool = Depends(verify_user)):
    api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key:
        raise HTTPException(status_code=503, detail="GEMINI_API_KEY is not configured in .env.")
    model = (os.environ.get("GEMINI_MODEL") or "gemini-2.5-flash").strip()
    import urllib.request
    import urllib.error

    if req.mode == "rewrite":
        instruction = (
            f"Rewrite and improve this cold outreach email in a {req.tone or 'professional'} tone. "
            f"Preserve or include {{first_name}} and {{company_name}} merge tags where natural.\n"
            f"Current Subject: {req.subject or ''}\n"
            f"Current Body: {req.body or ''}\n"
            f"Extra guidance: {req.prompt or 'Keep it concise, clear, and engaging.'}\n"
        )
    else:
        instruction = (
            f"Write a concise, high-converting cold outreach email in a {req.tone or 'professional'} tone "
            f"for this goal: {req.prompt or 'B2B service introduction'}. "
            f"Use {{first_name}} and {{company_name}} merge tags naturally.\n"
        )
    full_prompt = instruction + 'Respond ONLY with valid JSON matching {"subject": "...", "body": "..."} with plain newlines in body.'
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    payload = json.dumps({
        "contents": [{"parts": [{"text": full_prompt}]}],
        "generationConfig": {"responseMimeType": "application/json"},
    }).encode("utf-8")
    try:
        http_req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(http_req, timeout=25) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        text_out = raw["candidates"][0]["content"]["parts"][0]["text"].strip()
        if text_out.startswith("```"):
            text_out = re.sub(r"^```(?:json)?\s*|\s*```$", "", text_out, flags=re.S).strip()
        parsed = json.loads(text_out)
        return {
            "success": True,
            "subject": str(parsed.get("subject") or "").strip(),
            "body": str(parsed.get("body") or "").strip(),
        }
    except urllib.error.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"Gemini API error (HTTP {e.code}).")
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"AI draft generation failed: {type(e).__name__}")


@app.get("/api/senders/{sender_id}/dns-health")
def check_sender_dns_health(sender_id: str, auth: bool = Depends(verify_user)):
    senders = get_senders()
    sender = next((s for s in senders if s.get("id") == sender_id), None)
    if not sender:
        raise HTTPException(status_code=404, detail="Email account not found.")
    email_addr = (sender.get("email") or "").strip()
    if "@" not in email_addr:
        raise HTTPException(status_code=400, detail="Invalid sender email address.")
    domain = email_addr.split("@", 1)[1].lower()
    try:
        import dns.resolver
    except ImportError:
        raise HTTPException(status_code=503, detail="dnspython is not installed on the server.")

    def _txt(name: str) -> list[str]:
        try:
            ans = dns.resolver.resolve(name, "TXT", lifetime=4.0)
            return ["".join(seg.decode("utf-8", errors="ignore") for seg in r.strings) for r in ans]
        except Exception:
            return []

    spf_records = [t for t in _txt(domain) if "v=spf1" in t.lower()]
    dmarc_records = [t for t in _txt(f"_dmarc.{domain}") if "v=dmarc1" in t.lower()]
    dkim_selector = ""
    for sel in ("default", "google", "selector1", "selector2", "mail", "dkim", "k1", "s1", "s2"):
        recs = _txt(f"{sel}._domainkey.{domain}")
        if any("v=dkim1" in t.lower() or "k=rsa" in t.lower() for t in recs):
            dkim_selector = sel
            break
    return {
        "domain": domain,
        "spf": {"valid": bool(spf_records), "record": spf_records[0] if spf_records else ""},
        "dkim": {"valid": bool(dkim_selector), "selector": dkim_selector},
        "dmarc": {"valid": bool(dmarc_records), "record": dmarc_records[0] if dmarc_records else ""},
    }


if __name__ == "__main__":
    import argparse
    import uvicorn
    default_port = int(os.environ.get("PORT", 5000))
    default_host = os.environ.get("HOST", "0.0.0.0")
    parser = argparse.ArgumentParser(description="Profilent Mass Mail Sender")
    parser.add_argument("--port", type=int, default=default_port, help=f"Server port (default {default_port})")
    parser.add_argument("--ngrok", action="store_true", help="Launch public ngrok tunnel automatically")
    parser.add_argument("--token", type=str, default=None, help="Ngrok authtoken")
    parser.add_argument("--reload", action="store_true", help="Enable auto-reload for local development")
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

    dev_reload = args.reload or os.environ.get("DEV_RELOAD", "false").strip().lower() in ("1", "true", "yes")
    uvicorn.run(
        "backend.app:app",
        host=default_host,
        port=args.port,
        reload=dev_reload,
        workers=1,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )
