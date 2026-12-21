"""
Standalone RQ Worker entrypoint for MassMailSender.

Run alongside multi-worker `uvicorn`:
    python backend/worker.py
"""

from __future__ import annotations

import os
import sys

_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_BACKEND_DIR = os.path.join(_BASE_DIR, "backend")
_DATABASES_DIR = os.path.join(_BASE_DIR, "databases")

for _p in (_BASE_DIR, _BACKEND_DIR, _DATABASES_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from dotenv import load_dotenv  # noqa: E402

load_dotenv(os.path.join(_BASE_DIR, ".env"))

from task_queue import get_redis_connection, _QUEUE_NAME  # noqa: E402


def main() -> None:
    conn = get_redis_connection()
    if conn is None:
        raise RuntimeError(
            "Cannot start RQ worker: REDIS_URL is not configured or Redis is unreachable."
        )
    from rq import Worker  # type: ignore

    worker = Worker([_QUEUE_NAME], connection=conn)
    print(f"[Worker] Listening on Redis queue '{_QUEUE_NAME}'...")
    worker.work()


if __name__ == "__main__":
    main()
