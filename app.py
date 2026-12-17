"""Root entrypoint shim delegating to backend/app.py so `python app.py` and `uvicorn app:app` work unchanged."""
import os
import sys
from pathlib import Path

_ROOT_DIR = Path(__file__).resolve().parent
for _p in (str(_ROOT_DIR), str(_ROOT_DIR / "backend"), str(_ROOT_DIR / "databases"), str(_ROOT_DIR / "middleware")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

if __name__ != "__main__":
    from backend.app import *  # noqa: F401, F403
    from backend.app import (  # noqa: F401
        app,
        _register_token,
        _revoke_token,
        _is_token_valid,
        _LOGIN_FAILURES,
        _get_public_base_url,
    )
    from backend.ngrok_manager import set_authtoken, start_tunnel  # noqa: F401
from backend.ngrok_manager import set_authtoken, start_tunnel  # noqa: F401

if __name__ == "__main__":
    import argparse
    import uvicorn
    from backend.ngrok_manager import set_authtoken, start_tunnel

    default_port = int(os.environ.get("PORT", 5000))
    default_host = os.environ.get("HOST", "0.0.0.0")
    parser = argparse.ArgumentParser(description="Profilent Mass Mail Sender")
    parser.add_argument("--port", type=int, default=default_port, help=f"Server port (default {default_port})")
    parser.add_argument("--ngrok", action="store_true", help="Launch public ngrok tunnel automatically")
    parser.add_argument("--token", type=str, default=None, help="Ngrok authtoken")
    parser.add_argument("--reload", action="store_true", help="Enable auto-reload for local development")
    args = parser.parse_args()

    if args.token:
        set_authtoken(args.token)

    if args.ngrok:
        print("[NGROK] Starting tunnel on port", args.port)
        tunnel_res = start_tunnel(port=args.port)
        if tunnel_res.get("success"):
            print("\n" + "=" * 60)
            print(f"🚀 NGROK PUBLIC URL: {tunnel_res['public_url']}")
            print("=" * 60 + "\n")
        else:
            print(f"[NGROK] Warning: {tunnel_res.get('error')}\n")

    dev_reload = args.reload or os.environ.get("DEV_RELOAD", "false").strip().lower() in ("1", "true", "yes")
    uvicorn.run(
        "backend.app:app",
        host=default_host,
        port=args.port,
        reload=dev_reload,
        workers=1,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )
