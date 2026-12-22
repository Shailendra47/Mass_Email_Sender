import base64
import email as email_pkg
import hashlib
import hmac
import imaplib
import mimetypes
import os
import random
import re
import smtplib
import ssl
import tempfile
import time
import urllib.parse
from email.header import decode_header
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from pathlib import Path
import threading

from databases.data_manager import (
    get_senders, increment_daily_count, load_daily_counts,
    append_log_csv, get_session, update_session, get_bounced_emails, add_bounced_email,
    get_unsubscribed_emails,
)

NETWORK_TIMEOUT_SECONDS = 30
MAX_CONNECTION_ATTEMPTS = 2
RETRY_DELAY_SECONDS = 5

# Global in-memory task tracker for active sending sessions
ACTIVE_TASKS = {}
_WORKER_SEMAPHORE = threading.BoundedSemaphore(4)
_HTML_TAG_RE = re.compile(r'<[^>]+>')
_SSL_CONTEXT = ssl.create_default_context()
_BOUNCE_KEYWORDS = (
    "refused recipient", "550", "551", "552", "553", "554",
    "user unknown", "does not exist", "mailbox unavailable",
    "recipient address rejected", "no such user", "undeliverable",
    "unknown user", "invalid recipient", "bounce"
)

def _is_bounce_error(details_msg: str) -> bool:
    low = (details_msg or "").lower()
    return any(kw in low for kw in _BOUNCE_KEYWORDS)

_MERGE_TAG_RE = re.compile(r"\{\{?\s*([a-zA-Z0-9_]+)\s*\}?\}")
_MERGE_ALIASES = {
    "first_name": ("first_name", "firstname", "fname", "name"),
    "firstname": ("first_name", "firstname", "fname", "name"),
    "fname": ("first_name", "firstname", "fname", "name"),
    "name": ("first_name", "name", "firstname"),
    "last_name": ("last_name", "lastname", "lname", "surname"),
    "lastname": ("last_name", "lastname", "lname", "surname"),
    "lname": ("last_name", "lastname", "lname", "surname"),
    "company_name": ("company_name", "companyname", "company", "organization", "org"),
    "companyname": ("company_name", "companyname", "company", "organization", "org"),
    "company": ("company_name", "company", "companyname", "organization", "org"),
    "job_title": ("job_title", "jobtitle", "title", "role", "position"),
    "jobtitle": ("job_title", "jobtitle", "title", "role", "position"),
    "title": ("job_title", "title", "role"),
    "website": ("website", "site", "web", "domain", "url"),
    "email": ("email", "email_address", "mail"),
    "email_address": ("email", "email_address", "mail"),
}
_SPINTAX_RE = re.compile(r"\{([^{}]*\|[^{}]*)\}")


def resolve_spintax(text: str) -> str:
    """Resolve {opt1|opt2|...} spintax variations (supports nested spintax)."""
    if not text or "|" not in text:
        return text or ""
    cur = text
    for _ in range(10):
        nxt = _SPINTAX_RE.sub(lambda m: random.choice(m.group(1).split("|")), cur)
        if nxt == cur:
            break
        cur = nxt
    return cur


def is_within_business_hours(now_dt=None) -> bool:
    """Return True if local time is Monday-Friday between 09:00 and 17:00."""
    import datetime as _dt
    dt = now_dt or _dt.datetime.now()
    return dt.weekday() < 5 and (9 <= dt.hour < 17)


def personalize_text(template: str, contact: dict) -> str:
    """Resolve spintax and safely replace {field} or {{field}} merge tags with contact dictionary values."""
    if not template:
        return ""
    template = resolve_spintax(template)
    lower_map = {str(k).strip().lower(): ("" if v is None else str(v)) for k, v in (contact or {}).items()}

    def _replace(match):
        key = match.group(1).strip().lower()
        if key in lower_map and lower_map[key] != "":
            return lower_map[key]
        for alias in _MERGE_ALIASES.get(key, ()):
            if alias in lower_map and lower_map[alias] != "":
                return lower_map[alias]
        return ""

    return _MERGE_TAG_RE.sub(_replace, template)


_UNSUB_SECRET = os.environ.get("UNSUB_SECRET", "profilent-unsub-secret-key").encode("utf-8")


def _sign_unsub_email(email_addr: str) -> str:
    clean = (email_addr or "").strip().lower().encode("utf-8")
    return hmac.new(_UNSUB_SECRET, clean, hashlib.sha256).hexdigest()[:24]


def build_unsubscribe_url(email_addr: str, base_url: str = "", campaign_id: str = "") -> str:
    clean = (email_addr or "").strip().lower()
    if not clean:
        return ""
    e_b64 = base64.urlsafe_b64encode(clean.encode("utf-8")).decode("ascii").rstrip("=")
    sig = _sign_unsub_email(clean)
    qs = urllib.parse.urlencode({"e": e_b64, "sig": sig, "cid": campaign_id or ""})
    prefix = (base_url or "").rstrip("/")
    return f"{prefix}/unsubscribe?{qs}" if prefix else f"/unsubscribe?{qs}"


