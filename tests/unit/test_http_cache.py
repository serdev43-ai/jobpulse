"""Dev HTTP cache: fresh bodies are reused, empty/truncated files are treated as misses."""

from pathlib import Path

import httpx
import pytest
import respx

from jobpulse.config import Settings
from jobpulse.ingestion.http import PoliteClient

pytestmark = pytest.mark.unit

URL = "https://example.org/feed"


def _client(tmp_path: Path) -> PoliteClient:
    settings = Settings(_env_file=None, http_cache_dir=str(tmp_path), rate_limit_rps=1000)  # type: ignore[call-arg]
    return PoliteClient(settings)


@respx.mock
def test_second_get_comes_from_cache(tmp_path: Path) -> None:
    route = respx.get(URL).mock(return_value=httpx.Response(200, text="<rss/>"))
    with _client(tmp_path) as client:
        assert not client.get(URL).from_cache
        again = client.get(URL)
    assert again.from_cache
    assert again.text == "<rss/>"
    assert route.call_count == 1
    assert not list(tmp_path.rglob(".tmp-*"))  # no temp files left behind


@respx.mock
def test_truncated_cache_file_is_a_miss(tmp_path: Path) -> None:
    route = respx.get(URL).mock(return_value=httpx.Response(200, text='{"jobs": []}'))
    with _client(tmp_path) as client:
        client.get(URL)
        cached = next(tmp_path.rglob("*.body"))
        cached.write_text("")  # what a crash mid-write used to leave behind
        resp = client.get(URL)
    assert not resp.from_cache
    assert resp.json() == {"jobs": []}
    assert route.call_count == 2
    assert cached.read_text() == '{"jobs": []}'
