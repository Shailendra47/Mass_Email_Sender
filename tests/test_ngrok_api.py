import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fastapi.testclient import TestClient
from app import app
import ngrok_manager

client = TestClient(app)

def test_ngrok_integration():
    print("\n--- Testing Ngrok Endpoints ---")
    # 1. Login to get token
    login_resp = client.post("/api/login", json={"username": "Admin", "password": "PPL123"})
    assert login_resp.status_code == 200
    token = login_resp.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    # 2. Get Ngrok Status
    status_resp = client.get("/api/ngrok/status", headers=headers)
    assert status_resp.status_code == 200
    st = status_resp.json()
    print(f"  Current status: is_active={st['is_active']}, port={st['port']}, authtoken_set={st['authtoken_set']}")
    assert "is_active" in st
    assert "public_url" in st

    # 3. Update Ngrok Config
    cfg_resp = client.post("/api/ngrok/config", headers=headers, json={
        "auto_start": False,
        "custom_domain": "test.ngrok.app"
    })
    assert cfg_resp.status_code == 200
    cfg_data = cfg_resp.json()
    assert cfg_data["config"]["custom_domain"] == "test.ngrok.app"
    print("  Updated ngrok config successfully ✅")

    # 4. Stop tunnel endpoint
    stop_resp = client.post("/api/ngrok/stop", headers=headers)
    assert stop_resp.status_code == 200
    print("  Stop tunnel endpoint responded 200 OK ✅")

    print("\n===============================")
    print("NGROK API INTEGRATION PASSED! ✅")
    print("===============================")

if __name__ == "__main__":
    test_ngrok_integration()