def verify_unsubscribe_token(e_b64: str, sig: str) -> str | None:
    if not e_b64 or not sig:
        return None
    try:
        pad = "=" * (-len(e_b64) % 4)
        email_addr = base64.urlsafe_b64decode((e_b64 + pad).encode("ascii")).decode("utf-8").strip().lower()
        expected = _sign_unsub_email(email_addr)
        if hmac.compare_digest(expected, sig.strip()):
            return email_addr
    except Exception:
        pass
    return None


def make_email_message(
    sender_dict: dict,
    recipient: str,
    subject_tpl: str,
    body_tpl: str,
    signature: str,
    contact: dict,
    attachments: list[dict] | None = None,
    tracking_id: str | None = None,
    tracking_base_url: str = "",
    track_opens: bool = False,
    track_clicks: bool = False,
) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = f"{sender_dict.get('display_name', '')} <{sender_dict['email']}>" if sender_dict.get('display_name') else sender_dict["email"]
    msg["To"] = recipient
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid()

    merged_contact = dict(contact or {})
    if not merged_contact.get("unsubscribe_link"):
        merged_contact["unsubscribe_link"] = build_unsubscribe_url(recipient, tracking_base_url)

    subject = personalize_text(subject_tpl, merged_contact)
    msg["Subject"] = subject

    body = personalize_text(body_tpl, merged_contact)
    if signature:
        full_text = f"{body.rstrip()}\n\n{signature}\n"
    else:
        full_text = body

    is_html = bool(re.search(r"<(p|div|br|b|strong|i|em|u|s|strike|ul|ol|li|a|span|font)\b", full_text, re.I))
    if is_html or ((track_opens or track_clicks) and tracking_id and tracking_base_url):
        plain_text = re.sub(r"<br\s*/?>|</p>|</div>|</li>", "\n", full_text, flags=re.I)
        plain_text = _HTML_TAG_RE.sub('', plain_text).strip()
        msg.set_content(plain_text)
        sig_html = f"<br><br>{signature.replace(chr(10), '<br>')}" if signature else ""
        body_html_part = body.rstrip() if is_html else body.rstrip().replace("\n", "<br>")
        html_body = f"{body_html_part}{sig_html}"
        if track_clicks and tracking_id and tracking_base_url:
            base_clean = tracking_base_url.rstrip("/")
            def _wrap_href(m):
                raw_url = m.group(2)
                if not raw_url.lower().startswith(("http://", "https://")) or "/unsubscribe" in raw_url:
                    return m.group(0)
                wrapped = f"{base_clean}/api/track/click/{tracking_id}?url={urllib.parse.quote(raw_url, safe='')}"
                return f'{m.group(1)}href="{wrapped}"'
            html_body = re.sub(r'(<a\b[^>]*?\s)href=["\']([^"\']+)["\']', _wrap_href, html_body, flags=re.I)
        if track_opens and tracking_id and tracking_base_url:
            base_clean = tracking_base_url.rstrip("/")
            html_body += f'<img src="{base_clean}/api/track/open/{tracking_id}.png" width="1" height="1" alt="" style="display:none;" />'
        msg.add_alternative(html_body, subtype="html")
    else:
        msg.set_content(full_text)

    if attachments:
        att_dir = Path(tempfile.gettempdir()) / "massmailsender_attachments"
        for att in attachments:
            stored_name = att.get("stored_name") or ""
            orig_name = att.get("filename") or stored_name
            if not stored_name:
                continue
            file_path = att_dir / stored_name
            if not file_path.exists() or not file_path.is_file():
                continue
            ctype, encoding = mimetypes.guess_type(orig_name)
            if ctype is None or encoding is not None:
                ctype = att.get("content_type") or "application/octet-stream"
            maintype, subtype = ctype.split("/", 1) if "/" in ctype else ("application", "octet-stream")
            try:
                file_bytes = file_path.read_bytes()
                msg.add_attachment(file_bytes, maintype=maintype, subtype=subtype, filename=orig_name)
            except Exception:
                pass

    return msg

def _imap_folder_name(list_line) -> str:
    line = list_line.decode("utf-8", errors="replace") if isinstance(list_line, bytes) else str(list_line)
    quoted = re.findall(r'"((?:[^"\\]|\\.)*)"', line)
    if quoted:
        return quoted[-1].replace('\\"', '"').replace('\\\\', '\\')
    parts = line.rsplit(" ", 1)
    return parts[-1].strip().strip('"') if parts else ""

def _quote_imap_mailbox(folder: str) -> str:
    clean = (folder or "").strip()
    if not clean:
        return clean
    if clean.startswith('"') and clean.endswith('"'):
        return clean
    if any(ch in clean for ch in (" ", "\t", "(", ")", "{", "}", "%", "*")):
        escaped = clean.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return clean


