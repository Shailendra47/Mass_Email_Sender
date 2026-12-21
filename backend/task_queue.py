"""
Optional Redis + RQ external worker queue adapter for MassMailSender.

When `REDIS_URL` is configured and `redis` + `rq` are available and reachable,
background sending and validation tasks are enqueued onto an external RQ queue
(`profilent_tasks`) and live task progress/cancellation flags are shared via
Redis keys so `uvicorn` can run with multiple `--workers`.

When `REDIS_URL` is unset (or Redis is unavailable), callers automatically fall
back to in-process daemon threads with zero extra configuration.
"""

from __future__ import annotations

import json
import os
from typing import Any, Callable

_TASK_TTL_SECONDS = 86400  # 24h retention for completed task status in Redis
_QUEUE_NAME = os.getenv("RQ_QUEUE_NAME", "profilent_tasks").strip() or "profilent_tasks"

_redis_conn = None
_rq_queue = None
_redis_checked_url: str | None = None


def _get_redis_url() -> str:
    return os.getenv("REDIS_URL", "").strip()


def get_redis_connection():
    """Return a cached Redis client when REDIS_URL is configured and reachable, else None."""
    global _redis_conn, _rq_queue, _redis_checked_url
    url = _get_redis_url()
    if not url:
        return None
    if _redis_conn is not None and _redis_checked_url == url:
        return _redis_conn
    try:
        import redis  # type: ignore

        conn = redis.from_url(url, socket_connect_timeout=2, socket_timeout=2)
        conn.ping()
        _redis_conn = conn
        _redis_checked_url = url
        _rq_queue = None
        return _redis_conn
    except Exception:
        _redis_conn = None
        _rq_queue = None
        _redis_checked_url = url
        return None


def get_queue():
    """Return an RQ Queue instance when Redis + rq are available, else None."""
    global _rq_queue
    conn = get_redis_connection()
    if conn is None:
        return None
    if _rq_queue is not None:
        return _rq_queue
    try:
        from rq import Queue  # type: ignore

        _rq_queue = Queue(_QUEUE_NAME, connection=conn, default_timeout=3600)
        return _rq_queue
    except Exception:
        _rq_queue = None
        return None


def is_redis_enabled() -> bool:
    """True when external Redis/RQ queueing is configured and reachable."""
    return get_queue() is not None


def enqueue_task(func: Callable[..., Any] | str, *args: Any, job_id: str | None = None, **kwargs: Any) -> bool:
    """Enqueue a callable onto RQ if Redis is enabled; returns True if enqueued."""
    queue = get_queue()
    if queue is None:
        return False
    try:
        queue.enqueue(func, *args, job_id=job_id, kwargs=kwargs)
        return True
    except Exception as exc:
        print(f"[TaskQueue] Failed to enqueue job on Redis/RQ, falling back to thread: {exc}")
        return False


def _state_key(kind: str, task_id: str) -> str:
    return f"profilent:task:{kind}:{task_id}"


def _cancel_key(kind: str, task_id: str) -> str:
    return f"profilent:cancel:{kind}:{task_id}"


def publish_task_state(kind: str, task_id: str, state: dict[str, Any]) -> None:
    """Persist live task progress JSON to Redis (no-op when Redis is disabled)."""
    conn = get_redis_connection()
    if conn is None:
        return
    try:
        conn.setex(_state_key(kind, task_id), _TASK_TTL_SECONDS, json.dumps(state, default=str))
    except Exception:
        pass


def get_task_state(kind: str, task_id: str) -> dict[str, Any] | None:
    """Read live task progress JSON from Redis, or None if unavailable/missing."""
    conn = get_redis_connection()
    if conn is None:
        return None
    try:
        raw = conn.get(_state_key(kind, task_id))
        if not raw:
            return None
        return json.loads(raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw)
    except Exception:
        return None


def request_task_cancel(kind: str, task_id: str) -> bool:
    """Set a cross-process cancellation flag in Redis and update cached state."""
    conn = get_redis_connection()
    if conn is None:
        return False
    try:
        conn.setex(_cancel_key(kind, task_id), _TASK_TTL_SECONDS, "1")
        state = get_task_state(kind, task_id)
        if state and state.get("status") == "in_progress":
            state["cancel_requested"] = True
            state["status"] = "cancelling"
            publish_task_state(kind, task_id, state)
        return True
    except Exception:
        return False


def is_task_cancelled(kind: str, task_id: str) -> bool:
    """Check whether cancellation was requested via Redis."""
    conn = get_redis_connection()
    if conn is None:
        return False
    try:
        return bool(conn.exists(_cancel_key(kind, task_id)))
    except Exception:
        return False
