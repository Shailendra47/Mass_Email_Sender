import csv
import getpass
import imaplib
import json
import os
import re
import smtplib
import ssl
import time
from datetime import datetime, date
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path

# --------------------------------------------------
# SETTINGS
# --------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent

CONTACTS_FILE = BASE_DIR / "contacts.csv"
SENDERS_FILE = BASE_DIR / "senders.csv"
SENT_LOG_FILE = BASE_DIR / "sent_log.csv"
COUNTS_FILE = BASE_DIR / "daily_counts.json"

# SAFETY: True previews emails only. Change to False to send real emails.
DRY_RUN = False
DRY_RUN_PREVIEW_COUNT = 3

PAUSE_SECONDS = 15
MAX_RUNTIME_SECONDS = 4 * 60 * 60
MAX_CONNECTION_ATTEMPTS = 3
RETRY_DELAY_SECONDS = 30
NETWORK_TIMEOUT_SECONDS = 30

SIGNATURE = """Best Regards,

Harshit
Technical Consultant
Profilent"""

LOG_FIELDS = [
    "date",
    "recipient",
    "sender",
    "status",
    "logged_at",
    "details",
]


# --------------------------------------------------
# FILE AND LOG HELPERS
# --------------------------------------------------

def now_text():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def today_text():
    return date.today().isoformat()


def append_log(recipient, sender, status, details=""):
    """Append a progress record and flush it to disk."""
    new_file = not SENT_LOG_FILE.exists()

    with open(SENT_LOG_FILE, "a", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=LOG_FIELDS)

        if new_file or SENT_LOG_FILE.stat().st_size == 0:
            writer.writeheader()

        writer.writerow({
            "date": today_text(),
            "recipient": recipient.strip().lower(),
            "sender": sender,
            "status": status,
            "logged_at": now_text(),
            "details": str(details).replace("\n", " ")[:500],
        })

        file.flush()
        os.fsync(file.fileno())


def load_latest_recipient_status():
    """
    The latest record for a recipient controls restart behavior.
    Sent and unknown recipients are not automatically resent.
    """
    latest = {}

    if SENT_LOG_FILE.exists():
        with open(SENT_LOG_FILE, newline="", encoding="utf-8-sig") as file:
            for row in csv.DictReader(file):
                recipient = (row.get("recipient") or "").strip().lower()
                status = (row.get("status") or "").strip().lower()

                if recipient:
                    latest[recipient] = {
                        "status": status,
                        "sender": row.get("sender", ""),
                    }

    # If the computer stopped during a send, do not automatically resend.
    for recipient, entry in list(latest.items()):
        if entry["status"] == "attempting":
            append_log(
                recipient,
                entry["sender"],
                "unknown",
                "Script stopped during a send; check mailbox before retrying.",
            )
            latest[recipient]["status"] = "unknown"

    return latest


def load_daily_counts():
    counts = {}

    if COUNTS_FILE.exists():
        try:
            with open(COUNTS_FILE, encoding="utf-8") as file:
                saved = json.load(file)

            if saved.get("date") == today_text():
                counts = {
                    email.lower(): int(number)
                    for email, number in saved.get("counts", {}).items()
                }

        except (OSError, ValueError, TypeError):
            print("WARNING: Could not read daily_counts.json.")
            print("Trying to recover today's counts from sent_log.csv.")

    # Recover confirmed sends from today's log.
    logged_counts = {}

    if SENT_LOG_FILE.exists():
        with open(SENT_LOG_FILE, newline="", encoding="utf-8-sig") as file:
            for row in csv.DictReader(file):
                if (
                    row.get("date") == today_text()
                    and (row.get("status") or "").lower() == "sent"
                ):
                    sender = (row.get("sender") or "").strip().lower()
                    if sender:
                        logged_counts[sender] = logged_counts.get(sender, 0) + 1

    for sender, number in logged_counts.items():
        counts[sender] = max(counts.get(sender, 0), number)

    return counts


def save_daily_counts(counts):
    temp_file = COUNTS_FILE.with_suffix(".tmp")
    data = {"date": today_text(), "counts": counts}

    with open(temp_file, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=2)
        file.flush()
        os.fsync(file.fileno())

    os.replace(temp_file, COUNTS_FILE)


# --------------------------------------------------
# CSV HELPERS
# --------------------------------------------------