def save_to_sent_folder(sender: dict, password: str, message: EmailMessage) -> bool:
    """Save sent copy to IMAP Sent folder (supports Gmail '[Gmail]/Sent Mail', Hostinger, Outlook)."""
    imap_server = (sender.get("imap_server") or "").strip().lower()
    smtp_server = (sender.get("smtp_server") or "").strip().lower()
    if not imap_server or not password:
        return False
    # Gmail's own SMTP server automatically places every sent email in [Gmail]/Sent Mail;
    # skipping redundant APPEND avoids duplicate messages in Gmail Sent.
    if "smtp.gmail.com" in smtp_server and "imap.gmail.com" in imap_server:
        return True
    try:
        with imaplib.IMAP4_SSL(
            sender["imap_server"],
            int(sender.get("imap_port", 993)),
            ssl_context=_SSL_CONTEXT,
            timeout=NETWORK_TIMEOUT_SECONDS,
        ) as mailbox:
            mailbox.login(sender["email"], password)
            status, folder_rows = mailbox.list()
            if status != "OK" or not folder_rows:
                return False

            sent_candidates = []
            configured = (sender.get("sent_folder") or "").strip()
            if configured:
                sent_candidates.append(configured)

            # Prioritize folders explicitly tagged with IMAP \Sent attribute (e.g. "[Gmail]/Sent Mail")
            flagged_sent = []
            named_sent = []
            for row in folder_rows:
                raw = row.decode("utf-8", errors="replace") if isinstance(row, bytes) else str(row)
                name = _imap_folder_name(row)
                if not name:
                    continue
                if "\\sent" in raw.lower():
                    flagged_sent.append(name)
                elif "sent" in name.lower():
                    named_sent.append(name)

            for name in flagged_sent + named_sent + ["[Gmail]/Sent Mail", "INBOX.Sent", "Sent", "Sent Items"]:
                if name and name not in sent_candidates:
                    sent_candidates.append(name)

            for folder in sent_candidates:
                quoted = _quote_imap_mailbox(folder)
                sel_status, _ = mailbox.select(quoted)
                if sel_status != "OK":
                    continue
                app_status, _ = mailbox.append(
                    quoted,
                    "\\Seen",
                    imaplib.Time2Internaldate(time.time()),
                    message.as_bytes(),
                )
                if app_status == "OK":
                    return True
    except Exception as e:
        print(f"[IMAP] Notice: Could not save copy to sent folder: {e}")
    return False

def _connect_smtp_once(server: str, port: int, email_addr: str, password: str, timeout: int):
    """Open and authenticate a single SMTP connection, closing socket on failure."""
    smtp = None
    try:
        if int(port) == 465:
            smtp = smtplib.SMTP_SSL(server, 465, context=_SSL_CONTEXT, timeout=timeout)
        else:
            smtp = smtplib.SMTP(server, int(port), timeout=timeout)
            smtp.ehlo()
            smtp.starttls(context=_SSL_CONTEXT)
            smtp.ehlo()
        smtp.login(email_addr, password)
        return smtp
    except Exception:
        if smtp is not None:
            try:
                smtp.close()
            except Exception:
                pass
        raise


def _smtp_port_candidates(configured_port: int) -> list[int]:
    ports = [int(configured_port or 465)]
    for fallback in (587, 465):
        if fallback not in ports:
            ports.append(fallback)
    return ports


def test_smtp_connection(sender: dict, password: str) -> tuple[bool, str]:
    """Test connection and authentication to the SMTP server (with 465/587 TLS fallback)."""
    port = int(sender.get("smtp_port", 465) or 465)
    server = sender.get("smtp_server", "smtp.hostinger.com")
    last_err = None

    for idx, cand_port in enumerate(_smtp_port_candidates(port)):
        try:
            smtp = _connect_smtp_once(server, cand_port, sender["email"], password, timeout=15)
            try:
                smtp.quit()
            except Exception:
                pass
            mode = "SSL" if cand_port == 465 else "STARTTLS"
            if idx == 0:
                return True, f"SMTP connection and authentication successful ({mode} port {cand_port})!"
            return True, f"SMTP connection successful via fallback ({mode} port {cand_port})!"
        except smtplib.SMTPAuthenticationError as e:
            return False, f"Authentication failed: Invalid email or password ({e.smtp_code}: {e.smtp_error.decode() if isinstance(e.smtp_error, bytes) else e.smtp_error})"
        except (smtplib.SMTPServerDisconnected, OSError, ssl.SSLError, TimeoutError) as e:
            last_err = e
            continue
        except Exception as e:
            return False, f"Connection failed: {type(e).__name__}: {str(e)}"

    return False, f"Connection failed: {type(last_err).__name__}: {str(last_err)}"


def _open_smtp_connection(sender: dict, password: str):
    port = int(sender.get("smtp_port", 465) or 465)
    server = sender.get("smtp_server", "smtp.hostinger.com")
    last_err: Exception | None = None
    for idx, cand_port in enumerate(_smtp_port_candidates(port)):
        try:
            if idx > 0:
                time.sleep(1.0)
            return _connect_smtp_once(server, cand_port, sender["email"], password, timeout=NETWORK_TIMEOUT_SECONDS)
        except smtplib.SMTPAuthenticationError:
            raise
        except (smtplib.SMTPServerDisconnected, OSError, ssl.SSLError, TimeoutError) as e:
            last_err = e
            continue
    if last_err is not None:
        raise last_err
    raise ConnectionError("Unable to establish SMTP connection.")


