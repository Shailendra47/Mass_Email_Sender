"""
Production Readiness, DNS Deliverability, and End-to-End Smoke Test Script.

Usage:
  python scripts/verify_production.py
  python scripts/verify_production.py --domain yourdomain.com
"""
import argparse
import io
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for _p in (str(ROOT), str(ROOT / "backend"), str(ROOT / "databases"), str(ROOT / "middleware")):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def check_env_config() -> list[str]:
    issues = []
    env_path = ROOT / ".env"
    env_map = {}
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env_map[k.strip()] = v.strip().strip('"').strip("'")

    def _get(k: str) -> str:
        return os.environ.get(k) or env_map.get(k, "")

    for key in ("MONGODB_URI", "ADMIN_PASSWORD", "UNSUB_SECRET", "SENDER_ENCRYPTION_KEY"):
        val = _get(key)
        if not val or "change-this" in val or len(val) < 12:
            issues.append(f"{key} is missing or too weak")

    dev_reload = _get("DEV_RELOAD").lower()
    if dev_reload in ("1", "true", "yes"):
        issues.append("DEV_RELOAD must be false in production")

    pub_url = _get("PUBLIC_BASE_URL")
    if not pub_url.startswith("https://"):
        issues.append(f"PUBLIC_BASE_URL should start with https:// (currently: {pub_url or 'unset'})")

    return issues


def check_dns_deliverability(domain: str) -> dict[str, bool]:
    results = {"spf": False, "dmarc": False, "dkim": False}
    try:
        import dns.resolver  # dnspython
    except ImportError:
        print("[DNS] dnspython not installed; skipping DNS lookup.")
        return results

    def _txt(name: str) -> list[str]:
        try:
            ans = dns.resolver.resolve(name, "TXT", lifetime=4.0)
            return ["".join(s.decode("utf-8", errors="ignore") for s in r.strings) for r in ans]
        except Exception:
            return []

    results["spf"] = any("v=spf1" in t.lower() for t in _txt(domain))
    results["dmarc"] = any("v=dmarc1" in t.lower() for t in _txt(f"_dmarc.{domain}"))
    for sel in ("default", "google", "selector1", "selector2", "mail", "dkim"):
        if any("v=dkim1" in t.lower() or "k=rsa" in t.lower() for t in _txt(f"{sel}._domainkey.{domain}")):
            results["dkim"] = True
            break
    return results


def run_smoke_tests():
    from fastapi.testclient import TestClient
    import app
    import email_engine
    import data_manager

    client = TestClient(app.app)
    admin_user, admin_pw = data_manager._get_admin_credentials()
    assert admin_pw, "ADMIN_PASSWORD must be configured"

    # 1. Auth + Rate Limit
    app._LOGIN_FAILURES.clear()
    login_res = client.post("/api/login", json={"username": admin_user, "password": admin_pw})
    assert login_res.status_code == 200 and login_res.json().get("token"), f"Admin login failed: {login_res.text}"
    tok = login_res.json()["token"]
    headers = {"Authorization": f"Bearer {tok}"}

    for _ in range(10):
        client.post("/api/login", json={"username": "smoke_ratelimit", "password": "bad"})
    r429 = client.post("/api/login", json={"username": "smoke_ratelimit", "password": "bad"})
    assert r429.status_code == 429, f"Expected 429 rate limit, got {r429.status_code}"
    app._LOGIN_FAILURES.clear()

    # 2. CSV Preview + Group Import
    csv_bytes = b"Email,First Name,Company\nsmoke_user@example.com,Smoke,Profilent\n"
    prev = client.post(
        "/api/contacts/csv-preview",
        headers={"Authorization": f"Bearer {tok}"},
        files={"file": ("smoke.csv", io.BytesIO(csv_bytes), "text/csv")},
    )
    assert prev.status_code == 200 and "Email" in prev.json().get("columns", []), prev.text

    grp_res = client.post(
        "/api/groups",
        headers=headers,
        json={
            "name": "Smoke Test Group",
            "contacts": [{"email": "smoke_user@example.com", "first_name": "Smoke", "company_name": "Profilent"}],
        },
    )
    assert grp_res.status_code == 200 and grp_res.json().get("success"), grp_res.text
    grp_id = grp_res.json()["group"]["id"]

    # 3. Mailmerge + Tracking + Unsubscribe
    unsub_url = email_engine.build_unsubscribe_url("smoke_user@example.com", "https://mail.example.com")
    merged = email_engine.personalize_text(
        "Hi {first_name} at {{company_name}} - {unsubscribe_link}",
        {"first_name": "Smoke", "company_name": "Profilent", "unsubscribe_link": unsub_url},
    )
    assert "Hi Smoke at Profilent" in merged and "/unsubscribe?" in merged

    ro = client.get("/api/track/open/SMOKESES__0__c21va2VfdXNlckBleGFtcGxlLmNvbQ.png")
    assert ro.status_code == 200 and ro.headers["content-type"] == "image/png"
    rc = client.get("/api/track/click/SMOKESES__0__c21va2VfdXNlckBleGFtcGxlLmNvbQ?url=https://example.com", follow_redirects=False)
    assert rc.status_code == 302
    rs = client.get("/api/tracking/stats", headers=headers)
    assert rs.status_code == 200 and rs.json()["opens"] >= 1 and rs.json()["clicks"] >= 1

    unsub_path = "/" + unsub_url.split("/", 3)[3]
    ru = client.get(unsub_path)
    assert ru.status_code == 200 and "unsubscribed" in ru.text.lower()

    # Verify /api/send blocks unsubscribed recipient
    send_blocked = client.post(
        "/api/send",
        headers=headers,
        json={
            "type": "direct",
            "sender_ids": [],
            "recipients": [{"email": "smoke_user@example.com", "first_name": "Smoke"}],
            "subject": "Test",
            "body": "Test",
            "dry_run": True,
        },
    )
    assert send_blocked.status_code == 400 and "unsubscribed" in send_blocked.text.lower(), send_blocked.text

    # Cleanup
    client.delete(f"/api/groups/{grp_id}", headers=headers)
    app._revoke_token(tok)
    print("SMOKE_TESTS_PASSED")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--domain", type=str, default="", help="Sending domain for SPF/DKIM/DMARC check")
    args = parser.parse_args()

    env_issues = check_env_config()
    if env_issues:
        print("[ENV WARNINGS]:", "; ".join(env_issues))
    else:
        print("[ENV] All required production environment variables are configured.")

    if args.domain:
        dns_res = check_dns_deliverability(args.domain)
        print(f"[DNS {args.domain}] SPF={dns_res['spf']} DKIM={dns_res['dkim']} DMARC={dns_res['dmarc']}")

    run_smoke_tests()


if __name__ == "__main__":
    main()