def read_csv_rows(file_path):
    """
    Read a CSV using common Excel/Windows encodings.
    utf-8-sig handles UTF-8 files with or without a BOM.
    cp1252 handles common Windows punctuation such as smart quotes
    and long dashes. latin1 is a final fallback.
    """
    encodings = ("utf-8-sig", "utf-8", "cp1252", "latin1")
    last_error = None

    for encoding in encodings:
        try:
            with open(file_path, "r", newline="", encoding=encoding) as file:
                reader = csv.DictReader(file)
                fieldnames = reader.fieldnames
                rows = list(reader)

            print(f"Loaded {file_path.name} using {encoding} encoding.")
            return fieldnames, rows

        except UnicodeDecodeError as error:
            last_error = error

    raise ValueError(
        f"Could not decode {file_path.name} using supported encodings."
    ) from last_error


def load_contacts():
    """
    Load complete contact records.
    Every CSV column becomes available as a merge field.
    Column names are normalized to lowercase.
    """
    contacts = []
    seen = set()

    fieldnames, rows = read_csv_rows(CONTACTS_FILE)

    if not fieldnames or "email" not in {
        name.strip().lower() for name in fieldnames if name
    }:
        raise ValueError("contacts.csv must contain an 'email' column.")

    for row in rows:
        contact = {
            key.strip().lower(): (value or "").strip()
            for key, value in row.items()
            if key
        }

        email = contact.get("email", "").strip()

        if not email or "@" not in email:
            continue

        key = email.lower()

        if key not in seen:
            seen.add(key)
            contact["email"] = email
            contacts.append(contact)

    return contacts


def load_senders():
    senders = []
    _, rows = read_csv_rows(SENDERS_FILE)

    for row in rows:
        sender = {
            key.strip().lower(): (value or "").strip()
            for key, value in row.items()
            if key
        }

        sender["email"] = sender.get("email", "").lower()
        sender["smtp_server"] = sender.get(
            "smtp_server", "smtp.hostinger.com"
        )
        sender["smtp_port"] = int(sender.get("smtp_port") or 465)
        sender["imap_server"] = sender.get(
            "imap_server", "imap.hostinger.com"
        )
        sender["imap_port"] = int(sender.get("imap_port") or 993)
        sender["sent_folder"] = sender.get("sent_folder") or "INBOX.Sent"

        try:
            sender["max_emails"] = int(sender.get("max_emails") or 0)
        except ValueError:
            raise ValueError(
                f"Invalid max_emails for {sender['email']} in senders.csv"
            )

        if not sender["email"]:
            continue

        if sender["max_emails"] <= 0:
            raise ValueError(
                f"Set a positive max_emails limit for {sender['email']} "
                "in senders.csv."
            )

        senders.append(sender)

    if not senders:
        raise ValueError("No sender accounts found in senders.csv.")

    return senders


# --------------------------------------------------
# MERGE FIELD HELPERS
# --------------------------------------------------

def personalize_text(template, contact):
    """
    Replace placeholders using contact CSV columns.
    Example: Hello {first_name}
    Missing fields are replaced with an empty string.
    """
    class SafeDict(dict):
        def __missing__(self, key):
            return ""

    return template.format_map(SafeDict(contact))


# --------------------------------------------------
# EMAIL AND CONNECTION HELPERS
# --------------------------------------------------

def make_message(sender, recipient, contact):
    message = EmailMessage()

    message["From"] = sender["email"]
    message["To"] = recipient

    subject_template = sender.get("subject") or "A message for you"
    message["Subject"] = personalize_text(subject_template, contact)

    message["Date"] = formatdate(localtime=True)
    message["Message-ID"] = make_msgid()

    body_template = sender.get("body") or "Hello,"
    body = personalize_text(body_template, contact)

    message.set_content(f"{body.rstrip()}\n\n{SIGNATURE}\n")
    return message


def _imap_folder_name(list_line):
    """Extract a folder name from one IMAP LIST response line."""
    if isinstance(list_line, bytes):
        line = list_line.decode("utf-8", errors="replace")
    else:
        line = str(list_line)

    quoted = re.findall(r'"((?:[^"\\]|\\.)*)"', line)
    if quoted:
        return quoted[-1].replace('\\"', '"').replace('\\\\', '\\')

    parts = line.rsplit(" ", 1)
    return parts[-1].strip().strip('"') if parts else ""