def send_one(
    sender: dict,
    recipient: str,
    password: str,
    contact: dict,
    subject_tpl: str,
    body_tpl: str,
    signature: str,
    attachments: list[dict] | None = None,
    tracking_id: str | None = None,
    tracking_base_url: str = "",
    track_opens: bool = False,
    track_clicks: bool = False,
    smtp_pool: dict | None = None,
) -> tuple[str, str, EmailMessage | None]:
    """
    Send an email to a single recipient (reusing pooled SMTP connection when smtp_pool is provided).
    Returns: (STATUS, DETAILS, MESSAGE)
    STATUS in ["SENT", "FAILED", "UNKNOWN"]
    """
    message = make_email_message(
        sender,
        recipient,
        subject_tpl,
        body_tpl,
        signature,
        contact,
        attachments=attachments,
        tracking_id=tracking_id,
        tracking_base_url=tracking_base_url,
        track_opens=track_opens,
        track_clicks=track_clicks,
    )
    sender_key = sender.get("id") or sender.get("email") or "default"
    smtp = None
    reused = False

    if smtp_pool is not None and sender_key in smtp_pool:
        cand_conn = smtp_pool[sender_key]
        try:
            code, _ = cand_conn.noop()
            if code == 250:
                smtp = cand_conn
                reused = True
        except Exception:
            try:
                cand_conn.close()
            except Exception:
                pass
            smtp_pool.pop(sender_key, None)

    if smtp is None:
        try:
            smtp = _open_smtp_connection(sender, password)
            if smtp_pool is not None:
                smtp_pool[sender_key] = smtp
        except Exception as e:
            return "FAILED", f"SMTP Connection/Auth Error: {type(e).__name__}: {str(e)}", message

    try:
        refused = smtp.send_message(message)
        if smtp_pool is None:
            try:
                smtp.quit()
            except Exception:
                pass

        if recipient in refused:
            return "FAILED", "SMTP server refused recipient address.", message

        return "SENT", "SMTP accepted the message successfully.", message

    except smtplib.SMTPServerDisconnected as e:
        if smtp_pool is not None:
            smtp_pool.pop(sender_key, None)
        try:
            smtp.close()
        except Exception:
            pass
        if reused:
            return "FAILED", f"Pooled SMTP connection reset: {str(e)}", message
        return "FAILED", f"SMTP Disconnected: {str(e)}", message
    except Exception as e:
        if smtp_pool is not None:
            smtp_pool.pop(sender_key, None)
        try:
            smtp.close()
        except Exception:
            pass
        return "UNKNOWN", f"Transmission uncertain: {type(e).__name__}: {str(e)}", message

