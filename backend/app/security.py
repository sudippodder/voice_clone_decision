from collections import defaultdict, deque
from datetime import datetime
import secrets
import threading
import time
from fastapi import Header, HTTPException, Request
from sqlalchemy import func
from sqlalchemy.orm import Session
from .config import settings
from .models import Message
from .token_tracking import calculate_cost

_RATE_LOCK = threading.Lock()
_RATE_BUCKETS: dict[str, deque[float]] = defaultdict(deque)


def verify_admin_key(candidate: str | None) -> bool:
    """Constant-time validation against configured ADMIN_API_KEY."""
    expected = (settings.admin_api_key or "").strip()
    if not expected or not candidate:
        return False
    return secrets.compare_digest(candidate.strip(), expected)


def require_admin(x_admin_key: str | None = Header(default=None)):
    """FastAPI dependency enforcing valid X-Admin-Key header."""
    if not verify_admin_key(x_admin_key):
        raise HTTPException(status_code=401, detail="Invalid admin API key")


def get_client_ip(request: Request) -> str:
    """Extract caller IP respecting reverse-proxy X-Forwarded-For."""
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    if forwarded:
        return forwarded
    return request.client.host if request.client else "unknown"


def check_rate_limit(bucket_key: str, limit: int, window_seconds: int = 60) -> bool:
    """Thread-safe sliding window rate limiter. Returns True if allowed, False if exceeded."""
    if limit <= 0:
        return True
    now = time.monotonic()
    cutoff = now - window_seconds
    with _RATE_LOCK:
        dq = _RATE_BUCKETS[bucket_key]
        while dq and dq[0] < cutoff:
            dq.popleft()
        if len(dq) >= limit:
            return False
        dq.append(now)
        return True


def enforce_rate_limit(bucket_key: str, limit: int, window_seconds: int = 60):
    """Raise HTTP 429 when sliding-window rate limit is exceeded."""
    if not check_rate_limit(bucket_key, limit, window_seconds):
        raise HTTPException(
            status_code=429,
            detail="Rate limit exceeded. Please wait before sending more requests.",
        )


def check_daily_spend_budget(db: Session) -> tuple[bool, float]:
    """Check whether today's recorded AI token spend is below max_daily_ai_spend_usd."""
    cap = float(getattr(settings, "max_daily_ai_spend_usd", 0.0) or 0.0)
    if cap <= 0:
        return True, 0.0
    today_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    rows = (
        db.query(
            Message.model_name,
            func.coalesce(func.sum(Message.prompt_tokens), 0),
            func.coalesce(func.sum(Message.completion_tokens), 0),
        )
        .filter(Message.created_at >= today_start, Message.total_tokens > 0)
        .group_by(Message.model_name)
        .all()
    )
    total_spend = 0.0
    for model_name, p_tok, c_tok in rows:
        total_spend += calculate_cost(int(p_tok or 0), int(c_tok or 0), model_name or settings.llm_model)
    return total_spend < cap, round(total_spend, 6)


def enforce_daily_spend_budget(db: Session):
    """Raise HTTP 429 if today's AI spend cap has been reached."""
    allowed, current_spend = check_daily_spend_budget(db)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail=(
                f"Daily AI spend safeguard reached (${current_spend:.2f} / "
                f"${settings.max_daily_ai_spend_usd:.2f}). Adjust MAX_DAILY_AI_SPEND_USD to resume."
            ),
        )