def save_to_sent_folder(sender, password, message):
    """Find the provider's Sent mailbox and append a copy; never resend on failure."""
    try:
        context = ssl.create_default_context()

        with imaplib.IMAP4_SSL(
            sender["imap_server"],
            sender["imap_port"],
            ssl_context=context,
            timeout=NETWORK_TIMEOUT_SECONDS,
        ) as mailbox:
            mailbox.login(sender["email"], password)

            status, folder_rows = mailbox.list()
            if status != "OK" or not folder_rows:
                print(
                    f"WARNING: Email was sent, but IMAP LIST failed for "
                    f"{sender['email']}: {status} {folder_rows}"
                )
                return False

            sent_flag_folders = []
            sent_name_folders = []

            print(f"\n[IMAP] Available folders for {sender['email']}:")
            for row in folder_rows:
                if not row:
                    continue

                raw = (
                    row.decode("utf-8", errors="replace")
                    if isinstance(row, bytes) else str(row)
                )
                folder_name = _imap_folder_name(row)

                if not folder_name:
                    continue

                print(f"  {raw}")

                if "\\sent" in raw.lower():
                    sent_flag_folders.append(folder_name)
                if "sent" in folder_name.lower():
                    sent_name_folders.append(folder_name)

            configured = (sender.get("sent_folder") or "").strip()
            candidates = []

            for folder in [configured] + sent_flag_folders + sent_name_folders:
                if folder and folder not in candidates:
                    candidates.append(folder)

            for folder in candidates:
                select_status, select_data = mailbox.select(folder)
                if select_status != "OK":
                    print(
                        f"[IMAP] Cannot select '{folder}': "
                        f"{select_status} {select_data}"
                    )
                    continue

                append_status, append_data = mailbox.append(
                    folder,
                    "\\Seen",
                    imaplib.Time2Internaldate(time.time()),
                    message.as_bytes(),
                )

                if append_status == "OK":
                    print(f"[IMAP] Saved a copy in Sent folder: {folder}")
                    return True

                print(
                    f"[IMAP] APPEND failed for '{folder}': "
                    f"{append_status} {append_data}"
                )

            print(
                f"WARNING: Email was sent, but no Sent folder could be used "
                f"for {sender['email']}. Check the folder list above."
            )
            return False

    except Exception as error:
        print(
            "WARNING: Email was sent, but saving its Sent copy failed: "
            f"{type(error).__name__}: {error}"
        )
        return False


def send_one(sender, recipient, password, contact):
    """
    Returns:
      SENT    - SMTP confirmed acceptance
      FAILED  - connection/login failed before submitting the message
      UNKNOWN - an error occurred during submission; acceptance is uncertain
    """
    message = make_message(sender, recipient, contact)
    context = ssl.create_default_context()
    smtp = None

    try:
        smtp = smtplib.SMTP_SSL(
            sender["smtp_server"],
            sender["smtp_port"],
            context=context,
            timeout=NETWORK_TIMEOUT_SECONDS,
        )
        smtp.login(sender["email"], password)

    except Exception as error:
        if smtp is not None:
            try:
                smtp.close()
            except Exception:
                pass

        return (
            "FAILED",
            f"Connection/login failed: {type(error).__name__}: {error}",
            message,
        )

    try:
        refused = smtp.send_message(message)

        try:
            smtp.quit()
        except Exception:
            pass

        if recipient in refused:
            return "FAILED", "SMTP refused this recipient.", message

        return "SENT", "SMTP accepted the message.", message

    except Exception as error:
        try:
            smtp.close()
        except Exception:
            pass

        return (
            "UNKNOWN",
            f"Send result uncertain: {type(error).__name__}: {error}",
            message,
        )


# --------------------------------------------------
# DRY RUN PREVIEW
# --------------------------------------------------

def preview_messages(contacts, senders):
    """Display personalized messages without connecting to SMTP."""
    sender = senders[0]
    preview_contacts = contacts[:DRY_RUN_PREVIEW_COUNT]

    print("\nDRY RUN: No emails will be sent.")
    print(f"Showing up to {len(preview_contacts)} personalized preview(s).")

    for index, contact in enumerate(preview_contacts, start=1):
        message = make_message(sender, contact["email"], contact)

        print("\n" + "=" * 60)
        print(f"PREVIEW {index}")
        print(f"From: {message['From']}")
        print(f"To: {message['To']}")
        print(f"Subject: {message['Subject']}")
        print("-" * 60)
        print(message.get_content().rstrip())
        print("=" * 60)

    print("\nWhen the previews look correct, set DRY_RUN = False.")
    print("Then run the script again to send the emails.")


# --------------------------------------------------
# MAIN
# --------------------------------------------------