def run_sending_job(
    session_id: str,
    sender_ids: list[str],
    recipients: list[dict],
    subject_tpl: str,
    body_tpl: str,
    signature: str,
    dry_run: bool = False,
    pause_seconds: float = 3.0,
    sender_passwords: dict | None = None,
    sender_batch_limits: dict | None = None,
    attachments: list[dict] | None = None,
    tracking_base_url: str = "",
    track_opens: bool = False,
    track_clicks: bool = False,
    ab_enabled: bool = False,
    subject_b: str = "",
    body_b: str = "",
    business_hours_only: bool = False,
):
    """
    Background worker thread function that processes a batch sending session.
    Updates in-memory status and persists to database/JSON.
    """
    if sender_passwords is None:
        sender_passwords = {}
    if sender_batch_limits is None:
        sender_batch_limits = {}

    all_senders = {s["id"]: s for s in get_senders()}
    selected_senders = [all_senders[sid] for sid in sender_ids if sid in all_senders and all_senders[sid].get("is_active", True)]

    if not selected_senders:
        # Fallback to any active sender
        selected_senders = [s for s in all_senders.values() if s.get("is_active", True)]

    total = len(recipients)
    ACTIVE_TASKS[session_id] = {
        "session_id": session_id,
        "total": total,
        "processed": 0,
        "sent": 0,
        "failed": 0,
        "status": "in_progress",
        "current_recipient": "",
        "logs": [],
        "dry_run": dry_run
    }

    results = []
    sent_count = 0
    failed_count = 0
    sender_idx = 0
    session_sent_by_sender: dict[str, int] = {}
    smtp_pool: dict = {}
    bounced_set = {k.strip().lower() for k in get_bounced_emails().keys() if k}
    unsub_set = {k.strip().lower() for k in get_unsubscribed_emails().keys() if k}
    counts = load_daily_counts()

    _WORKER_SEMAPHORE.acquire()
    try:
        for idx, contact in enumerate(recipients):
            if ACTIVE_TASKS[session_id].get("cancel_requested"):
                break
            recipient_email = contact.get("email", "").strip().lower()
            if not recipient_email:
                continue

            ACTIVE_TASKS[session_id]["current_recipient"] = recipient_email
            ACTIVE_TASKS[session_id]["processed"] = idx + 1

            # Business hours sending window check (Mon-Fri 9 AM - 5 PM)
            if business_hours_only and not dry_run:
                while not is_within_business_hours():
                    if ACTIVE_TASKS[session_id].get("cancel_requested"):
                        break
                    ACTIVE_TASKS[session_id]["is_waiting"] = True
                    ACTIVE_TASKS[session_id]["status_note"] = "Paused: outside business hours (Mon-Fri 9 AM - 5 PM)"
                    time.sleep(1)
                ACTIVE_TASKS[session_id].pop("status_note", None)
                ACTIVE_TASKS[session_id]["is_waiting"] = False
                if ACTIVE_TASKS[session_id].get("cancel_requested"):
                    break

            # A/B Split Testing: 50/50 Variant A vs Variant B
            variant = "B" if (ab_enabled and (subject_b or body_b) and (idx % 2 == 1)) else "A"
            eff_subject_tpl = (subject_b or subject_tpl) if variant == "B" else subject_tpl
            eff_body_tpl = (body_b or body_tpl) if variant == "B" else body_tpl

            # Skip any previously bounced or unsubscribed email so it is never sent again
            is_unsub = recipient_email in unsub_set
            if is_unsub or recipient_email in bounced_set:
                bounce_msg = "Skipped: recipient unsubscribed (suppressed)." if is_unsub else "Skipped: previously bounced email (suppressed)."
                failed_count += 1
                ACTIVE_TASKS[session_id]["failed"] = failed_count
                log_entry = {
                    "recipient": recipient_email,
                    "name": f"{contact.get('first_name', '')} {contact.get('last_name', '')}".strip(),
                    "company": contact.get("company_name", ""),
                    "sender": "suppressed",
                    "status": "failed",
                    "details": bounce_msg,
                    "timestamp": time.strftime("%H:%M:%S")
                }
                results.append(log_entry)
                ACTIVE_TASKS[session_id]["logs"].append(log_entry)
                continue

            # Round robin sender selection respecting per-job set amount & daily quota
            sender = None
            for _ in range(len(selected_senders)):
                cand = selected_senders[sender_idx % len(selected_senders)]
                sender_idx += 1
                cand_id = cand["id"]
                cand_email = cand["email"].lower()
                batch_cap = sender_batch_limits.get(cand_id)
                under_batch = batch_cap is None or session_sent_by_sender.get(cand_id, 0) < int(batch_cap)
                eff_max = cand.get("effective_max_emails", cand.get("max_emails", 200))
                under_daily = dry_run or (eff_max is not None and int(eff_max) <= 0) or counts.get(cand_email, 0) < int(eff_max if eff_max is not None else 200)
                if under_batch and under_daily:
                    sender = cand
                    break

            if not sender:
                error_msg = "All selected senders reached their set mail amount or daily quota."
                ACTIVE_TASKS[session_id]["logs"].append({
                    "recipient": recipient_email,
                    "status": "failed",
                    "details": error_msg
                })
                results.append({
                    "recipient": recipient_email,
                    "name": f"{contact.get('first_name', '')} {contact.get('last_name', '')}".strip(),
                    "company": contact.get("company_name", ""),
                    "status": "failed",
                    "details": error_msg
                })
                failed_count += 1
                ACTIVE_TASKS[session_id]["failed"] = failed_count
                break

            sender_email = sender["email"]
            # Look up password
            password = sender_passwords.get(sender["id"]) or sender_passwords.get(sender_email) or sender.get("password", "")

            if dry_run:
                # DRY RUN SIMULATION
                status = "sent"
                details = "[DRY RUN] Simulation successful. Email formatted and ready."
                time.sleep(0.5) # small simulation delay
                sent_count += 1
                session_sent_by_sender[sender["id"]] = session_sent_by_sender.get(sender["id"], 0) + 1
                ACTIVE_TASKS[session_id]["sent"] = sent_count
            else:
                # REAL SENDING
                if not password:
                    status = "failed"
                    details = f"Password for {sender_email} is not configured or provided."
                    failed_count += 1
                    ACTIVE_TASKS[session_id]["failed"] = failed_count
                else:
                    success = False
                    status = ""
                    details = ""
                    for attempt in range(1, MAX_CONNECTION_ATTEMPTS + 1):
                        effective_sig = (sender.get("signature") or "").strip() or signature
                        res_status, res_details, sent_msg = send_one(
                            sender=sender,
                            recipient=recipient_email,
                            password=password,
                            contact=contact,
                            subject_tpl=eff_subject_tpl,
                            body_tpl=eff_body_tpl,
                            signature=effective_sig,
                            attachments=attachments,
                            tracking_id=f"{session_id}__{idx}__{base64.urlsafe_b64encode(recipient_email.encode('utf-8')).decode('ascii').rstrip('=')}__{variant}",
                            tracking_base_url=tracking_base_url,
                            track_opens=track_opens,
                            track_clicks=track_clicks,
                            smtp_pool=smtp_pool,
                        )

                        if res_status == "SENT":
                            status = "sent"
                            details = "SMTP accepted the message."
                            increment_daily_count(sender_email)
                            counts[sender_email] = counts.get(sender_email, 0) + 1
                            if sender.get("imap_server") and password:
                                threading.Thread(
                                    target=save_to_sent_folder,
                                    args=(sender, password, sent_msg),
                                    daemon=True
                                ).start()
                            sent_count += 1
                            session_sent_by_sender[sender["id"]] = session_sent_by_sender.get(sender["id"], 0) + 1
                            ACTIVE_TASKS[session_id]["sent"] = sent_count
                            success = True
                            break
                        elif res_status == "UNKNOWN":
                            status = "failed"
                            details = f"Uncertain: {res_details}"
                            failed_count += 1
                            ACTIVE_TASKS[session_id]["failed"] = failed_count
                            break
                        else:
                            details = f"Attempt {attempt}: {res_details}"
                            if attempt < MAX_CONNECTION_ATTEMPTS:
                                time.sleep(RETRY_DELAY_SECONDS * (2 ** (attempt - 1)))

                    if not success and status != "failed":
                        status = "failed"
                        failed_count += 1
                        ACTIVE_TASKS[session_id]["failed"] = failed_count

                    if status == "failed" and _is_bounce_error(details):
                        ses_owner = (get_session(session_id) or {}).get("created_by", "Admin")
                        add_bounced_email(recipient_email, details, created_by=ses_owner)

            # Log to sent_log.csv
            append_log_csv(
                recipient=recipient_email,
                sender=sender_email,
                status=status,
                details=details
            )

            log_entry = {
                "recipient": recipient_email,
                "name": f"{contact.get('first_name', '')} {contact.get('last_name', '')}".strip(),
                "company": contact.get("company_name", ""),
                "sender": sender_email,
                "variant": variant,
                "status": status,
                "details": details,
                "timestamp": time.strftime("%H:%M:%S")
            }
            results.append(log_entry)
            ACTIVE_TASKS[session_id]["logs"].append(log_entry)
            if (idx + 1) % 5 == 0:
                try:
                    update_session(session_id, {
                        "sent_count": sent_count,
                        "failed_count": failed_count,
                        "details": results,
                    })
                except Exception:
                    pass

            # Throttle gap between emails (honor sender jittered min/max delay if configured)
            if idx < total - 1 and not dry_run:
                ACTIVE_TASKS[session_id]["is_waiting"] = True
                s_min = float(sender.get("min_delay_sec") or 0)
                s_max = float(sender.get("max_delay_sec") or 0)
                if s_max > 0 and s_max >= s_min:
                    remaining_pause = round(random.uniform(s_min, s_max), 1)
                else:
                    remaining_pause = float(pause_seconds)
                ACTIVE_TASKS[session_id]["wait_seconds_remaining"] = remaining_pause
                while remaining_pause > 0:
                    if ACTIVE_TASKS[session_id].get("cancel_requested"):
                        break
                    step = min(1.0, remaining_pause)
                    time.sleep(step)
                    remaining_pause -= step
                    ACTIVE_TASKS[session_id]["wait_seconds_remaining"] = round(remaining_pause, 1)
                ACTIVE_TASKS[session_id]["is_waiting"] = False
                if ACTIVE_TASKS[session_id].get("cancel_requested"):
                    break

        was_cancelled = bool(ACTIVE_TASKS[session_id].get("cancel_requested"))
        if was_cancelled:
            ACTIVE_TASKS[session_id]["is_waiting"] = False
            ACTIVE_TASKS[session_id]["wait_seconds_remaining"] = 0
            ACTIVE_TASKS[session_id]["logs"].append({
                "recipient": "system",
                "status": "cancelled",
                "details": "Dispatch cancelled by user."
            })
            final_status = "cancelled"
        else:
            final_status = "completed" if failed_count == 0 else ("partial" if sent_count > 0 else "failed")
        ACTIVE_TASKS[session_id]["status"] = final_status

        # Update session in data store
        update_session(session_id, {
            "sent_count": sent_count,
            "failed_count": failed_count,
            "status": final_status,
            "details": results
        })

        # Prune older completed tasks from memory if > 50
        if len(ACTIVE_TASKS) > 50:
            completed_keys = [k for k, v in ACTIVE_TASKS.items() if v.get("status") != "in_progress" and k != session_id]
            for k in completed_keys[:-30]:
                ACTIVE_TASKS.pop(k, None)

    except Exception as e:
        ACTIVE_TASKS[session_id]["status"] = "error"
        ACTIVE_TASKS[session_id]["error"] = str(e)
        ACTIVE_TASKS[session_id]["logs"].append({
            "recipient": ACTIVE_TASKS[session_id].get("current_recipient") or "system",
            "status": "failed",
            "details": str(e)
        })
        update_session(session_id, {
            "status": "failed",
            "details": results
        })
    finally:
        for _conn in list(smtp_pool.values()):
            try:
                _conn.quit()
            except Exception:
                try:
                    _conn.close()
                except Exception:
                    pass
        smtp_pool.clear()
        _WORKER_SEMAPHORE.release()

