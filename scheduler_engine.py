import datetime
import threading
import time
from zoneinfo import ZoneInfo, available_timezones
from pathlib import Path

from data_manager import (
    get_scheduled_jobs, update_scheduled_job, create_session,
    mark_group_sent, now_text
)
from email_engine import start_sending_background

_scheduler_thread = None
_stop_event = threading.Event()

# Curated list of popular business timezones
POPULAR_TIMEZONES = [
    {"tz": "UTC", "label": "UTC (Coordinated Universal Time)"},
    {"tz": "America/New_York", "label": "America/New_York (US Eastern Time)"},
    {"tz": "America/Chicago", "label": "America/Chicago (US Central Time)"},
    {"tz": "America/Denver", "label": "America/Denver (US Mountain Time)"},
    {"tz": "America/Los_Angeles", "label": "America/Los_Angeles (US Pacific Time)"},
    {"tz": "Europe/London", "label": "Europe/London (UK / GMT / BST)"},
    {"tz": "Europe/Paris", "label": "Europe/Paris (Central European Time)"},
    {"tz": "Europe/Berlin", "label": "Europe/Berlin (Germany / CET)"},
    {"tz": "Asia/Kolkata", "label": "Asia/Kolkata (India Standard Time / IST)"},
    {"tz": "Asia/Dubai", "label": "Asia/Dubai (Gulf Standard Time / GST)"},
    {"tz": "Asia/Singapore", "label": "Asia/Singapore (Singapore / SGT)"},
    {"tz": "Asia/Hong_Kong", "label": "Asia/Hong_Kong (Hong Kong / HKT)"},
    {"tz": "Asia/Tokyo", "label": "Asia/Tokyo (Japan / JST)"},
    {"tz": "Australia/Sydney", "label": "Australia/Sydney (AEST / AEDT)"},
]

_CACHED_TIMEZONES: list[dict] | None = None

def get_all_timezones_list() -> list[dict]:
    """Returns curated major timezones followed by all available IANA timezones (cached)."""
    global _CACHED_TIMEZONES
    if _CACHED_TIMEZONES is not None:
        return _CACHED_TIMEZONES

    seen = {item["tz"] for item in POPULAR_TIMEZONES}
    all_zones = list(POPULAR_TIMEZONES)

    # Sort remaining IANA zones
    other_zones = sorted([tz for tz in available_timezones() if "/" in tz and tz not in seen])
    for tz in other_zones:
        all_zones.append({"tz": tz, "label": tz})

    _CACHED_TIMEZONES = all_zones
    return _CACHED_TIMEZONES

def parse_target_timestamp(scheduled_time_str: str, tz_name: str = "UTC") -> float:
    """
    Parses a datetime string (e.g. '2026-11-26T14:30' or '2026-11-26 14:30')
    in the given timezone and returns the UTC epoch timestamp.
    """
    clean_str = scheduled_time_str.strip().replace("T", " ")
    if len(clean_str) == 16: # "YYYY-MM-DD HH:MM"
        clean_str += ":00"

    try:
        zone = ZoneInfo(tz_name)
    except Exception:
        zone = ZoneInfo("UTC")

    dt = datetime.datetime.strptime(clean_str, "%Y-%m-%d %H:%M:%S")
    dt_with_tz = dt.replace(tzinfo=zone)
    return dt_with_tz.timestamp()

def _scheduler_loop():
    """Background worker that continuously monitors and fires scheduled sending tasks."""
    while not _stop_event.is_set():
        try:
            now_ts = time.time()
            jobs = get_scheduled_jobs()
            for job in jobs:
                if job.get("status") == "scheduled":
                    target_ts = float(job.get("target_timestamp", 0.0))
                    if target_ts > 0 and now_ts >= target_ts:
                        # Time to execute!
                        job_id = job["id"]
                        print(f"[SCHEDULER] Triggering scheduled job {job_id} ({job.get('session_name')}) at {now_text()}")
                        update_scheduled_job(job_id, {"status": "in_progress"})

                        session_id = f"SES-{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}"
                        recipients = job.get("recipients", [])

                        # Create Dashboard Session
                        create_session({
                            "id": session_id,
                            "name": job.get("session_name") or f"Scheduled Send ({job.get('group_name', 'Group')})",
                            "type": job.get("type", "direct"),
                            "sender_email": job.get("sender_ids", ["default"])[0] if job.get("sender_ids") else "default",
                            "subject": job.get("subject", ""),
                            "group_id": job.get("group_id"),
                            "group_name": job.get("group_name"),
                            "pause_seconds": job.get("pause_seconds", 2.0),
                            "is_follow_up": job.get("is_follow_up", False),
                            "follow_up_to": job.get("follow_up_to"),
                            "total_recipients": len(recipients),
                            "valid_count": len(recipients),
                            "invalid_count": 0,
                            "status": "in_progress",
                            "sent_count": 0,
                            "failed_count": 0,
                            "details": []
                        })

                        # Launch background sender
                        start_sending_background(
                            session_id=session_id,
                            sender_ids=job.get("sender_ids", []),
                            recipients=recipients,
                            subject_tpl=job.get("subject", ""),
                            body_tpl=job.get("body", ""),
                            signature=job.get("signature", ""),
                            dry_run=job.get("dry_run", False),
                            pause_seconds=job.get("pause_seconds", 2.0),
                            sender_passwords=job.get("sender_passwords", {}),
                            sender_batch_limits=job.get("sender_batch_limits", {})
                        )

                        update_scheduled_job(job_id, {
                            "status": "completed",
                            "session_id": session_id,
                            "executed_at": now_text()
                        })

                        if job.get("group_id"):
                            mark_group_sent(job["group_id"], session_id)

        except Exception as e:
            print(f"[SCHEDULER] Error in scheduler loop: {e}")

        # Sleep before next check
        _stop_event.wait(10.0)

def start_scheduler():
    global _scheduler_thread
    if _scheduler_thread is None or not _scheduler_thread.is_alive():
        _stop_event.clear()
        _scheduler_thread = threading.Thread(target=_scheduler_loop, daemon=True)
        _scheduler_thread.start()
        print("[SCHEDULER] Background scheduler engine started.")

def stop_scheduler():
    _stop_event.set()