def main():
    print("=" * 60)
    print("Hostinger Email Sender")
    print("=" * 60)

    if not CONTACTS_FILE.exists():
        print(f"Missing file: {CONTACTS_FILE}")
        return

    if not SENDERS_FILE.exists():
        print(f"Missing file: {SENDERS_FILE}")
        return

    try:
        contacts = load_contacts()
        senders = load_senders()

    except Exception as error:
        print(f"Could not load CSV files: {error}")
        return

    if not contacts:
        print("No valid recipients found in contacts.csv.")
        return

    print(f"Recipients in contacts.csv: {len(contacts)}")

    if DRY_RUN:
        preview_messages(contacts, senders)
        return

    latest_status = load_latest_recipient_status()
    counts = load_daily_counts()

    already_sent = {
        recipient for recipient, entry in latest_status.items()
        if entry["status"] == "sent"
    }

    uncertain = {
        recipient for recipient, entry in latest_status.items()
        if entry["status"] == "unknown"
    }

    remaining = [
        contact for contact in contacts
        if contact["email"].lower() not in already_sent
        and contact["email"].lower() not in uncertain
    ]

    print(f"Already sent; will skip: {len(already_sent)}")
    print(f"Uncertain; will skip pending manual check: {len(uncertain)}")
    print(f"Remaining recipients: {len(remaining)}")

    if not remaining:
        print("Nothing new to send.")
        return

    print("\nEnter each sender account's password when prompted.")
    print("Passwords are not saved in the script or CSV files.\n")

    passwords = {}
    for sender in senders:
        passwords[sender["email"]] = getpass.getpass(
            f"Password for {sender['email']}: "
        )

    start_time = time.monotonic()
    sent_this_run = 0
    failed_this_run = 0
    unknown_this_run = 0
    sender_index = 0

    for contact in remaining:
        recipient = contact["email"]

        if time.monotonic() - start_time >= MAX_RUNTIME_SECONDS:
            print("\nFour-hour runtime limit reached. Restart the script later.")
            break

        sender = None

        # Round-robin sender selection, respecting each configured daily cap.
        for _ in range(len(senders)):
            candidate = senders[sender_index % len(senders)]
            sender_index += 1

            if counts.get(candidate["email"], 0) < candidate["max_emails"]:
                sender = candidate
                break

        if sender is None:
            print("\nAll sender accounts reached their configured daily limits.")
            break

        sender_email = sender["email"]
        password = passwords[sender_email]
        success = False

        for attempt in range(1, MAX_CONNECTION_ATTEMPTS + 1):
            if time.monotonic() - start_time >= MAX_RUNTIME_SECONDS:
                break

            append_log(
                recipient,
                sender_email,
                "attempting",
                f"Attempt {attempt} started.",
            )

            result, details, message = send_one(
                sender,
                recipient,
                password,
                contact,
            )

            if result == "SENT":
                append_log(
                    recipient,
                    sender_email,
                    "sent",
                    "SMTP accepted the message.",
                )

                counts[sender_email] = counts.get(sender_email, 0) + 1
                save_daily_counts(counts)

                sent_this_run += 1
                success = True

                print(
                    f"[SENT] {recipient} | via {sender_email} "
                    f"| daily count {counts[sender_email]}/"
                    f"{sender['max_emails']}"
                )

                # Failure to save a Sent-folder copy must not trigger a resend.
                save_to_sent_folder(sender, password, message)
                break

            if result == "UNKNOWN":
                append_log(recipient, sender_email, "unknown", details)
                unknown_this_run += 1
                print(f"[UNKNOWN] {recipient}: {details}")
                print("Not retrying automatically to avoid a possible duplicate.")
                break

            append_log(recipient, sender_email, "failed", details)
            print(
                f"[CONNECTION/DELIVERY FAILURE] {recipient}, attempt "
                f"{attempt}/{MAX_CONNECTION_ATTEMPTS}: {details}"
            )

            if attempt < MAX_CONNECTION_ATTEMPTS:
                print(f"Waiting {RETRY_DELAY_SECONDS} seconds before retry...")
                time.sleep(RETRY_DELAY_SECONDS)

        if not success:
            failed_this_run += 1

        if time.monotonic() - start_time >= MAX_RUNTIME_SECONDS:
            print("\nFour-hour runtime limit reached.")
            break

        time.sleep(PAUSE_SECONDS)

    print("\n" + "=" * 60)
    print("Run finished.")
    print(f"Confirmed sends this run: {sent_this_run}")
    print(f"Failed/unsent recipients this run: {failed_this_run}")
    print(f"Uncertain sends this run: {unknown_this_run}")
    print(f"Progress log: {SENT_LOG_FILE}")
    print(f"Daily counts: {COUNTS_FILE}")
    print("=" * 60)
    print("Keep sent_log.csv and daily_counts.json for future restarts.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped by keyboard. Progress has been logged where possible.")
    except Exception as error:
        print(f"\nUnexpected error: {type(error).__name__}: {error}")
        print("Keep sent_log.csv and check it before restarting.")