def cancel_sending_task(session_id: str) -> bool:
    """Signal an active background sending session to stop immediately."""
    task = ACTIVE_TASKS.get(session_id)
    if not task:
        return False
    task["cancel_requested"] = True
    if task.get("status") == "in_progress":
        task["status"] = "cancelling"
    return True

def start_sending_background(
    session_id: str,
    sender_ids: list[str],
    recipients: list[dict],
    subject_tpl: str,
    body_tpl: str,
    signature: str,
    dry_run: bool = False,
    pause_seconds: float = 3.0,
    sender_passwords: dict | None = None,
    sender_batch_limits: dict | None = None,
    attachments: list[dict] | None = None,
    tracking_base_url: str = "",
    track_opens: bool = False,
    track_clicks: bool = False,
    ab_enabled: bool = False,
    subject_b: str = "",
    body_b: str = "",
    business_hours_only: bool = False,
):
    thread = threading.Thread(
        target=run_sending_job,
        args=(
            session_id,
            sender_ids,
            recipients,
            subject_tpl,
            body_tpl,
            signature,
            dry_run,
            pause_seconds,
            sender_passwords,
            sender_batch_limits,
            attachments,
            tracking_base_url,
            track_opens,
            track_clicks,
            ab_enabled,
            subject_b,
            body_b,
            business_hours_only,
        ),
        daemon=True
    )
    thread.start()
    return thread


