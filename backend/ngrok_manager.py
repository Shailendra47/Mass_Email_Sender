import os
import sys
import json
import tempfile
from pathlib import Path

# Ensure pyngrok script directory is in PATH on Windows
scripts_dir = r"C:\Users\ACER\AppData\Roaming\Python\Python313\Scripts"
if os.path.exists(scripts_dir) and scripts_dir not in os.environ.get("PATH", ""):
    os.environ["PATH"] = f"{scripts_dir};{os.environ.get('PATH', '')}"

from pyngrok import ngrok, conf, exception

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(tempfile.gettempdir()) / "massmailsender_ngrok"
DATA_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_FILE = DATA_DIR / "ngrok_config.json"

_current_tunnel = None
_tunnel_error = None

def get_config() -> dict:
    if CONFIG_FILE.exists():
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {
        "authtoken": "",
        "auto_start": False,
        "custom_domain": "",
        "port": 5000
    }

def save_config(config: dict):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)

def set_authtoken(token: str):
    token = (token or "").strip()
    if token:
        ngrok.set_auth_token(token)
    cfg = get_config()
    cfg["authtoken"] = token
    save_config(cfg)
    return True

def get_status() -> dict:
    global _current_tunnel, _tunnel_error
    cfg = get_config()

    # Query active tunnels from pyngrok
    try:
        tunnels = ngrok.get_tunnels()
        if tunnels:
            _current_tunnel = tunnels[0]
            _tunnel_error = None
            return {
                "is_active": True,
                "public_url": _current_tunnel.public_url,
                "port": cfg.get("port", 5000),
                "authtoken_set": bool(cfg.get("authtoken")),
                "auto_start": cfg.get("auto_start", False),
                "custom_domain": cfg.get("custom_domain", ""),
                "error": None
            }
    except Exception as e:
        pass

    return {
        "is_active": False,
        "public_url": None,
        "port": cfg.get("port", 8080),
        "authtoken_set": bool(cfg.get("authtoken")),
        "auto_start": cfg.get("auto_start", False),
        "custom_domain": cfg.get("custom_domain", ""),
        "error": _tunnel_error
    }

def start_tunnel(port: int = 5000, authtoken: str = None, domain: str = None) -> dict:
    global _current_tunnel, _tunnel_error
    cfg = get_config()
    token = authtoken or cfg.get("authtoken")
    custom_domain = domain or cfg.get("custom_domain")

    if token:
        try:
            ngrok.set_auth_token(token.strip())
        except Exception as e:
            _tunnel_error = f"Failed to set auth token: {str(e)}"
            return {"success": False, "error": _tunnel_error}

    try:
        # Check if already running
        existing = ngrok.get_tunnels()
        for t in existing:
            if f":{port}" in t.config.get("addr", ""):
                _current_tunnel = t
                _tunnel_error = None
                return {"success": True, "public_url": t.public_url, "port": port}

        # Connect new tunnel
        options = {"addr": str(port), "proto": "http"}
        if custom_domain:
            options["domain"] = custom_domain.strip()

        _current_tunnel = ngrok.connect(**options)
        _tunnel_error = None

        cfg["port"] = port
        save_config(cfg)

        return {
            "success": True,
            "public_url": _current_tunnel.public_url,
            "port": port
        }
    except exception.PyngrokNgrokError as e:
        msg = str(e)
        if "authtoken" in msg.lower() or "err_ngrok_4018" in msg.lower() or "authentication" in msg.lower():
            _tunnel_error = "Ngrok requires a free authtoken. Please enter your authtoken in Ngrok settings."
        else:
            _tunnel_error = f"Ngrok error: {msg}"
        return {"success": False, "error": _tunnel_error}
    except Exception as e:
        _tunnel_error = f"Failed to start tunnel: {str(e)}"
        return {"success": False, "error": _tunnel_error}

def stop_tunnel() -> dict:
    global _current_tunnel, _tunnel_error
    try:
        tunnels = ngrok.get_tunnels()
        for t in tunnels:
            ngrok.disconnect(t.public_url)
        ngrok.kill()
        _current_tunnel = None
        _tunnel_error = None
        return {"success": True, "message": "Ngrok tunnel stopped."}
    except Exception as e:
        _tunnel_error = str(e)
        return {"success": False, "error": str(e)}

def auto_start_if_configured(port: int = 5000):
    cfg = get_config()
    if cfg.get("auto_start", False):
        print(f"[NGROK] Auto-start is enabled. Launching tunnel on port {port}...")
        res = start_tunnel(port=port)
        if res.get("success"):
            print(f"[NGROK] Tunnel active at: {res.get('public_url')}")
        else:
            print(f"[NGROK] Notice: {res.get('error')}")
