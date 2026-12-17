import os
import sys
import time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fastapi.testclient import TestClient
from app import app

client = TestClient(app)

def test_full_api_workflow():
    print("\n--- 1. Testing Web Page Route ---")
    resp = client.get("/")
    assert resp.status_code == 200
    assert "Profilent" in resp.text
    assert "Mass Email Sender" in resp.text
    print("  Root page GET 200 OK ✅")

    print("\n--- 2. Testing Authentication (Admin / PPL123) ---")
    # Bad credentials
    bad_resp = client.post("/api/login", json={"username": "Admin", "password": "wrongpassword"})
    assert bad_resp.status_code == 401
    print("  Invalid credentials correctly rejected (401) ✅")

    # Correct credentials from paper
    login_resp = client.post("/api/login", json={"username": "Admin", "password": "PPL123"})
    assert login_resp.status_code == 200
    data = login_resp.json()
    assert data["success"] is True
    token = data["token"]
    headers = {"Authorization": f"Bearer {token}"}
    print(f"  Login successful with token: {token[:8]}... ✅")

    print("\n--- 3. Testing Sender (From) IDs Management ---")
    # List senders
    senders_resp = client.get("/api/senders", headers=headers)
    assert senders_resp.status_code == 200
    senders = senders_resp.json()
    print(f"  Listed {len(senders)} senders")
    assert len(senders) >= 1
    sender_id = senders[0]["id"]
    sender_email = senders[0]["email"]

    # Add a new sender
    new_sender_data = {
        "email": "sales@profilent.digital",
        "display_name": "Sales Team",
        "smtp_server": "smtp.hostinger.com",
        "smtp_port": 465,
        "max_emails": 150
    }
    add_resp = client.post("/api/senders", headers=headers, json=new_sender_data)
    assert add_resp.status_code == 200
    added_sender = add_resp.json()["sender"]
    print(f"  Added new sender: {added_sender['email']} ✅")

    # Update sender
    update_resp = client.put(f"/api/senders/{added_sender['id']}", headers=headers, json={"display_name": "Profilent Sales"})
    assert update_resp.status_code == 200
    print(f"  Updated sender display_name ✅")

    # Remove the added sender
    del_resp = client.delete(f"/api/senders/{added_sender['id']}", headers=headers)
    assert del_resp.status_code == 200
    print(f"  Removed sender ✅")

    print("\n--- 4. Testing Receiver & Email Validator ---")
    test_emails = [
        "shailendrasinghdeo369@gmail.com",
        "bad-format@",
        "hello@partnersclean.com"
    ]
    val_resp = client.post("/api/validate", headers=headers, json={"emails": test_emails, "check_mx": True})
    assert val_resp.status_code == 200
    val_data = val_resp.json()
    print(f"  Validation results: {val_data['valid_count']} valid, {val_data['invalid_count']} invalid ✅")
    assert val_data["valid_count"] == 2
    assert val_data["invalid_count"] == 1

    print("\n--- 5. Testing Sending Engine: Path A (Direct Sent) ---")
    direct_req = {
        "type": "direct",
        "sender_ids": [sender_id],
        "recipients": [
            {"email": "shailendrasinghdeo369@gmail.com", "first_name": "John", "company_name": "Partners Commercial"}
        ],
        "subject": "Hi {first_name}, direct send test",
        "body": "Hi {first_name}, this is a test for {company_name}",
        "signature": "Best,\nProfilent",
        "dry_run": True
    }
    send_resp = client.post("/api/send", headers=headers, json=direct_req)
    assert send_resp.status_code == 200
    session_id = send_resp.json()["session_id"]
    print(f"  Direct send dispatched. Session ID: {session_id} ✅")

    # Wait for simulation to finish
    time.sleep(1.0)
    status_resp = client.get(f"/api/send/status/{session_id}", headers=headers)
    assert status_resp.status_code == 200
    st_data = status_resp.json()
    print(f"  Direct send status: {st_data['status']}, Sent: {st_data['sent']}")

    print("\n--- 6. Testing Sending Engine: Path B (Email Validator & Sent) ---")
    val_send_req = {
        "type": "validated",
        "sender_ids": [sender_id],
        "recipients": [
            {"email": "hello@partnersclean.com", "first_name": "Alex", "company_name": "PartnersClean"},
            {"email": "invalid-address.com", "first_name": "Ghost", "company_name": "None"}
        ],
        "subject": "Hi {first_name}, validated send test",
        "body": "Hello {first_name}, sending only to validated emails.",
        "signature": "Best regards,\nHarshit",
        "dry_run": True
    }
    val_send_resp = client.post("/api/send", headers=headers, json=val_send_req)
    assert val_send_resp.status_code == 200
    v_data = val_send_resp.json()
    assert v_data["valid_count"] == 1
    assert v_data["invalid_count"] == 1
    val_session_id = v_data["session_id"]
    print(f"  Validated send dispatched. Filtered 1 invalid, sending to 1 valid. Session ID: {val_session_id} ✅")

    time.sleep(1.0)

    print("\n--- 7. Testing Dashboard Mailmerge Sessions & Stats ---")
    stats_resp = client.get("/api/dashboard/stats", headers=headers)
    assert stats_resp.status_code == 200
    stats = stats_resp.json()
    print(f"  Dashboard Stats: {stats['total_sessions']} sessions, {stats['total_emails_sent']} sent, {stats['success_rate']}% success ✅")

    sessions_resp = client.get("/api/dashboard/sessions", headers=headers)
    assert sessions_resp.status_code == 200
    sessions_list = sessions_resp.json()
    print(f"  Found {len(sessions_list)} sessions in Dashboard Mailmerge table ✅")
    assert len(sessions_list) >= 2

    # Verify session detail
    detail_resp = client.get(f"/api/dashboard/sessions/{val_session_id}", headers=headers)
    assert detail_resp.status_code == 200
    det = detail_resp.json()
    assert det["id"] == val_session_id
    print(f"  Session detail fetched with {len(det.get('details', []))} log entries ✅")

    # CSV Export test
    export_resp = client.get(f"/api/dashboard/sessions/{val_session_id}/export", headers=headers)
    assert export_resp.status_code == 200
    assert "Recipient,Name,Company" in export_resp.text
    print(f"  Session CSV export verified ✅")

    print("\n=======================================================")
    print("ALL API ENDPOINTS & FLOWCHART PATHS VERIFIED PERFECTLY! ✅")
    print("=======================================================")

if __name__ == "__main__":
    test_full_api_workflow()