def _decode_mime_header_value(raw_val: str | None) -> str:
    if not raw_val:
        return ""
    parts = []
    for chunk, charset in decode_header(raw_val):
        if isinstance(chunk, bytes):
            try:
                parts.append(chunk.decode(charset or "utf-8", errors="replace"))
            except Exception:
                parts.append(chunk.decode("utf-8", errors="replace"))
        else:
            parts.append(str(chunk))
    return "".join(parts).strip()


def _extract_email_preview(msg_obj) -> str:
    try:
        if msg_obj.is_multipart():
            for part in msg_obj.walk():
                ctype = part.get_content_type()
                disp = str(part.get("Content-Disposition") or "")
                if ctype == "text/plain" and "attachment" not in disp.lower():
                    payload = part.get_payload(decode=True)
                    if payload:
                        charset = part.get_content_charset() or "utf-8"
                        return payload.decode(charset, errors="replace").strip()[:400]
            for part in msg_obj.walk():
                ctype = part.get_content_type()
                disp = str(part.get("Content-Disposition") or "")
                if ctype == "text/html" and "attachment" not in disp.lower():
                    payload = part.get_payload(decode=True)
                    if payload:
                        charset = part.get_content_charset() or "utf-8"
                        html_text = payload.decode(charset, errors="replace")
                        return re.sub(r"<[^>]+>", " ", html_text).strip()[:400]
        else:
            payload = msg_obj.get_payload(decode=True)
            if payload:
                charset = msg_obj.get_content_charset() or "utf-8"
                text = payload.decode(charset, errors="replace")
                if msg_obj.get_content_type() == "text/html":
                    text = re.sub(r"<[^>]+>", " ", text)
                return text.strip()[:400]
    except Exception:
        pass
    return ""


_REPLIES_CACHE: dict[tuple, tuple[float, dict]] = {}
_REPLIES_TTL_SECONDS = 20.0


_BOUNCE_SENDER_MARKERS = ("mailer-daemon", "postmaster", "mail-daemon")
_BOUNCE_SUBJECT_MARKERS = (
    "undeliverable", "delivery status notification", "mail delivery failed",
    "failure notice", "returned mail", "delivery failure", "undelivered mail",
)
_EMAIL_EXTRACT_RE = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")


def _detect_and_record_imap_bounce(parsed, from_email: str, subject: str, snippet: str, sender_email: str, owner: str = "Admin") -> bool:
    """Detect async NDR/bounce emails in IMAP inbox and record the failed recipient as bounced."""
    fe_low = (from_email or "").lower()
    sub_low = (subject or "").lower()
    is_ndr = any(m in fe_low for m in _BOUNCE_SENDER_MARKERS) or any(m in sub_low for m in _BOUNCE_SUBJECT_MARKERS)
    if not is_ndr:
        return False
    candidates: list[str] = []
    xfail = parsed.get("X-Failed-Recipients")
    if xfail:
        candidates.extend(_EMAIL_EXTRACT_RE.findall(str(xfail)))
    if not candidates and snippet:
        candidates.extend(_EMAIL_EXTRACT_RE.findall(snippet))
    own_l = (sender_email or "").strip().lower()
    for cand in candidates:
        em = cand.strip().lower()
        if em and em != own_l and not any(m in em for m in _BOUNCE_SENDER_MARKERS):
            add_bounced_email(em, f"Async IMAP Bounce: {subject[:120]}", created_by=owner)
            return True
    return False


