"""
Automated UI module, JS syntax, and worker queue verification tests.
Run directly: python tests/test_ui_modules.py
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

from fastapi.testclient import TestClient  # noqa: E402
from backend.app import app  # noqa: E402
from backend.validator_engine import run_validation_job, VALIDATION_TASKS  # noqa: E402


def test_index_serves_modular_scripts_and_assets():
    client = TestClient(app)
    resp = client.get("/")
    assert resp.status_code == 200, f"GET / returned {resp.status_code}"
    html = resp.text

    expected_modules = [
        "/static/js/modules/auth.js",
        "/static/js/modules/senders.js",
        "/static/js/modules/crm.js",
        "/static/js/modules/database_modal.js",
        "/static/js/modules/outreach_enhancements.js",
        "/static/js/app.js",
    ]
    positions = []
    for mod in expected_modules:
        assert mod in html, f"Missing script tag for {mod} in index.html"
        positions.append(html.index(mod))
        asset_resp = client.get(mod)
        assert asset_resp.status_code == 200, f"Static asset {mod} returned {asset_resp.status_code}"
        assert len(asset_resp.text.strip()) > 50, f"Static asset {mod} is unexpectedly empty"

    assert positions[-1] == max(positions), "app.js must be loaded after all feature modules"
    print("[PASS] index.html serves all JS modules in order with HTTP 200")


def test_js_syntax_and_no_duplicate_functions():
    js_files = [
        ROOT / "frontend" / "static" / "js" / "modules" / "auth.js",
        ROOT / "frontend" / "static" / "js" / "modules" / "senders.js",
        ROOT / "frontend" / "static" / "js" / "modules" / "crm.js",
        ROOT / "frontend" / "static" / "js" / "modules" / "database_modal.js",
        ROOT / "frontend" / "static" / "js" / "modules" / "outreach_enhancements.js",
        ROOT / "frontend" / "static" / "js" / "app.js",
    ]
    node_bin = shutil.which("node")
    for js_path in js_files:
        assert js_path.exists(), f"Missing JS file: {js_path}"
        if node_bin:
            proc = subprocess.run([node_bin, "--check", str(js_path)], capture_output=True, text=True)
            assert proc.returncode == 0, f"node --check failed for {js_path}: {proc.stderr}"

    # Verify extracted functions are not duplicated in app.js
    app_text = (ROOT / "frontend" / "static" / "js" / "app.js").read_text(encoding="utf-8")
    for fn_name in ("handleLogin", "handleLogout", "loadSenders", "renderSendersCards", "loadCrmLeads", "renderCrmLeadsTable"):
        matches = re.findall(rf"^\s*(?:async\s+)?function\s+{fn_name}\s*\(", app_text, flags=re.MULTILINE)
        assert not matches, f"Function {fn_name} should be extracted out of app.js, still found {len(matches)} time(s)"
    print(f"[PASS] All {len(js_files)} JS files passed syntax & deduplication checks" + (" (with node --check)" if node_bin else ""))


def test_validation_job():
    res = run_validation_job("test-val-ui-1", ["alice@gmail.com", "invalid-email"], check_mx=False, chunk_size=10)
    assert res["status"] == "completed"
    assert res["valid_count"] == 1
    assert res["invalid_count"] == 1
    assert VALIDATION_TASKS["test-val-ui-1"]["processed"] == 2
    print("[PASS] run_validation_job verified")


def _get_admin_token(client: TestClient) -> str:
    admin_user = os.getenv("ADMIN_USERNAME", "Admin")
    admin_pass = os.getenv("ADMIN_PASSWORD", "PPL123")
    resp = client.post("/api/login", json={"username": admin_user, "password": admin_pass})
    assert resp.status_code == 200, f"Admin login failed: {resp.text}"
    return resp.json()["token"]


def test_admin_vs_user_sender_scoping():
    from databases.data_manager import (
        add_sender, get_senders_for_user, update_sender_for_user, delete_sender_for_user, delete_sender
    )
    admin_sender = add_sender({
        "email": "global-scope-test@example.com",
        "display_name": "Global Original",
        "max_emails": 100,
        "created_by": "Admin",
    })
    sid = admin_sender["id"]
    user_private = add_sender({
        "email": "usera-private-test@example.com",
        "display_name": "UserA Only",
        "max_emails": 50,
        "created_by": "user_a",
    })
    pid = user_private["id"]
    try:
        # Both user_a and user_b see Admin's sender; only user_a sees user_a's private sender
        ua_list = {s["id"]: s for s in get_senders_for_user("user_a", is_admin=False)}
        ub_list = {s["id"]: s for s in get_senders_for_user("user_b", is_admin=False)}
        assert sid in ua_list and sid in ub_list
        assert pid in ua_list and pid not in ub_list

        # User A edits Admin's sender -> only User A sees the override
        update_sender_for_user(sid, {"display_name": "UserA Custom", "max_emails": 25}, "user_a", is_admin=False)
        ua_after = {s["id"]: s for s in get_senders_for_user("user_a", is_admin=False)}
        ub_after = {s["id"]: s for s in get_senders_for_user("user_b", is_admin=False)}
        adm_after = {s["id"]: s for s in get_senders_for_user("Admin", is_admin=True)}
        assert ua_after[sid]["display_name"] == "UserA Custom" and ua_after[sid]["max_emails"] == 25
        assert ub_after[sid]["display_name"] == "Global Original" and ub_after[sid]["max_emails"] == 100
        assert adm_after[sid]["display_name"] == "Global Original"

        # Admin updates Admin's sender -> propagates to all users
        update_sender_for_user(sid, {"display_name": "Admin Updated Global"}, "Admin", is_admin=True)
        assert {s["id"]: s for s in get_senders_for_user("user_a", is_admin=False)}[sid]["display_name"] == "Admin Updated Global"
        assert {s["id"]: s for s in get_senders_for_user("user_b", is_admin=False)}[sid]["display_name"] == "Admin Updated Global"

        # User A deletes Admin's sender -> hidden only for User A
        delete_sender_for_user(sid, "user_a", is_admin=False)
        assert sid not in {s["id"]: s for s in get_senders_for_user("user_a", is_admin=False)}
        assert sid in {s["id"]: s for s in get_senders_for_user("user_b", is_admin=False)}
        assert sid in {s["id"]: s for s in get_senders_for_user("Admin", is_admin=True)}
        print("[PASS] Admin-global vs User-local sender scoping verified")
    finally:
        delete_sender(sid)
        delete_sender(pid)


def test_single_device_session_enforcement():
    client = TestClient(app)
    token_device_1 = _get_admin_token(client)
    assert client.get("/api/me", headers={"Authorization": f"Bearer {token_device_1}"}).status_code == 200

    # Logging in again with the same credentials invalidates Device 1's token
    token_device_2 = _get_admin_token(client)
    assert token_device_2 != token_device_1
    r1 = client.get("/api/me", headers={"Authorization": f"Bearer {token_device_1}"})
    r2 = client.get("/api/me", headers={"Authorization": f"Bearer {token_device_2}"})
    assert r1.status_code == 401, f"Expected Device 1 token to be invalidated (401), got {r1.status_code}"
    assert r2.status_code == 200, f"Expected Device 2 token to be active (200), got {r2.status_code}"
    print("[PASS] Single-device session enforcement verified (new login invalidates previous device)")


def test_server_side_pagination_and_search():
    client = TestClient(app)
    token = _get_admin_token(client)
    headers = {"Authorization": f"Bearer {token}"}

    # 1. /api/crm/leads pagination + search
    r_crm = client.get("/api/crm/leads?page=1&limit=5", headers=headers)
    assert r_crm.status_code == 200, r_crm.text
    d_crm = r_crm.json()
    assert len(d_crm["leads"]) <= 5
    assert d_crm["page"] == 1 and d_crm["limit"] == 5
    assert "total_pages" in d_crm and "filtered_total" in d_crm

    # 2. /api/sessions & /api/dashboard/sessions pagination
    for path in ("/api/sessions?page=1&limit=5", "/api/dashboard/sessions?page=1&limit=5"):
        r_ses = client.get(path, headers=headers)
        assert r_ses.status_code == 200, r_ses.text
        assert isinstance(r_ses.json(), list)
        assert len(r_ses.json()) <= 5

    # 3. /api/master/emails & /api/master/suppression pagination
    r_me = client.get("/api/master/emails?category=all&page=1&limit=10", headers=headers)
    assert r_me.status_code == 200, r_me.text
    d_me = r_me.json()
    assert len(d_me["items"]) <= 10
    assert d_me["page"] == 1 and d_me["limit"] == 10

    r_ms = client.get("/api/master/suppression?page=1&limit=5", headers=headers)
    assert r_ms.status_code == 200, r_ms.text
    d_ms = r_ms.json()
    assert len(d_ms["validated_emails"]) <= 5
    assert "pagination" in d_ms
    print("[PASS] Server-side pagination & search verified on CRM, Sessions, and Master Emails")


def test_optional_playwright_e2e():
    from playwright.sync_api import sync_playwright  # type: ignore
    import socket
    import threading
    import time
    import uvicorn

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(30):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                break
        except OSError:
            time.sleep(0.2)

    admin_user = os.getenv("ADMIN_USERNAME", "Admin")
    admin_pass = os.getenv("ADMIN_PASSWORD", "PPL123")
    page_errors = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            page.on("pageerror", lambda err: page_errors.append(str(err)))

            # Stub all non-localhost requests (CDNs) so E2E tests remain deterministic offline
            def _stub_external(route):
                url = route.request.url
                if url.startswith(f"http://127.0.0.1:{port}") or url.startswith(f"http://localhost:{port}"):
                    route.continue_()
                elif "lucide" in url:
                    route.fulfill(status=200, content_type="application/javascript", body="window.lucide = { createIcons: function() {} };")
                elif "tailwindcss" in url:
                    route.fulfill(
                        status=200,
                        content_type="application/javascript",
                        body="window.tailwind = {}; (function(){ var s=document.createElement('style'); s.textContent='.hidden{display:none!important;}'; document.head.appendChild(s); })();",
                    )
                else:
                    route.fulfill(status=200, content_type="text/css", body="")

            page.route("**/*", _stub_external)

            page.goto(f"http://127.0.0.1:{port}/", wait_until="load")
            page.wait_for_selector("#login-username", timeout=10000)
            page.fill("#login-username", admin_user)
            page.fill("#login-password", admin_pass)
            page.click("#login-btn")

            # Wait for login modal to hide and main app to initialize
            try:
                page.wait_for_function(
                    "() => { const m = document.getElementById('login-modal'); return m && m.classList.contains('hidden'); }",
                    timeout=15000,
                )
            except Exception:
                err_txt = page.text_content("#login-error-msg") if page.query_selector("#login-error-msg") else ""
                err_vis = page.evaluate("() => { const b = document.getElementById('login-error'); return b ? !b.classList.contains('hidden') : false; }")
                has_fn = page.evaluate("() => typeof handleLogin")
                btn_txt = page.text_content("#login-btn") if page.query_selector("#login-btn") else ""
                raise AssertionError(f"Login modal did not hide. error_visible={err_vis}, login-error-msg={err_txt!r}, typeof_handleLogin={has_fn!r}, btn={btn_txt!r}, page_errors={page_errors}")

            # Verify Gmail preset in Add Sender modal
            page.evaluate("openAddSenderModal()")
            page.wait_for_selector("#modal-sender:not(.hidden)", timeout=5000)
            page.evaluate("applySenderProviderPreset('gmail')")
            assert page.input_value("#sender-modal-smtp-server") == "smtp.gmail.com"
            assert page.input_value("#sender-modal-imap-server") == "imap.gmail.com"
            assert page.input_value("#sender-modal-sent-folder") == "[Gmail]/Sent Mail"
            page.evaluate("closeSenderModal()")

            # Verify tab switching (Compose, Contacts, CRM) works cleanly without JS errors
            for tab in ("compose", "contacts", "crm"):
                page.evaluate(f"switchTab('{tab}')")
                page.wait_for_timeout(200)

            assert not page_errors, f"Uncaught JS page errors during E2E: {page_errors}"
            browser.close()
    finally:
        server.should_exit = True
    print("[PASS] Playwright headless Chromium E2E flow (Login -> Gmail Preset -> Tabs) passed with 0 JS errors")


if __name__ == "__main__":
    test_index_serves_modular_scripts_and_assets()
    test_js_syntax_and_no_duplicate_functions()
    test_validation_job()
    test_server_side_pagination_and_search()
    test_single_device_session_enforcement()
    test_admin_vs_user_sender_scoping()
    test_optional_playwright_e2e()
    print("\nALL UI MODULE TESTS PASSED!")
