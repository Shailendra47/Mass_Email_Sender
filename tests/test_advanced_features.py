import io
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
for _p in (str(_ROOT), str(_ROOT / "backend"), str(_ROOT / "databases"), str(_ROOT / "middleware")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from fastapi.testclient import TestClient
from app import app
from databases.data_manager import get_senders, get_groups, get_sessions

client = TestClient(app)

def test_all_new_features():
    print("\n=======================================================")
    print("STARTING COMPREHENSIVE ADVANCED FEATURES TEST SUITE")
    print("=======================================================")

    # 1. Login
    login_resp = client.post("/api/login", json={"username": "Admin", "password": "PPL123"})
    assert login_resp.status_code == 200
    token = login_resp.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    print("[1] Admin Authentication Verified ✅")

    # 2. Manual Daily Limit per Email
    senders = client.get("/api/senders", headers=headers).json()
    assert len(senders) >= 1
    sender_id = senders[0]["id"]
    
    limit_resp = client.put(f"/api/senders/{sender_id}/limit", headers=headers, json={"max_emails": 75})
    assert limit_resp.status_code == 200
    updated_sender = limit_resp.json()["sender"]
    assert updated_sender["max_emails"] == 75
    print(f"[2] Manual Daily Limit Set to {updated_sender['max_emails']} emails/day for {updated_sender['email']} ✅")

    # 3. Timezones API
    tz_resp = client.get("/api/timezones", headers=headers)
    assert tz_resp.status_code == 200
    timezones = tz_resp.json()
    assert len(timezones) > 10
    has_ny = any(t["tz"] == "America/New_York" for t in timezones)
    has_kolkata = any(t["tz"] == "Asia/Kolkata" for t in timezones)
    assert has_ny and has_kolkata
    print(f"[3] Timezones List Loaded: {len(timezones)} timezones available (EST, IST, UTC, etc.) ✅")

    # 4. CSV Upload with Field Mapping & Group Creation
    # Sample CSV with custom column headers
    csv_content = """Email Address,Client First Name,Client Last Name,Business / Org,Role,Web URL
alex.cleaning@example.com,Alex,Taylor,CleanCo Ltd,Founder,cleanco.co.uk
sarah.cleaning@example.com,Sarah,Jenkins,Sparkle Services,Operations Head,sparkle.com
mike.cleaning@example.com,Mike,Brown,Apex Cleaning,General Manager,apexclean.org
"""
    # Clean up any leftover test group from a previous run so unique-name & duplicate-filter checks pass
    existing_groups = client.get("/api/groups", headers=headers).json()
    for eg in existing_groups:
        if (eg.get("name") or "").strip().lower() == "group 1 - commercial cleaners":
            client.delete(f"/api/groups/{eg['id']}", headers=headers)

    files = {"file": ("leads_test.csv", io.BytesIO(csv_content.encode("utf-8")), "text/csv")}
    preview_resp = client.post("/api/contacts/csv-preview", headers=headers, files=files)
    assert preview_resp.status_code == 200
    preview_data = preview_resp.json()
    assert preview_data["total_rows"] == 3
    assert "Email Address" in preview_data["columns"]
    print(f"[4a] CSV Preview Loaded: {preview_data['total_rows']} rows with columns: {preview_data['columns']} ✅")

    # Map the custom headers to tool fields
    field_mapping = {
        "Email Address": "email",
        "Client First Name": "first_name",
        "Client Last Name": "last_name",
        "Business / Org": "company_name",
        "Role": "job_title",
        "Web URL": "website"
    }

    import_resp = client.post("/api/contacts/import-mapped", headers=headers, json={
        "group_name": "Group 1 - Commercial Cleaners",
        "field_mapping": field_mapping,
        "rows": preview_data["all_rows"]
    })
    assert import_resp.status_code == 200
    group_data = import_resp.json()["group"]
    group_id = group_data["id"]
    assert group_data["name"] == "Group 1 - Commercial Cleaners"
    assert group_data["contact_count"] == 3
    print(f"[4b] Field Mapping applied & Saved into Contact Group '{group_data['name']}' (ID: {group_id}) ✅")

    # Verify Group in groups list
    groups_resp = client.get("/api/groups", headers=headers)
    assert groups_resp.status_code == 200
    groups_list = groups_resp.json()
    assert any(g["id"] == group_id for g in groups_list)

    # 5. Send Email to Specific Group with Gap Between Emails
    # User specifies 120 seconds gap (2 mins) or small gap for test
    group_send_req = {
        "type": "direct",
        "sender_ids": [sender_id],
        "group_id": group_id,
        "group_name": group_data["name"],
        "recipients": group_data["contacts"],
        "subject": "Hi {first_name}, proposal for {company_name}",
        "body": "Hello {first_name},\n\nWe would love to collaborate with {company_name}.",
        "signature": "Best,\nProfilent",
        "pause_seconds": 0.5, # 0.5s for fast test
        "dry_run": True,
        "session_name": f"Initial Blast to {group_data['name']}"
    }
    send_resp = client.post("/api/send", headers=headers, json=group_send_req)
    assert send_resp.status_code == 200
    session_id = send_resp.json()["session_id"]
    print(f"[5] Email Dispatched to Specific Group ({group_data['name']}) with Custom Gap. Session ID: {session_id} ✅")

    time.sleep(0.5)
    for _ in range(25):
        st = client.get(f"/api/send/status/{session_id}", headers=headers).json()
        if st.get("status") in ("completed", "partial", "failed"):
            break
        time.sleep(0.2)

    # 6. Verify Dashboard Tracking: Last Sent Date to Group
    group_check = client.get(f"/api/groups/{group_id}", headers=headers).json()
    assert group_check["last_sent_at"] is not None
    assert group_check["last_session_id"] == session_id
    print(f"[6] Dashboard & Group Tracking: Group last_sent_at updated to {group_check['last_sent_at']} ✅")

    # 7. Scheduled Sending with Specific Time & Timezone
    future_time_str = "2026-12-01 10:30"
    schedule_req = {
        "type": "direct",
        "sender_ids": [sender_id],
        "group_id": group_id,
        "group_name": group_data["name"],
        "recipients": group_data["contacts"],
        "subject": "Scheduled Blast to {company_name}",
        "body": "Hello {first_name}, scheduled test message.",
        "signature": "Best,\nHarshit",
        "pause_seconds": 120.0, # 2 minutes gap between emails!
        "dry_run": True,
        "session_name": "Scheduled Holiday Blast",
        "scheduled_time": future_time_str,
        "timezone": "America/New_York"
    }
    sched_resp = client.post("/api/schedule", headers=headers, json=schedule_req)
    assert sched_resp.status_code == 200
    sched_job = sched_resp.json()["job"]
    assert sched_job["status"] == "scheduled"
    assert sched_job["timezone"] == "America/New_York"
    assert sched_job["pause_seconds"] == 120.0
    print(f"[7] Scheduled Send Job Created: {sched_job['id']} for {sched_job['scheduled_time_str']} ({sched_job['timezone']}) with 2 min gap ✅")

    # Check Scheduled Jobs list
    jobs_resp = client.get("/api/scheduled-jobs", headers=headers)
    assert jobs_resp.status_code == 200
    assert any(j["id"] == sched_job["id"] for j in jobs_resp.json())

    # 8. Follow-up Emails to Group
    followup_req = {
        "parent_session_id": session_id,
        "subject": "Following up on my previous note",
        "body": "Hi {first_name},\n\nJust following up regarding {company_name}.",
        "signature": "Regards,\nHarshit",
        "pause_seconds": 0.5,
        "dry_run": True,
        "send_to": "sent_only"
    }
    follow_resp = client.post("/api/follow-up", headers=headers, json=followup_req)
    assert follow_resp.status_code == 200
    f_data = follow_resp.json()
    assert f_data["success"] is True
    assert f_data["recipients_count"] > 0
    follow_session_id = f_data["session_id"]
    print(f"[8] Follow-up Dispatched for Parent Session {session_id}. Follow-up Session ID: {follow_session_id} ✅")

    time.sleep(0.5)
    for _ in range(25):
        st = client.get(f"/api/send/status/{follow_session_id}", headers=headers).json()
        if st.get("status") in ("completed", "partial", "failed"):
            break
        time.sleep(0.2)

    # 9. Verify Dashboard Sessions List contains Follow-up
    dash_sessions = client.get("/api/dashboard/sessions", headers=headers).json()
    follow_session = next((s for s in dash_sessions if s["id"] == follow_session_id), None)
    assert follow_session is not None
    assert follow_session["is_follow_up"] is True
    assert follow_session["follow_up_to"] == session_id
    print(f"[9] Follow-up verified in Dashboard Mailmerge with parent linkage ✅")

    print("\n=======================================================")
    print("ALL REQUESTED ADVANCED FEATURES VERIFIED AND PASSING! ✅")
    print("=======================================================\n")

if __name__ == "__main__":
    test_all_new_features()
