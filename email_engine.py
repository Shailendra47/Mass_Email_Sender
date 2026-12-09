import imaplib
import re
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
import threading

from data_manager import (
    get_senders, increment_daily_count, load_daily_counts,
    append_log_csv, update_session, is_email_bounced, add_bounced_email
)

NETWORK_TIMEOUT_SECONDS = 30
MAX_CONNECTION_ATTEMPTS = 2
RETRY_DELAY_SECONDS = 5

# Global in-memory task tracker for active sending sessions
ACTIVE_TASKS = {}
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

def personalize_text(template: str, contact: dict) -> str:
    """Safely replace {placeholder} with contact dictionary values."""
    if not template:
        return ""
    class SafeDict(dict):
        def __missing__(self, key):
            return ""
    return template.format_map(SafeDict(contact))

def make_email_message(sender_dict: dict, recipient: str, subject_tpl: str, body_tpl: str, signature: str, contact: dict) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = f"{sender_dict.get('display_name', '')} <{sender_dict['email']}>" if sender_dict.get('display_name') else sender_dict["email"]
    msg["To"] = recipient
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid()

    # Personalize Subject
    subject = personalize_text(subject_tpl, contact)
    msg["Subject"] = subject

    # Personalize Body
    body = personalize_text(body_tpl, contact)
    if signature:
        full_text = f"{body.rstrip()}\n\n{signature}\n"
    else:
        full_text = body

    # Plaintext fallback + HTML content if body contains HTML tags
    if re.search(r"<(p|div|br|b|strong|i|em|u|s|strike|ul|ol|li|a|span|font)\b", full_text, re.I):
        # Generate plain text by converting block/br tags to newlines before stripping HTML
        plain_text = re.sub(r"<br\s*/?>|</p>|</div>|</li>", "\n", full_text, flags=re.I)
        plain_text = _HTML_TAG_RE.sub('', plain_text).strip()
        msg.set_content(plain_text)
        sig_html = f"<br><br>{signature.replace(chr(10), '<br>')}" if signature else ""
        html_body = f"{body.rstrip()}{sig_html}"
        msg.add_alternative(html_body, subtype="html")
    else:
        msg.set_content(full_text)

    return msg

def _imap_folder_name(list_line) -> str:
    line = list_line.decode("utf-8", errors="replace") if isinstance(list_line, bytes) else str(list_line)
    quoted = re.findall(r'"((?:[^"\\]|\\.)*)"', line)
    if quoted:
        return quoted[-1].replace('\\"', '"').replace('\\\\', '\\')
    parts = line.rsplit(" ", 1)
    return parts[-1].strip().strip('"') if parts else ""

def save_to_sent_folder(sender: dict, password: str, message: EmailMessage) -> bool:
    """Save sent copy to IMAP Sent folder."""
    if not sender.get("imap_server") or not password:
        return False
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

            for row in folder_rows:
                raw = row.decode("utf-8", errors="replace") if isinstance(row, bytes) else str(row)
                name = _imap_folder_name(row)
                if not name:
                    continue
                if "\\sent" in raw.lower() or "sent" in name.lower():
                    if name not in sent_candidates:
                        sent_candidates.append(name)

            for folder in sent_candidates:
                sel_status, _ = mailbox.select(folder)
                if sel_status != "OK":
                    continue
                app_status, _ = mailbox.append(
                    folder,
                    "\\Seen",
                    imaplib.Time2Internaldate(time.time()),
                    message.as_bytes(),
                )
                if app_status == "OK":
                    return True
    except Exception as e:
        print(f"[IMAP] Notice: Could not save copy to sent folder: {e}")
    return False

def test_smtp_connection(sender: dict, password: str) -> tuple[bool, str]:
    """Test connection and authentication to the SMTP server."""
    port = int(sender.get("smtp_port", 465))
    server = sender.get("smtp_server", "smtp.hostinger.com")
    context = ssl.create_default_context()

    try:
        if port == 465:
            with smtplib.SMTP_SSL(server, port, context=context, timeout=15) as smtp:
                smtp.login(sender["email"], password)
                return True, "SMTP connection and authentication successful!"
        else:
            with smtplib.SMTP(server, port, timeout=15) as smtp:
                smtp.ehlo()
                smtp.starttls(context=context)
                smtp.ehlo()
                smtp.login(sender["email"], password)
                return True, "SMTP connection and authentication successful (STARTTLS)!"
    except smtplib.SMTPAuthenticationError as e:
        return False, f"Authentication failed: Invalid email or password ({e.smtp_code}: {e.smtp_error.decode() if isinstance(e.smtp_error, bytes) else e.smtp_error})"
    except Exception as e:
        return False, f"Connection failed: {type(e).__name__}: {str(e)}"

