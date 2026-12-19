import httpx
import pytest
import respx
from pydantic import SecretStr

from jobpulse.alerts import send_telegram
from jobpulse.config import Settings

pytestmark = pytest.mark.unit


def _settings(**kw: object) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg, arg-type]


def test_noop_without_token() -> None:
    assert send_telegram("hi", _settings()) is False


@respx.mock
def test_sends_and_retries_server_errors() -> None:
    route = respx.post(url__regex=r"https://api\.telegram\.org/bot.+/sendMessage").mock(
        side_effect=[httpx.Response(502), httpx.Response(200, json={"ok": True})]
    )
    s = _settings(telegram_bot_token=SecretStr("123:abc"), telegram_chat_id="42")
    with httpx.Client() as client:
        assert send_telegram("run failed", s, client=client) is True
    assert route.call_count == 2
    assert b'"chat_id":"42"' in route.calls.last.request.content.replace(b" ", b"")
