import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
for _p in (str(_ROOT), str(_ROOT / "backend"), str(_ROOT / "databases"), str(_ROOT / "middleware")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import requests
from backend.validator_engine import validate_single_email, validate_emails_batch
from databases.data_manager import get_senders, get_sessions, create_session, load_contacts_csv
from backend.email_engine import personalize_text, make_email_message

def test_validator():
    print("[TEST 1] Testing Email Validator Engine...")
    test_emails = [
        "shailendrasinghdeo369@gmail.com", # Valid gmail
        "invalid-email-no-at.com",         # Invalid format
        "fake@nonexistentdomain123987xyz.org", # Invalid domain
        "temp@mailinator.com"              # Disposable domain
    ]
    res = validate_emails_batch(test_emails, check_mx=True)
    print(f"  Total tested: {res['total']}")
    print(f"  Valid found: {res['valid_count']}")
    print(f"  Invalid found: {res['invalid_count']}")
    assert res['valid_count'] >= 1, "Expected at least 1 valid email"
    assert res['invalid_count'] >= 2, "Expected at least 2 invalid emails"
    print("  => Validator Engine PASSED ✅")

def test_data_manager():
    print("\n[TEST 2] Testing Data Manager & Senders...")
    senders = get_senders()
    print(f"  Loaded senders: {len(senders)}")
    assert len(senders) >= 1, "Expected at least 1 sender"
    print(f"  First sender: {senders[0]['email']} (Daily max: {senders[0]['max_emails']})")

    contacts = load_contacts_csv()
    print(f"  Contacts loaded from contacts.csv: {len(contacts)}")

    session = create_session({
        "name": "Automated Test Session",
        "type": "validated",
        "sender_email": senders[0]['email'],
        "subject": "Test Subject {first_name}",
        "total_recipients": 5,
        "valid_count": 5,
        "invalid_count": 0,
        "sent_count": 5,
        "failed_count": 0,
        "status": "completed",
        "details": [
            {"recipient": "test1@example.com", "name": "John Doe", "status": "sent", "details": "Accepted"}
        ]
    })
    print(f"  Created test session: {session['id']}")
    sessions = get_sessions()
    assert any(s['id'] == session['id'] for s in sessions), "Session not found in sessions list"
    print("  => Data Manager PASSED ✅")

def test_template_personalization():
    print("\n[TEST 3] Testing Email Template Personalization...")
    tpl_sub = "Hi {first_name}, partnership enquiry with {company_name}"
    tpl_body = "Hello {first_name},\n\nWe would love to connect regarding {company_name}."
    contact = {"first_name": "Sarah", "company_name": "CleanTech"}
    
    sub = personalize_text(tpl_sub, contact)
    body = personalize_text(tpl_body, contact)
    print(f"  Rendered Subject: {sub}")
    assert "Sarah" in sub and "CleanTech" in sub
    assert "Sarah" in body and "CleanTech" in body
    print("  => Personalization PASSED ✅")

if __name__ == "__main__":
    test_validator()
    test_data_manager()
    test_template_personalization()
    print("\n===============================")
    print("ALL CORE UNIT TESTS PASSED! ✅")
    print("===============================")