def send_one(sender: dict, recipient: str, password: str, contact: dict, subject_tpl: str, body_tpl: str, signature: str) -> tuple[str, str, EmailMessage | None]:
    """
    Send an email to a single recipient.
    Returns: (STATUS, DETAILS, MESSAGE)
    STATUS in ["SENT", "FAILED", "UNKNOWN"]
    """
    message = make_email_message(sender, recipient, subject_tpl, body_tpl, signature, contact)
    port = int(sender.get("smtp_port", 465))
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
    except Exception as e:
        if smtp:
            try:
                smtp.close()
            except Exception:
                pass
        return "FAILED", f"SMTP Connection/Auth Error: {type(e).__name__}: {str(e)}", message

    try:
        refused = smtp.send_message(message)
        try:
            smtp.quit()
        except Exception:
            pass

        if recipient in refused:
            return "FAILED", "SMTP server refused recipient address.", message

        return "SENT", "SMTP accepted the message successfully.", message

    except Exception as e:
        try:
            if smtp:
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
    sender_passwords: dict = None,
    sender_batch_limits: dict = None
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

    try:
        for idx, contact in enumerate(recipients):
            recipient_email = contact.get("email", "").strip().lower()
            if not recipient_email:
                continue

            ACTIVE_TASKS[session_id]["current_recipient"] = recipient_email
            ACTIVE_TASKS[session_id]["processed"] = idx + 1

            # Skip any previously bounced email so it is never sent again
            if is_email_bounced(recipient_email):
                bounce_msg = "Skipped: previously bounced email (suppressed)."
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
            counts = load_daily_counts()
            sender = None
            for _ in range(len(selected_senders)):
                cand = selected_senders[sender_idx % len(selected_senders)]
                sender_idx += 1
                cand_id = cand["id"]
                cand_email = cand["email"].lower()
                batch_cap = sender_batch_limits.get(cand_id)
                under_batch = batch_cap is None or session_sent_by_sender.get(cand_id, 0) < int(batch_cap)
                under_daily = dry_run or counts.get(cand_email, 0) < cand.get("max_emails", 200)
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
                            subject_tpl=subject_tpl,
                            body_tpl=body_tpl,
                            signature=effective_sig
                        )

                        if res_status == "SENT":
                            status = "sent"
                            details = "SMTP accepted the message."
                            increment_daily_count(sender_email)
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
                                time.sleep(RETRY_DELAY_SECONDS)

                    if not success and status != "failed":
                        status = "failed"
                        failed_count += 1
                        ACTIVE_TASKS[session_id]["failed"] = failed_count

                    if status == "failed" and _is_bounce_error(details):
                        add_bounced_email(recipient_email, details)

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
                "status": status,
                "details": details,
                "timestamp": time.strftime("%H:%M:%S")
            }
            results.append(log_entry)
            ACTIVE_TASKS[session_id]["logs"].append(log_entry)

            # Throttle gap between emails
            if idx < total - 1 and not dry_run:
                ACTIVE_TASKS[session_id]["is_waiting"] = True
                remaining_pause = float(pause_seconds)
                ACTIVE_TASKS[session_id]["wait_seconds_remaining"] = remaining_pause
                while remaining_pause > 0:
                    step = min(1.0, remaining_pause)
                    time.sleep(step)
                    remaining_pause -= step
                    ACTIVE_TASKS[session_id]["wait_seconds_remaining"] = round(remaining_pause, 1)
                ACTIVE_TASKS[session_id]["is_waiting"] = False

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

def start_sending_background(
    session_id: str,
    sender_ids: list[str],
    recipients: list[dict],
    subject_tpl: str,
    body_tpl: str,
    signature: str,
    dry_run: bool = False,
    pause_seconds: float = 3.0,
    sender_passwords: dict = None,
    sender_batch_limits: dict = None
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
            sender_batch_limits
        ),
        daemon=True
    )
    thread.start()
    return thread
