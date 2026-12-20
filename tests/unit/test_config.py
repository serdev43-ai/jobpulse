import pytest

from jobpulse.config import Settings

pytestmark = pytest.mark.unit


def test_defaults_load_without_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("LLM_PROVIDER", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "RATE_LIMIT_RPS"):
        monkeypatch.delenv(var, raising=False)
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.llm_provider == "ollama"
    assert s.rate_limit_rps == 0.5
    assert not s.langfuse_enabled


def test_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    monkeypatch.setenv("RATE_LIMIT_RPS", "0.2")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.llm_provider == "fake"
    assert s.rate_limit_rps == 0.2
    assert s.langfuse_enabled


def test_invalid_provider_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    with pytest.raises(ValueError, match="llm_provider"):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_empty_env_values_are_treated_as_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    """`.env.example` ships `LANGFUSE_PUBLIC_KEY=` — an empty value must not enable tracing."""
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert not s.langfuse_enabled


def test_env_example_documents_every_setting() -> None:
    """Config only via env, and `.env.example` documents every variable."""
    import re
    from pathlib import Path

    from jobpulse.config import Settings

    doc = Path(__file__).parents[2].joinpath(".env.example").read_text(encoding="utf-8")
    documented = set(re.findall(r"^#?\s*([A-Z][A-Z0-9_]+)=", doc, re.MULTILINE))
    missing = [name.upper() for name in Settings.model_fields if name.upper() not in documented]
    assert missing == []
