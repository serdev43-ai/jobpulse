"""Optional Telegram alerts (free Bot API). No token configured → no-op.

The bot token is part of the URL path, so the URL is never logged.
"""

from __future__ import annotations

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential_jitter

from jobpulse.config import Settings, get_settings
from jobpulse.logging import get_logger

log = get_logger(__name__)

API = "https://api.telegram.org"


@retry(
    retry=retry_if_exception_type((httpx.TransportError, httpx.HTTPStatusError)),
    wait=wait_exponential_jitter(multiplier=2, max=30, jitter=2),
    stop=stop_after_attempt(3),
    reraise=True,
)
def _post(client: httpx.Client, url: str, payload: dict[str, str]) -> None:
    resp = client.post(url, json=payload)
    if resp.status_code == 429 or resp.status_code >= 500:
        resp.raise_for_status()
    if resp.status_code >= 400:
        # 4xx (bad token / chat id) will not fix itself on retry.
        log.error("telegram_rejected", status=resp.status_code)


def send_telegram(
    text: str, settings: Settings | None = None, client: httpx.Client | None = None
) -> bool:
    """Send `text` to the configured chat. Returns False when alerts are not configured."""
    s = settings or get_settings()
    if s.telegram_bot_token is None or not s.telegram_chat_id:
        return False
    url = f"{API}/bot{s.telegram_bot_token.get_secret_value()}/sendMessage"
    payload = {"chat_id": s.telegram_chat_id, "text": text[:4000]}
    own = client is None
    http = client or httpx.Client(timeout=s.http_timeout_s, headers={"User-Agent": s.user_agent})
    try:
        _post(http, url, payload)
    finally:
        if own:
            http.close()
    log.info("telegram_sent", chars=len(payload["text"]))
    return True