def fetch_inbox_replies(limit_per_sender: int = 15, sender_id: str | None = None, email_filter: str | None = None, force_refresh: bool = False) -> dict:
    """
    Fetch recent inbox messages (replies & incoming emails) via IMAP for configured senders.
    Optionally filter by sender_id and/or a particular email_filter address.
    Uses a short in-memory cache unless force_refresh=True.
    Returns {"replies": [...], "errors": [...]}.
    """
    clean_filter = (email_filter or "").strip().lower()
    cache_key = (limit_per_sender, sender_id or "", clean_filter)
    now = time.time()
    if not force_refresh and cache_key in _REPLIES_CACHE:
        ts, cached = _REPLIES_CACHE[cache_key]
        if (now - ts) < _REPLIES_TTL_SECONDS:
            return cached

    senders = get_senders()
    if sender_id:
        senders = [s for s in senders if s.get("id") == sender_id]

    replies = []
    errors = []

    for sender in senders:
        imap_host = (sender.get("imap_server") or "").strip()
        imap_port = int(sender.get("imap_port") or 993)
        username = (sender.get("email") or "").strip()
        password = sender.get("password") or ""

        if not imap_host or not username or not password:
            continue

        imap = None
        try:
            imap = imaplib.IMAP4_SSL(imap_host, imap_port, timeout=6)
            imap.login(username, password)
            imap.select("INBOX", readonly=True)
            if clean_filter:
                safe_q = clean_filter.replace('"', "")
                status, data = imap.search(None, "FROM", f'"{safe_q}"')
                if status != "OK" or not data or not data[0]:
                    status, data = imap.search(None, "ALL")
            else:
                status, data = imap.search(None, "ALL")
            if status != "OK" or not data or not data[0]:
                continue

            msg_ids = data[0].split()
            recent_ids = list(reversed(msg_ids[-limit_per_sender:]))
            for mid in recent_ids:
                f_status, msg_data = imap.fetch(mid, "(RFC822)")
                if f_status != "OK" or not msg_data:
                    continue
                raw_bytes = None
                for item in msg_data:
                    if isinstance(item, tuple) and len(item) >= 2:
                        raw_bytes = item[1]
                        break
                if not raw_bytes:
                    continue
                parsed = email_pkg.message_from_bytes(raw_bytes)
                subject = _decode_mime_header_value(parsed.get("Subject")) or "(No subject)"
                from_addr = _decode_mime_header_value(parsed.get("From"))
                _, from_email = parseaddr(from_addr)
                if clean_filter and clean_filter not in from_addr.lower() and clean_filter not in (from_email or "").lower():
                    continue
                date_str = _decode_mime_header_value(parsed.get("Date"))
                in_reply_to = _decode_mime_header_value(parsed.get("In-Reply-To"))
                message_id = _decode_mime_header_value(parsed.get("Message-ID"))
                snippet = _extract_email_preview(parsed)
                _detect_and_record_imap_bounce(parsed, from_email, subject, snippet, username, owner=sender.get("created_by") or "Admin")
                is_reply = bool(in_reply_to) or subject.lower().startswith("re:")
                replies.append({
                    "sender_id": sender.get("id"),
                    "sender_email": username,
                    "sender_name": sender.get("display_name") or sender.get("name") or username,
                    "from": from_addr,
                    "from_email": from_email or from_addr,
                    "subject": subject,
                    "date": date_str,
                    "snippet": snippet,
                    "is_reply": is_reply,
                    "in_reply_to": in_reply_to,
                    "message_id": message_id,
                })
        except Exception as e:
            errors.append({"sender_email": username, "error": str(e)})
        finally:
            if imap is not None:
                try:
                    imap.logout()
                except Exception:
                    pass

    result = {"replies": replies, "errors": errors}
    _REPLIES_CACHE[cache_key] = (time.time(), result)
    return result


def send_reply_email(
    sender_id: str,
    to_email: str,
    subject: str,
    body: str,
    in_reply_to: str = "",
    password_override: str = "",
) -> tuple[bool, str]:
    """Send a direct reply to a particular recipient email using a configured sender."""
    senders = get_senders()
    sender = next((s for s in senders if s.get("id") == sender_id or (s.get("email") or "").lower() == (sender_id or "").lower()), None)
    if not sender:
        return False, "Selected sender account not found."

    password = (password_override or "").strip() or (sender.get("password") or "")
    if not password:
        return False, f"No SMTP password configured for {sender.get('email')}."

    target_email = (to_email or "").strip()
    if not target_email or "@" not in target_email:
        return False, "Valid recipient email address is required."

    sig = (sender.get("signature") or "").strip()
    msg = make_email_message(
        sender_dict=sender,
        recipient=target_email,
        subject_tpl=subject or "Re: Follow-up",
        body_tpl=body or "",
        signature=sig,
        contact={"email": target_email},
    )
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = in_reply_to

    port = int(sender.get("smtp_port") or 465)
    server = sender.get("smtp_server", "smtp.hostinger.com")
    context = _SSL_CONTEXT
    smtp = None
    try:
        if port == 465:
            smtp = smtplib.SMTP_SSL(server, port, context=context, timeout=NETWORK_TIMEOUT_SECONDS)
        else:
            smtp = smtplib.SMTP(server, port, timeout=NETWORK_TIMEOUT_SECONDS)
            smtp.ehlo()
            smtp.starttls(context=context)
            smtp.ehlo()
        smtp.login(sender["email"], password)
        smtp.send_message(msg)
        increment_daily_count(sender["email"])
        return True, f"Reply sent to {target_email} from {sender['email']}."
    except Exception as e:
        return False, f"Failed to send reply: {type(e).__name__}: {str(e)}"
    finally:
        if smtp is not None:
            try:
                smtp.quit()
            except Exception:
                pass
